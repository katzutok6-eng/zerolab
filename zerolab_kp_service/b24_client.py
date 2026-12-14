"""Bitrix24 REST API client for fetching Deal/Company/Product data and uploading KP PDF."""

import base64
import html
import os
import re
from typing import Any
from urllib.parse import urlparse

import httpx


def _strip_html(raw: Any) -> str:
    """Extract clean plain text from Bitrix24 HTML/text property value."""
    if raw is None:
        return ""
    if isinstance(raw, dict):
        raw = raw.get("TEXT") or raw.get("VALUE") or ""
    if isinstance(raw, list):
        raw = "\n".join(_strip_html(x) for x in raw if x)
    text = str(raw)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</p\s*>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
    lines = [line.strip() for line in text.replace("\r\n", "\n").split("\n")]
    return "\n".join(line for line in lines if line)


class BitrixClient:
    """Lightweight async-free Bitrix24 REST client using an incoming webhook."""

    def __init__(self, webhook_url: str) -> None:
        self.webhook = webhook_url.rstrip("/")
        parsed = urlparse(self.webhook)
        self.portal_origin = f"{parsed.scheme}://{parsed.netloc}"

    def call(self, method: str, params: dict[str, Any] | None = None) -> Any:
        url = f"{self.webhook}/{method}.json"
        with httpx.Client(timeout=30.0) as client:
            resp = client.post(url, json=params or {})
            resp.raise_for_status()
            data = resp.json()
        if "error" in data:
            raise RuntimeError(f"Bitrix24 API error ({method}): {data}")
        return data.get("result")

    def download_image_data_uri(self, file_ref: Any) -> str | None:
        """Download a Bitrix24 product image field and return it as a data:image URI."""
        if not file_ref:
            return None
        if isinstance(file_ref, dict):
            url = file_ref.get("downloadUrl") or file_ref.get("showUrl") or ""
        else:
            url = str(file_ref)
        if not url:
            return None
        if url.startswith("/"):
            url = f"{self.portal_origin}{url}"
        try:
            with httpx.Client(timeout=20.0, follow_redirects=True) as client:
                resp = client.get(url)
                resp.raise_for_status()
                ctype = resp.headers.get("content-type", "image/jpeg").split(";")[0].strip()
                if not ctype.startswith("image/"):
                    return None
                b64 = base64.b64encode(resp.content).decode("ascii")
                return f"data:{ctype};base64,{b64}"
        except Exception:
            return None

    def fetch_kp_context(
        self,
        deal_id: int,
        prop_purpose: str,
        prop_specs: str,
        prop_kit: str,
        prop_photo: str,
    ) -> dict[str, Any]:
        """Collect all Deal, Buyer, Seller, and Product details needed for KP rendering."""
        deal = self.call("crm.deal.get", {"id": deal_id})
        deal_fields = self.call("crm.deal.fields") or {}
        for fname in ("UF_CRM_KP_PAYMENT_TERMS", "UF_CRM_KP_DELIVERY_TERMS"):
            raw_val = deal.get(fname)
            if raw_val and fname in deal_fields:
                items = {str(it["ID"]): it["VALUE"] for it in (deal_fields[fname].get("items") or [])}
                if isinstance(raw_val, list):
                    deal[fname] = ", ".join(items.get(str(v), str(v)) for v in raw_val)
                else:
                    deal[fname] = items.get(str(raw_val), str(raw_val))

        rows = self.call("crm.deal.productrows.get", {"id": deal_id}) or []

        buyer = self._fetch_company_block(deal.get("COMPANY_ID"))
        seller = self._fetch_my_company_block()

        products: list[dict[str, Any]] = []
        for idx, row in enumerate(rows, 1):
            pid = row.get("PRODUCT_ID")
            cat_prod = self.call("crm.product.get", {"id": pid}) if pid else {}
            cat_prod = cat_prod or {}

            purpose_raw = _strip_html(cat_prod.get(prop_purpose))
            specs_raw = _strip_html(cat_prod.get(prop_specs))
            kit_raw = _strip_html(cat_prod.get(prop_kit))
            fallback_desc = _strip_html(row.get("PRODUCT_DESCRIPTION") or cat_prod.get("DESCRIPTION"))

            photos: list[str] = []
            photo_refs = cat_prod.get(prop_photo) or []
            if isinstance(photo_refs, dict):
                photo_refs = [photo_refs]
            for pref in photo_refs:
                uri = self.download_image_data_uri(pref)
                if uri:
                    photos.append(uri)
            if not photos:
                for pic_key in ("DETAIL_PICTURE", "PREVIEW_PICTURE"):
                    uri = self.download_image_data_uri(cat_prod.get(pic_key))
                    if uri:
                        photos.append(uri)
                        break

            qty = float(row.get("QUANTITY") or 0)
            price_incl = float(row.get("PRICE") or 0)
            price_excl = float(row.get("PRICE_EXCLUSIVE") or 0)
            sum_incl = price_incl * qty
            sum_excl = price_excl * qty

            products.append(
                {
                    "index": idx,
                    "name": row.get("PRODUCT_NAME") or cat_prod.get("NAME") or "",
                    "measure": row.get("MEASURE_NAME") or "шт",
                    "quantity": qty,
                    "sum_excl": sum_excl,
                    "sum_incl": sum_incl,
                    "tax_rate": row.get("TAX_RATE") or 0,
                    "purpose_paragraphs": [p for p in purpose_raw.split("\n") if p],
                    "specs": _parse_kv_lines(specs_raw, sep=":"),
                    "kit": _parse_kit_lines(kit_raw),
                    "fallback_description": fallback_desc,
                    "photos": photos,
                }
            )

        total_incl = sum(p["sum_incl"] for p in products)
        total_excl = sum(p["sum_excl"] for p in products)
        total_tax = total_incl - total_excl

        return {
            "deal": deal,
            "buyer": buyer,
            "seller": seller,
            "products": products,
            "total_excl": total_excl,
            "total_incl": total_incl,
            "total_tax": total_tax,
        }

    def _fetch_company_block(self, company_id: Any) -> dict[str, str]:
        if not company_id:
            return {}
        comp = self.call("crm.company.get", {"id": company_id}) or {}
        reqs = self.call(
            "crm.requisite.list",
            {"filter": {"ENTITY_TYPE_ID": 4, "ENTITY_ID": company_id}, "select": ["*", "UF_*"]},
        ) or []
        req = reqs[0] if reqs else {}
        addr_str = ""
        bank_name = acc_num = mfo = ""
        if req:
            addrs = self.call(
                "crm.address.list",
                {"filter": {"ENTITY_TYPE_ID": 8, "ENTITY_ID": req["ID"]}},
            ) or []
            if addrs:
                a = addrs[0]
                parts = [a.get("PROVINCE"), a.get("CITY"), a.get("ADDRESS_1"), a.get("ADDRESS_2")]
                seen: list[str] = []
                for p in parts:
                    if p and p not in seen:
                        seen.append(p)
                addr_str = ", ".join(seen)
            banks = self.call(
                "crm.requisite.bankdetail.list",
                {"filter": {"ENTITY_ID": req["ID"]}},
            ) or []
            if banks:
                b = banks[0]
                bank_name = b.get("RQ_BANK_NAME") or b.get("NAME") or ""
                acc_num = b.get("RQ_ACC_NUM") or ""
                mfo = b.get("RQ_MFO") or ""

        phones = comp.get("PHONE") or []
        phone = phones[0].get("VALUE", "") if phones else ""
        return {
            "name": req.get("RQ_COMPANY_NAME") or comp.get("TITLE") or "",
            "address": addr_str,
            "phone": phone,
            "bank": bank_name,
            "acc_num": acc_num,
            "mfo": mfo,
            "inn": req.get("RQ_INN") or "",
            "okved": req.get("RQ_OKVED") or "",
            "vat_id": req.get("UF_CRM_RQ_VAT_ID") or "",
            "director": req.get("RQ_DIRECTOR") or "",
        }

    def _fetch_my_company_block(self) -> dict[str, str]:
        my_comps = self.call(
            "crm.company.list",
            {"filter": {"IS_MY_COMPANY": "Y"}, "select": ["ID"]},
        ) or []
        if my_comps:
            data = self._fetch_company_block(my_comps[0]["ID"])
            if data.get("name"):
                return data
        return {
            "name": "ООО «ZEROLAB»",
            "address": "Ташкентская обл., г. Бекабад, ул. Истикбал, тупик 1-2",
            "phone": "+998 99 158 44 48",
            "bank": "Смартбанк «Сергели» Единый филиал АКБ «Капиталбанк»",
            "acc_num": "20208000307193743002",
            "mfo": "01158",
            "inn": "311869914",
            "director": "Эркабоев Ф.Ф.",
        }

    def attach_kp_pdf(self, deal_id: int, filename: str, pdf_bytes: bytes) -> None:
        """Save generated PDF into Deal file field UF_CRM_KP_PDF and post a timeline comment."""
        b64_pdf = base64.b64encode(pdf_bytes).decode("ascii")
        self.call(
            "crm.deal.update",
            {
                "id": deal_id,
                "fields": {"UF_CRM_KP_PDF": {"fileData": [filename, b64_pdf]}},
            },
        )
        self.call(
            "crm.timeline.comment.add",
            {
                "fields": {
                    "ENTITY_ID": deal_id,
                    "ENTITY_TYPE": "deal",
                    "COMMENT": f"Сформировано коммерческое предложение: {filename}",
                    "FILES": [[filename, b64_pdf]],
                }
            },
        )

    def attach_contract_to_deal(self, doc_id: int, contract_template_id: str = "55") -> dict[str, Any]:
        """Fetch a generated contract document from Bitrix24 and append it to Deal UF_CRM_REQUEST_FILES."""
        import time

        res = self.call("crm.documentgenerator.document.get", {"id": doc_id}) or {}
        doc = res.get("document") or {}
        if str(doc.get("templateId") or "") != str(contract_template_id):
            return {"status": "ignored", "reason": "template_mismatch", "templateId": doc.get("templateId")}
        if str(doc.get("entityTypeId") or "") != "2" or not doc.get("entityId"):
            return {"status": "ignored", "reason": "not_a_deal", "entityTypeId": doc.get("entityTypeId")}

        deal_id = int(doc["entityId"])
        file_url = doc.get("pdfUrlMachine")
        ext = "pdf"
        for _ in range(6):
            if file_url:
                break
            time.sleep(2)
            res = self.call("crm.documentgenerator.document.get", {"id": doc_id}) or {}
            doc = res.get("document") or {}
            file_url = doc.get("pdfUrlMachine")

        if not file_url:
            file_url = doc.get("downloadUrlMachine")
            ext = "docx"
        if not file_url:
            raise RuntimeError(f"Document {doc_id} has no downloadable URL")

        resp = httpx.get(file_url, follow_redirects=True, timeout=30.0)
        resp.raise_for_status()
        file_bytes = resp.content

        raw_title = (doc.get("title") or f"Договор_{doc_id}").strip()
        safe_title = re.sub(r'[\\/:*?"<>|]+', "_", raw_title)
        filename = f"{safe_title}.{ext}"
        b64_file = base64.b64encode(file_bytes).decode("ascii")

        deal = self.call("crm.deal.get", {"id": deal_id}) or {}
        existing = deal.get("UF_CRM_REQUEST_FILES") or []
        if not isinstance(existing, list):
            existing = [existing]
        kept: list[Any] = [int(f["id"]) for f in existing if isinstance(f, dict) and f.get("id")]
        kept.append([filename, b64_file])

        self.call(
            "crm.item.update",
            {
                "entityTypeId": 2,
                "id": deal_id,
                "fields": {"ufCrmRequestFiles": kept},
            },
        )
        return {"status": "ok", "deal_id": deal_id, "doc_id": doc_id, "filename": filename, "bytes": len(file_bytes)}


def _parse_kv_lines(raw: str, sep: str = ":") -> list[tuple[str, str]]:
    """Parse 'Param: Value' lines for technical characteristics table."""
    items: list[tuple[str, str]] = []
    for line in raw.splitlines():
        if sep in line:
            k, v = line.split(sep, 1)
            items.append((k.strip(), v.strip()))
        elif line.strip():
            items.append((line.strip(), ""))
    return items


def _parse_kit_lines(raw: str) -> list[tuple[str, str]]:
    """Parse 'Item | Qty' (or plain item) lines for kit/configuration table."""
    items: list[tuple[str, str]] = []
    for line in raw.splitlines():
        if "|" in line:
            name, qty = line.rsplit("|", 1)
            items.append((name.strip(), qty.strip()))
        elif line.strip():
            items.append((line.strip(), "1 шт."))
    return items
