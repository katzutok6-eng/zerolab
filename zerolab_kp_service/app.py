"""FastAPI service for generating 1-to-1 ZEROLAB Commercial Proposals (PDF) from Bitrix24."""

import os
import re
from pathlib import Path
from typing import Any

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse

from b24_client import BitrixClient
from kp_renderer import render_kp_pdf


def _load_dotenv(env_path: Path) -> None:
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())


BASE_DIR = Path(__file__).resolve().parent
_load_dotenv(BASE_DIR / ".env")

B24_WEBHOOK = os.environ["B24_WEBHOOK"]
CHROME_PATH = os.environ.get("CHROME_PATH", r"C:\Program Files\Google\Chrome\Application\chrome.exe")
LOGO_PATH = str(BASE_DIR / "assets" / "zerolab_logo.png")
PROP_PURPOSE = os.environ.get("PROP_KP_PURPOSE", "PROPERTY_99")
PROP_SPECS = os.environ.get("PROP_KP_SPECS", "PROPERTY_101")
PROP_KIT = os.environ.get("PROP_KP_KIT", "PROPERTY_103")
PROP_PHOTO = os.environ.get("PROP_MORE_PHOTO", "PROPERTY_45")
CONTRACT_TEMPLATE_ID = os.environ.get("CONTRACT_TEMPLATE_ID", "55")

app = FastAPI(title="ZEROLAB Bitrix24 KP Generator", version="1.0.0")


def _extract_deal_id(request: Request, form_or_json: dict[str, Any]) -> int | None:
    """Extract deal ID from query ?deal_id=13 or Bitrix24 outgoing webhook payload."""
    q_id = request.query_params.get("deal_id") or form_or_json.get("deal_id")
    if q_id and str(q_id).isdigit():
        return int(q_id)
    # Bitrix24 outgoing webhook / bizproc sends document_id[2] = 'DEAL_13'
    for k, v in form_or_json.items():
        if "document_id" in k and isinstance(v, str):
            m = re.search(r"DEAL_(\d+)", v)
            if m:
                return int(m.group(1))
    return None


def _build_pdf_for_deal(deal_id: int) -> tuple[str, bytes]:
    client = BitrixClient(B24_WEBHOOK)
    ctx = client.fetch_kp_context(
        deal_id=deal_id,
        prop_purpose=PROP_PURPOSE,
        prop_specs=PROP_SPECS,
        prop_kit=PROP_KIT,
        prop_photo=PROP_PHOTO,
    )
    pdf_bytes = render_kp_pdf(ctx, logo_path=LOGO_PATH, chrome_path=CHROME_PATH)
    buyer_safe = re.sub(r'[\\/:*?"<>|]+', "_", ctx["buyer"].get("name") or f"Deal_{deal_id}").strip()
    filename = f"КП_ZEROLAB_{buyer_safe}_{deal_id}.pdf"
    return filename, pdf_bytes


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/", response_class=HTMLResponse)
def ui_home() -> str:
    client = BitrixClient(B24_WEBHOOK)
    deals = client.call(
        "crm.deal.list",
        {"order": {"ID": "DESC"}, "select": ["ID", "TITLE", "OPPORTUNITY", "CURRENCY_ID"]},
    ) or []
    rows_html = "\n".join(
        f"<tr>"
        f"<td>#{d['ID']}</td>"
        f"<td>{d['TITLE']}</td>"
        f"<td>{d.get('OPPORTUNITY', '0')} {d.get('CURRENCY_ID', 'UZS')}</td>"
        f"<td>"
        f"<a href='/download-kp?deal_id={d['ID']}' target='_blank'>Скачать PDF</a> &nbsp;|&nbsp; "
        f"<button onclick='attachKp({d['ID']}, this)'>Прикрепить в Битрикс24</button>"
        f"</td>"
        f"</tr>"
        for d in deals[:25]
    )
    return f"""<!DOCTYPE html>
<html lang="ru"><head><meta charset="utf-8"><title>ZEROLAB — Генератор КП</title>
<style>
  body {{ font-family: Arial, sans-serif; max-width: 900px; margin: 32px auto; color: #1E293B; }}
  h1 {{ color: #0F294A; }}
  table {{ width: 100%; border-collapse: collapse; margin-top: 16px; }}
  th {{ background: #0F294A; color: #fff; padding: 8px 10px; text-align: left; }}
  td {{ border: 1px solid #CBD5E1; padding: 8px 10px; }}
  button, a {{ cursor: pointer; color: #0077B6; font-weight: 600; text-decoration: none; }}
  button {{ background: #F1F5F9; border: 1px solid #CBD5E1; border-radius: 4px; padding: 4px 10px; }}
</style></head>
<body>
  <h1>ZEROLAB — Генератор КП (1 в 1 PDF)</h1>
  <p>Выберите сделку, чтобы скачать PDF или автоматически загрузить его в карточку сделки Битрикс24:</p>
  <table><thead><tr><th>ID</th><th>Сделка</th><th>Сумма</th><th>Действия</th></tr></thead>
  <tbody>{rows_html}</tbody></table>
  <script>
    async function attachKp(id, btn) {{
      btn.disabled = true; btn.textContent = 'Генерация...';
      try {{
        const r = await fetch('/webhook/generate-kp?deal_id=' + id, {{ method: 'POST' }});
        const j = await r.json();
        btn.textContent = r.ok ? 'Загружено в CRM!' : 'Ошибка';
        if (!r.ok) alert(JSON.stringify(j));
      }} catch (e) {{
        btn.textContent = 'Ошибка'; alert(e);
      }}
    }}
  </script>
</body></html>"""


@app.get("/download-kp")
def download_kp(deal_id: int) -> Response:
    try:
        filename, pdf_bytes = _build_pdf_for_deal(deal_id)
        from urllib.parse import quote
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={"Content-Disposition": f"inline; filename*=UTF-8''{quote(filename)}"},
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


def _extract_doc_id(request: Request, payload: dict[str, Any]) -> int | None:
    """Extract document ID from ?doc_id=123 or Bitrix24 ONCRMDOCUMENTGENERATORDOCUMENTADD payload."""
    q_id = request.query_params.get("doc_id") or payload.get("doc_id")
    if q_id and str(q_id).isdigit():
        return int(q_id)
    # JSON format: {"data": {"FIELDS": {"ID": "123"}}}
    data = payload.get("data")
    if isinstance(data, dict):
        fields = data.get("FIELDS")
        if isinstance(fields, dict) and str(fields.get("ID", "")).isdigit():
            return int(fields["ID"])
    # Form-urlencoded format: data[FIELDS][ID] = "123"
    for k, v in payload.items():
        if k in ("data[FIELDS][ID]", "data[ID]") and str(v).isdigit():
            return int(v)
    return None


async def _parse_payload(request: Request) -> dict[str, Any]:
    """Parse JSON or form-urlencoded body without requiring python-multipart."""
    if request.method != "POST":
        return {}
    ctype = request.headers.get("content-type", "")
    if "application/json" in ctype:
        return await request.json()
    raw = (await request.body()).decode("utf-8", errors="ignore")
    if not raw:
        return {}
    from urllib.parse import parse_qs
    return {k: v[0] if len(v) == 1 else v for k, v in parse_qs(raw).items()}


@app.api_route("/webhook/contract-added", methods=["GET", "POST"])
async def webhook_contract_added(request: Request, background_tasks: BackgroundTasks) -> JSONResponse:
    """Handle Bitrix24 ONCRMDOCUMENTGENERATORDOCUMENTADD and attach contract PDF to UF_CRM_REQUEST_FILES."""
    payload = await _parse_payload(request)
    doc_id = _extract_doc_id(request, payload)
    if not doc_id:
        raise HTTPException(status_code=400, detail="Missing doc_id")
    if request.query_params.get("sync") == "1":
        try:
            res = BitrixClient(B24_WEBHOOK).attach_contract_to_deal(doc_id, CONTRACT_TEMPLATE_ID)
            return JSONResponse(res)
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
    background_tasks.add_task(BitrixClient(B24_WEBHOOK).attach_contract_to_deal, doc_id, CONTRACT_TEMPLATE_ID)
    return JSONResponse({"status": "accepted", "doc_id": doc_id})


@app.api_route("/webhook/generate-kp", methods=["GET", "POST"])
async def webhook_generate_kp(request: Request) -> JSONResponse:
    payload: dict[str, Any] = {}
    if request.method == "POST":
        ctype = request.headers.get("content-type", "")
        if "application/json" in ctype:
            payload = await request.json()
        else:
            form = await request.form()
            payload = dict(form)
    deal_id = _extract_deal_id(request, payload)
    if not deal_id:
        raise HTTPException(status_code=400, detail="Missing deal_id")
    try:
        filename, pdf_bytes = _build_pdf_for_deal(deal_id)
        BitrixClient(B24_WEBHOOK).attach_kp_pdf(deal_id, filename, pdf_bytes)
        return JSONResponse({"status": "ok", "deal_id": deal_id, "filename": filename, "bytes": len(pdf_bytes)})
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


def _extract_doc_id(request: Request, payload: dict[str, Any]) -> int | None:
    """Extract document ID from ?doc_id=123 or Bitrix24 ONCRMDOCUMENTGENERATORDOCUMENTADD payload."""
    q_id = request.query_params.get("doc_id") or payload.get("doc_id")
    if q_id and str(q_id).isdigit():
        return int(q_id)
    # JSON format: {"data": {"FIELDS": {"ID": "123"}}}
    data = payload.get("data")
    if isinstance(data, dict):
        fields = data.get("FIELDS")
        if isinstance(fields, dict) and str(fields.get("ID", "")).isdigit():
            return int(fields["ID"])
    # Form-urlencoded format: data[FIELDS][ID] = "123"
    for k, v in payload.items():
        if k in ("data[FIELDS][ID]", "data[ID]") and str(v).isdigit():
            return int(v)
    return None


async def _parse_payload(request: Request) -> dict[str, Any]:
    """Parse JSON or form-urlencoded body without requiring python-multipart."""
    if request.method != "POST":
        return {}
    ctype = request.headers.get("content-type", "")
    if "application/json" in ctype:
        return await request.json()
    raw = (await request.body()).decode("utf-8", errors="ignore")
    if not raw:
        return {}
    from urllib.parse import parse_qs
    return {k: v[0] if len(v) == 1 else v for k, v in parse_qs(raw).items()}


@app.api_route("/webhook/contract-added", methods=["GET", "POST"])
async def webhook_contract_added(request: Request, background_tasks: BackgroundTasks) -> JSONResponse:
    """Handle Bitrix24 ONCRMDOCUMENTGENERATORDOCUMENTADD and attach contract PDF to UF_CRM_REQUEST_FILES."""
    payload = await _parse_payload(request)
    doc_id = _extract_doc_id(request, payload)
    if not doc_id:
        raise HTTPException(status_code=400, detail="Missing doc_id")
    if request.query_params.get("sync") == "1":
        try:
            res = BitrixClient(B24_WEBHOOK).attach_contract_to_deal(doc_id, CONTRACT_TEMPLATE_ID)
            return JSONResponse(res)
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
    background_tasks.add_task(BitrixClient(B24_WEBHOOK).attach_contract_to_deal, doc_id, CONTRACT_TEMPLATE_ID)
    return JSONResponse({"status": "accepted", "doc_id": doc_id})


if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("PORT") or os.environ.get("KP_PORT", "8085"))
    uvicorn.run(app, host="0.0.0.0", port=port)
