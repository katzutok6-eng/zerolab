"""HTML/CSS Jinja2 renderer + Headless Chrome PDF generator matching ZEROLAB KP layout."""

import base64
import datetime
import os
import subprocess
import tempfile
from typing import Any

from jinja2 import Environment, BaseLoader


def _fmt_money(val: float) -> str:
    s = f"{val:,.2f}"
    return s.replace(",", " ").replace(".", ",")


def _fmt_qty(val: float) -> str:
    if float(val).is_integer():
        return str(int(val))
    return f"{val:g}".replace(".", ",")


KP_HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<style>
  @page {
    size: A4 portrait;
    margin: 12mm 14mm 17mm 14mm;
    @bottom-left {
      content: "ООО «ZEROLAB» — Коммерческое предложение{% if buyer.name %} для {{ buyer.name }}{% endif %}";
      font-family: Arial, "Helvetica Neue", sans-serif;
      font-size: 8.5pt;
      color: #64748B;
      border-top: 1px solid #CBD5E1;
      padding-top: 4pt;
    }
    @bottom-right {
      content: "Стр. " counter(page) " из " counter(pages);
      font-family: Arial, "Helvetica Neue", sans-serif;
      font-size: 8.5pt;
      color: #64748B;
      border-top: 1px solid #CBD5E1;
      padding-top: 4pt;
      white-space: nowrap;
      text-align: right;
    }
  }

  * { box-sizing: border-box; }
  body {
    margin: 0;
    padding: 0;
    font-family: Arial, "Helvetica Neue", sans-serif;
    font-size: 9.5pt;
    line-height: 1.38;
    color: #1E293B;
  }

  /* Header */
  .header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding-bottom: 10px;
    border-bottom: 2px solid #0077B6;
    margin-bottom: 14px;
  }
  .header-left {
    display: flex;
    align-items: center;
    gap: 12px;
  }
  .header-left img {
    width: 48px;
    height: auto;
    display: block;
  }
  .org-name {
    font-size: 13.5pt;
    font-weight: 700;
    color: #0F294A;
    margin-bottom: 2px;
  }
  .org-sub {
    font-size: 8.5pt;
    color: #475569;
    line-height: 1.3;
  }
  .header-right {
    text-align: right;
  }
  .offer-badge {
    font-size: 9.5pt;
    font-weight: 700;
    color: #0077B6;
    letter-spacing: 0.4px;
    margin-bottom: 3px;
  }
  .offer-date {
    font-size: 9pt;
    color: #334155;
  }

  /* Title */
  .doc-title {
    font-size: 17pt;
    font-weight: 700;
    color: #0F294A;
    margin: 0 0 4px 0;
    letter-spacing: 0.2px;
  }
  .doc-subtitle {
    font-size: 10.5pt;
    font-weight: 700;
    color: #0077B6;
    margin: 0 0 12px 0;
  }

  /* Buyer / Seller box */
  .parties-table {
    width: 100%;
    border-collapse: collapse;
    margin-bottom: 14px;
    border: 1px solid #CBD5E1;
  }
  .parties-table th {
    width: 50%;
    background: #E2E8F0;
    color: #0F294A;
    font-size: 9pt;
    font-weight: 700;
    text-align: left;
    padding: 6px 10px;
    border: 1px solid #CBD5E1;
  }
  .parties-table td {
    width: 50%;
    background: #F8FAFC;
    vertical-align: top;
    padding: 7px 10px;
    font-size: 8.5pt;
    line-height: 1.38;
    border: 1px solid #CBD5E1;
  }
  .p-line { margin-bottom: 2px; }
  .p-line:last-child { margin-bottom: 0; }
  .p-lbl { font-weight: 700; color: #0F294A; }

  /* Section headings */
  .sec-h {
    font-size: 11pt;
    font-weight: 700;
    color: #0F294A;
    margin: 12px 0 6px 0;
  }
  .page-sec-h {
    font-size: 11.5pt;
    font-weight: 700;
    color: #0F294A;
    padding-bottom: 4px;
    border-bottom: 1.5px solid #0077B6;
    margin: 14px 0 8px 0;
    break-after: avoid;
  }

  /* Data tables */
  .data-tbl {
    width: 100%;
    border-collapse: collapse;
    margin-bottom: 10px;
  }
  .data-tbl th {
    background: #0F294A;
    color: #FFFFFF;
    font-size: 8.6pt;
    font-weight: 700;
    padding: 6px 8px;
    border: 1px solid #CBD5E1;
    text-align: left;
  }
  .data-tbl td {
    font-size: 8.6pt;
    padding: 6px 8px;
    border: 1px solid #CBD5E1;
    vertical-align: top;
  }
  .data-tbl tr { break-inside: avoid; }
  .data-tbl tr.alt td { background: #F8FAFC; }
  .data-tbl tr.total-row td {
    background: #F1F5F9;
    font-weight: 700;
    color: #0F294A;
  }
  .c { text-align: center !important; }
  .r { text-align: right !important; white-space: nowrap; }
  .prod-name { font-weight: 700; color: #0F294A; }

  .terms-param {
    width: 28%;
    background: #F8FAFC;
    font-weight: 700;
    color: #0F294A;
  }

  /* Signature */
  .sig-row {
    display: flex;
    justify-content: space-between;
    align-items: flex-end;
    margin-top: 18px;
    break-inside: avoid;
  }
  .sig-title {
    font-size: 9.5pt;
    font-weight: 700;
    color: #0F294A;
    white-space: nowrap;
  }
  .sig-line {
    flex: 1;
    border-bottom: 1px solid #94A3B8;
    margin: 0 18px 2px 18px;
  }

  /* Page 2+ product detail blocks */
  .page-break { page-break-before: always; }
  .prod-banner {
    background: #F1F5F9;
    border-left: 4px solid #0077B6;
    padding: 7px 11px;
    font-size: 11pt;
    font-weight: 700;
    color: #0F294A;
    margin: 12px 0 8px 0;
    break-after: avoid;
  }
  .prose p {
    margin: 0 0 8px 0;
    font-size: 9.3pt;
    line-height: 1.44;
    color: #1E293B;
    text-align: left;
  }
  .spec-k { width: 42%; color: #334155; }
  .spec-v { width: 58%; color: #1E293B; }

  /* Photos */
  .photo-hero {
    border: 1px solid #CBD5E1;
    padding: 10px;
    text-align: center;
    margin-bottom: 10px;
    break-inside: avoid;
  }
  .photo-hero img {
    max-width: 100%;
    max-height: 210px;
    object-fit: contain;
    margin-bottom: 6px;
  }
  .photo-grid {
    display: flex;
    flex-wrap: wrap;
    gap: 10px;
  }
  .photo-card {
    width: calc(50% - 5px);
    border: 1px solid #CBD5E1;
    padding: 8px;
    text-align: center;
    break-inside: avoid;
  }
  .photo-card img {
    width: 100%;
    max-height: 185px;
    object-fit: contain;
    margin-bottom: 6px;
  }
  .photo-cap {
    font-size: 8.3pt;
    color: #334155;
    line-height: 1.3;
  }
</style>
</head>
<body>

  <!-- HEADER -->
  <div class="header">
    <div class="header-left">
      {% if logo_uri %}<img src="{{ logo_uri }}" alt="ZEROLAB">{% endif %}
      <div>
        <div class="org-name">{{ seller.name }}</div>
        <div class="org-sub">{{ seller.address }}</div>
        <div class="org-sub">Тел.: {{ seller.phone }}</div>
      </div>
    </div>
    <div class="header-right">
      <div class="offer-badge">ОФИЦИАЛЬНАЯ ОФЕРТА</div>
      <div class="offer-date">Дата: {{ date_str }} г.</div>
    </div>
  </div>

  <!-- TITLE -->
  <h1 class="doc-title">КОММЕРЧЕСКОЕ ПРЕДЛОЖЕНИЕ</h1>
  <div class="doc-subtitle">{{ deal.UF_CRM_KP_SUBJECT or 'На поставку лабораторного оборудования' }}</div>

  <!-- BUYER & SELLER -->
  <table class="parties-table">
    <thead>
      <tr>
        <th>Покупатель (Заказчик)</th>
        <th>Продавец (Поставщик)</th>
      </tr>
    </thead>
    <tbody>
      <tr>
        <td>
          <div class="p-line"><span class="p-lbl">Наименование:</span> {{ buyer.name }}</div>
          <div class="p-line"><span class="p-lbl">Адрес:</span> {{ buyer.address }}</div>
          <div class="p-line"><span class="p-lbl">Банк:</span> {{ buyer.bank }}</div>
          <div class="p-line"><span class="p-lbl">Р/счёт:</span> {{ buyer.acc_num }}</div>
          <div class="p-line"><span class="p-lbl">МФО:</span> {{ buyer.mfo }} &nbsp;|&nbsp; <span class="p-lbl">ИНН:</span> {{ buyer.inn }}</div>
          <div class="p-line"><span class="p-lbl">ОКЭД:</span> {{ buyer.okved }} &nbsp;|&nbsp; <span class="p-lbl">Рег. НДС:</span> {{ buyer.vat_id }}</div>
          <div class="p-line"><span class="p-lbl">Директор:</span> {{ buyer.director }}</div>
        </td>
        <td>
          <div class="p-line"><span class="p-lbl">Наименование:</span> {{ seller.name }}</div>
          <div class="p-line"><span class="p-lbl">Адрес:</span> {{ seller.address }}</div>
          <div class="p-line"><span class="p-lbl">Телефон:</span> {{ seller.phone }}</div>
          <div class="p-line"><span class="p-lbl">Банк:</span> {{ seller.bank }}</div>
          <div class="p-line"><span class="p-lbl">Р/счёт:</span> {{ seller.acc_num }}</div>
          <div class="p-line"><span class="p-lbl">МФО:</span> {{ seller.mfo }} &nbsp;|&nbsp; <span class="p-lbl">ИНН:</span> {{ seller.inn }}</div>
          <div class="p-line"><span class="p-lbl">Директор:</span> {{ seller.director }}</div>
        </td>
      </tr>
    </tbody>
  </table>

  <!-- SPECIFICATION -->
  <div class="sec-h">Коммерческая спецификация и стоимость</div>
  <table class="data-tbl">
    <thead>
      <tr>
        <th class="c" style="width:32px;">№</th>
        <th>Наименование оборудования</th>
        <th class="c" style="width:68px;">Кол-во</th>
        <th class="r" style="width:130px;">Стоимость без НДС, сум</th>
        <th class="r" style="width:130px;">Сумма с НДС 12%, сум</th>
      </tr>
    </thead>
    <tbody>
      {% for p in products %}
      <tr>
        <td class="c">{{ p.index }}</td>
        <td class="prod-name">{{ p.name }}</td>
        <td class="c">{{ fmt_qty(p.quantity) }}<br>{{ p.measure }}</td>
        <td class="r">{{ fmt_money(p.sum_excl) }}</td>
        <td class="r">{{ fmt_money(p.sum_incl) }}</td>
      </tr>
      {% endfor %}
      <tr class="total-row">
        <td colspan="3">ИТОГО К ОПЛАТЕ (в том числе НДС 12% — {{ fmt_money(total_tax) }} сум):</td>
        <td class="r">{{ fmt_money(total_excl) }}</td>
        <td class="r">{{ fmt_money(total_incl) }}</td>
      </tr>
    </tbody>
  </table>

  <!-- COMMERCIAL TERMS -->
  <div class="sec-h">Коммерческие условия поставки</div>
  <table class="data-tbl">
    <thead>
      <tr>
        <th style="width:28%;">Параметр</th>
        <th>Условия предложения</th>
      </tr>
    </thead>
    <tbody>
      <tr>
        <td class="terms-param">Условия оплаты</td>
        <td>{{ deal.UF_CRM_KP_PAYMENT_TERMS or '100% предоплата по безналичному расчёту на расчётный счёт Продавца.' }}</td>
      </tr>
      <tr>
        <td class="terms-param">Срок поставки</td>
        <td>{{ deal.UF_CRM_KP_DELIVERY_TIME or '90–120 календарных дней с момента поступления 100% предоплаты.' }}</td>
      </tr>
      <tr>
        <td class="terms-param">Условия поставки</td>
        <td>{{ deal.UF_CRM_KP_DELIVERY_TERMS or 'До склада Покупателя (Республика Узбекистан).' }}</td>
      </tr>
      <tr>
        <td class="terms-param">В стоимость включено</td>
        <td>{{ deal.UF_CRM_KP_INCLUDED or 'Доставка до склада Покупателя, таможенная очистка, ввод в эксплуатацию (установка), пусконаладочные работы и обучение специалистов Покупателя.' }}</td>
      </tr>
      <tr>
        <td class="terms-param">Гарантийные обязательства</td>
        <td>{{ deal.UF_CRM_KP_WARRANTY or '12 месяцев со дня ввода оборудования в эксплуатацию.' }}</td>
      </tr>
    </tbody>
  </table>

  <!-- SIGNATURE -->
  <div class="sig-row">
    <div class="sig-title">Директор {{ seller.name }}</div>
    <div class="sig-line"></div>
    <div class="sig-title">{{ seller.director }}</div>
  </div>

  <!-- PRODUCT DETAILS PAGES (PAGE 2+) -->
  {% if has_product_details %}
  <div class="page-break"></div>
  {% for p in products %}
    {% if p.purpose_paragraphs or p.specs or p.kit or p.photos or p.fallback_description %}
      {% if products|length > 1 %}
        <div class="prod-banner">Позиция {{ p.index }}. {{ p.name }}</div>
      {% endif %}

      {% if p.purpose_paragraphs %}
        <div class="page-sec-h">1. Назначение и функциональные возможности</div>
        <div class="prose">
          {% for para in p.purpose_paragraphs %}<p>{{ para }}</p>{% endfor %}
        </div>
      {% elif p.fallback_description and not p.specs and not p.kit %}
        <div class="page-sec-h">Описание и характеристики</div>
        <div class="prose">
          {% for para in p.fallback_description.split('\n') %}{% if para %}<p>{{ para }}</p>{% endif %}{% endfor %}
        </div>
      {% endif %}

      {% if p.specs %}
        <div class="page-sec-h">2. Технические характеристики прибора</div>
        <table class="data-tbl">
          <thead>
            <tr>
              <th class="spec-k">Наименование параметра</th>
              <th class="spec-v">Техническое значение</th>
            </tr>
          </thead>
          <tbody>
            {% for k, v in p.specs %}
            <tr class="{% if loop.index is even %}alt{% endif %}">
              <td class="spec-k">{{ k }}</td>
              <td class="spec-v">{{ v }}</td>
            </tr>
            {% endfor %}
          </tbody>
        </table>
      {% endif %}

      {% if p.kit %}
        <div class="page-sec-h">3. Конфигурация и комплект поставки</div>
        <table class="data-tbl">
          <thead>
            <tr>
              <th class="c" style="width:36px;">№</th>
              <th>Наименование компонента / аксессуара</th>
              <th class="c" style="width:82px;">Кол-во</th>
            </tr>
          </thead>
          <tbody>
            {% for item_name, item_qty in p.kit %}
            <tr class="{% if loop.index is even %}alt{% endif %}">
              <td class="c">{{ loop.index }}</td>
              <td>{{ item_name }}</td>
              <td class="c">{{ item_qty }}</td>
            </tr>
            {% endfor %}
          </tbody>
        </table>
      {% endif %}

      {% if p.photos %}
        <div class="page-sec-h">4. Фотографии оборудования</div>
        {% if p.photos|length >= 1 %}
          <div class="photo-hero">
            <img src="{{ p.photos[0] }}" alt="{{ p.name }}">
            <div class="photo-cap"><strong>Рис. 1.</strong> {{ p.name }} — общий вид.</div>
          </div>
        {% endif %}
        {% if p.photos|length > 1 %}
          <div class="photo-grid">
            {% for uri in p.photos[1:] %}
            <div class="photo-card">
              <img src="{{ uri }}" alt="{{ p.name }}">
              <div class="photo-cap"><strong>Рис. {{ loop.index + 1 }}.</strong> {{ p.name }}</div>
            </div>
            {% endfor %}
          </div>
        {% endif %}
      {% endif %}

      {% if not loop.last and (p.specs or p.kit or p.photos) %}
        <div class="page-break"></div>
      {% endif %}
    {% endif %}
  {% endfor %}
  {% endif %}

</body>
</html>
"""


def render_kp_pdf(ctx: dict[str, Any], logo_path: str, chrome_path: str) -> bytes:
    """Render KP context dictionary to a PDF byte stream via headless Chrome."""
    logo_uri = ""
    if os.path.exists(logo_path):
        with open(logo_path, "rb") as f:
            logo_uri = "data:image/png;base64," + base64.b64encode(f.read()).decode("ascii")

    products = ctx["products"]
    has_details = any(
        p["purpose_paragraphs"] or p["specs"] or p["kit"] or p["photos"] or p["fallback_description"]
        for p in products
    )

    env = Environment(loader=BaseLoader(), autoescape=True)
    tmpl = env.from_string(KP_HTML_TEMPLATE)
    html_str = tmpl.render(
        deal=ctx["deal"],
        buyer=ctx["buyer"],
        seller=ctx["seller"],
        products=products,
        total_excl=ctx["total_excl"],
        total_incl=ctx["total_incl"],
        total_tax=ctx["total_tax"],
        has_product_details=has_details,
        logo_uri=logo_uri,
        date_str=datetime.datetime.now().strftime("%d.%m.%Y"),
        fmt_money=_fmt_money,
        fmt_qty=_fmt_qty,
    )

    with tempfile.TemporaryDirectory() as tmpdir:
        html_file = os.path.join(tmpdir, "kp.html")
        pdf_file = os.path.join(tmpdir, "kp.pdf")
        with open(html_file, "w", encoding="utf-8") as f:
            f.write(html_str)

        cmd = [
            chrome_path,
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            "--disable-dev-shm-usage",
            "--no-pdf-header-footer",
            f"--print-to-pdf={pdf_file}",
            html_file,
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
        if res.returncode != 0 or not os.path.exists(pdf_file):
            raise RuntimeError(f"Chrome PDF failed (rc={res.returncode}): {res.stderr}")
        with open(pdf_file, "rb") as f:
            return f.read()
