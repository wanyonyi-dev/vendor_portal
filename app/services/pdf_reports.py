"""Server-side A4 PDF generation for vendor reports using PyMuPDF Story."""
from decimal import Decimal
from html import escape
from io import BytesIO
import os

import pymupdf

from .branding import portal_logo_file, portal_theme


def _money(value):
    if value is None:
        return "—"
    return format(Decimal(value).quantize(Decimal("0.01")), ",.2f")


def _render_html_to_pdf(html: str, landscape: bool = False) -> bytes:
    """Render clean HTML + CSS into a multi-page A4 PDF byte buffer."""
    page_rect = pymupdf.paper_rect("a4-l" if landscape else "a4")
    margin = 36
    content_rect = pymupdf.Rect(margin, margin, page_rect.width - margin, page_rect.height - margin)

    archive = None
    logo_path, _ = portal_logo_file()
    if logo_path and os.path.isfile(logo_path):
        logo_dir = os.path.dirname(logo_path)
        archive = pymupdf.Archive(logo_dir)

    story = pymupdf.Story(html=html, archive=archive)
    buf = BytesIO()
    writer = pymupdf.DocumentWriter(buf)
    more = True
    while more:
        device = writer.begin_page(page_rect)
        more, _ = story.place(content_rect)
        story.draw(device, None)
        writer.end_page()
    writer.close()
    return buf.getvalue()


def _base_css(theme: dict) -> str:
    accent = theme.get("brand_primary_dark", "#1E40AF")
    border = theme.get("border", "#DCE3DE")
    muted = theme.get("text_muted", "#5E6B64")
    ink = theme.get("text", "#1F2A24")
    return f"""
    * {{ box-sizing: border-box; font-family: Helvetica, Arial, sans-serif; color: {ink}; }}
    body {{ font-size: 9.5pt; line-height: 1.4; margin: 0; padding: 0; }}
    .header-table {{ width: 100%; border-collapse: collapse; border-bottom: 1.5pt solid {accent}; margin-bottom: 14pt; }}
    .header-table td {{ vertical-align: top; padding-bottom: 8pt; }}
    .brand-title {{ font-size: 14pt; font-weight: bold; color: {ink}; }}
    .doc-subtitle {{ font-size: 9.5pt; color: {muted}; }}
    .doc-meta {{ text-align: right; font-size: 9pt; color: {muted}; }}
    .doc-meta-num {{ font-size: 12pt; font-weight: bold; color: {ink}; }}
    h2 {{ font-size: 10pt; color: {accent}; margin: 12pt 0 5pt 0; text-transform: uppercase; letter-spacing: 0.4pt; }}
    .kv-grid {{ width: 100%; border-collapse: collapse; margin-bottom: 10pt; }}
    .kv-grid th {{ text-align: left; font-size: 10pt; color: {accent}; text-transform: uppercase; letter-spacing: 0.4pt; padding: 4pt 6pt 6pt 0; border-bottom: 0.75pt solid {border}; }}
    .kv-grid td {{ padding: 4pt 8pt 4pt 0; font-size: 9pt; vertical-align: top; }}
    .kv-grid td.k {{ color: {muted}; }}
    .kv-grid td.v {{ font-weight: bold; }}
    .data-table {{ width: 100%; border-collapse: collapse; margin-top: 6pt; margin-bottom: 10pt; }}
    .data-table th {{ background-color: #f4f6f8; color: {muted}; font-size: 8pt; text-transform: uppercase; text-align: left; padding: 6pt 6pt; border-bottom: 1pt solid {border}; }}
    .data-table td {{ padding: 6pt 6pt; font-size: 8.8pt; border-bottom: 0.5pt solid {border}; vertical-align: top; }}
    .num {{ text-align: right; white-space: nowrap; }}
    .summary-box {{ width: 100%; border-collapse: collapse; margin-top: 8pt; }}
    .summary-box td {{ padding: 4pt 6pt; font-size: 9pt; border-bottom: 0.5pt solid {border}; }}
    .summary-box td.label {{ color: {muted}; }}
    .summary-box td.val {{ text-align: right; font-weight: bold; white-space: nowrap; }}
    .summary-box tr.total td {{ border-top: 1pt solid {accent}; border-bottom: none; font-size: 10pt; font-weight: bold; color: {ink}; padding-top: 6pt; }}
    .note {{ margin-top: 10pt; font-size: 8.5pt; color: {muted}; }}
    """


def _header_block(theme: dict, subtitle: str, right_lines: list[str]) -> str:
    logo_path, _ = portal_logo_file()
    logo_html = ""
    if logo_path and os.path.isfile(logo_path):
        logo_name = escape(os.path.basename(logo_path))
        logo_html = f'<img src="{logo_name}" height="46" /><br/>'
    owner = escape(theme.get("portal_owner_name") or theme.get("portal_name") or "Supplier Portal")
    right_html = "<br/>".join(right_lines)
    return f"""
    <table class="header-table">
      <tr>
        <td style="width:62%;">{logo_html}<span class="brand-title">{owner}</span><br/><span class="doc-subtitle">{escape(subtitle)}</span></td>
        <td class="doc-meta" style="width:38%;">{right_html}</td>
      </tr>
    </table>
    """


def render_remittance_pdf(vendor, payment, invoice_summary=None) -> bytes:
    """Generate a clean A4 Payment Remittance Advice PDF."""
    theme = portal_theme()
    posted = (payment.posting_date or payment.payment_date or payment.created_at.date()).strftime("%d %b %Y")
    pay_date = payment.payment_date.strftime("%d %b %Y") if payment.payment_date else "—"
    net_paid = payment.net_amount if payment.net_amount is not None else payment.amount
    cur = escape(payment.currency or "KES")

    summary_html = ""
    if invoice_summary:
        inv_total = f"{escape(invoice_summary['currency'])} {_money(invoice_summary['invoice_total'])}" if invoice_summary["invoice_total"] is not None else "—"
        paid_total = f"{escape(invoice_summary['currency'])} {_money(invoice_summary['paid_total'])}"
        rem_bal = f"{escape(invoice_summary['currency'])} {_money(invoice_summary['remaining_balance'])}" if invoice_summary["remaining_balance"] is not None else "—"
        summary_html = f"""
        <h2>Invoice settlement summary</h2>
        <table class="summary-box">
          <tr><td class="label" style="width:70%;">Invoice total</td><td class="val" style="width:30%;">{inv_total}</td></tr>
          <tr><td class="label">Total paid to date</td><td class="val">{paid_total}</td></tr>
          <tr class="total"><td class="label">Remaining balance ({escape(invoice_summary['status'])})</td><td class="val">{rem_bal}</td></tr>
        </table>
        """

    notes_html = f'<p class="note"><b>Notes:</b> {escape(payment.notes)}</p>' if payment.notes else ""
    header = _header_block(theme, "Payment Remittance Advice", [
        f'<span class="doc-meta-num">{escape(payment.payment_number)}</span>',
        f"Status: {escape(payment.status)}",
        f"Posted: {posted}",
    ])
    payer_name = escape(payment.payer_name or theme.get("portal_owner_name") or "—")

    html = f"""<!doctype html><html><head><meta charset="utf-8"><style>{_base_css(theme)}</style></head><body>
    {header}
    <table class="kv-grid">
      <thead>
        <tr>
          <th colspan="2" style="width:50%;">Payee (Vendor)</th>
          <th colspan="2" style="width:50%;">Payment details</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td class="k" style="width:14%;">Vendor</td><td class="v" style="width:36%;">{escape(vendor.name)}</td>
          <td class="k" style="width:16%;">Payer</td><td style="width:34%;">{payer_name}</td>
        </tr>
        <tr>
          <td class="k">Tax PIN</td><td>{escape(vendor.tax_pin or '—')}</td>
          <td class="k">Payment date</td><td>{pay_date}</td>
        </tr>
        <tr>
          <td class="k">Payee name</td><td>{escape(payment.payee_name or vendor.name)}</td>
          <td class="k">Method</td><td>{escape(payment.payment_method or '—')}</td>
        </tr>
        <tr>
          <td class="k">Address</td><td>{escape(vendor.address or '—')}</td>
          <td class="k">Bank reference</td><td>{escape(payment.bank_reference or '—')}</td>
        </tr>
        <tr>
          <td class="k"></td><td></td>
          <td class="k">Transaction ID</td><td>{escape(payment.transaction_id or '—')}</td>
        </tr>
        <tr>
          <td class="k"></td><td></td>
          <td class="k">Remittance ref</td><td>{escape(payment.remittance_reference or '—')}</td>
        </tr>
      </tbody>
    </table>

    <h2>Settlement breakdown</h2>
    <table class="data-table">
      <thead>
        <tr>
          <th style="width:16%;">Invoice ref</th>
          <th style="width:13%;">LPO</th>
          <th style="width:23%;">Description</th>
          <th class="num" style="width:12%;">Gross</th>
          <th class="num" style="width:12%;">Withholding</th>
          <th class="num" style="width:11%;">Charges</th>
          <th class="num" style="width:13%;">Net paid</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td><b>{escape(payment.invoice_reference)}</b></td>
          <td>{escape(payment.lpo.number if payment.lpo else '—')}</td>
          <td>{escape(payment.description or 'Invoice settlement')}</td>
          <td class="num">{cur} {_money(payment.amount)}</td>
          <td class="num">{cur} {_money(payment.withholding_amount if payment.withholding_amount is not None else Decimal('0.00'))}</td>
          <td class="num">{cur} {_money(payment.bank_charges if payment.bank_charges is not None else Decimal('0.00'))}</td>
          <td class="num"><b>{cur} {_money(net_paid)}</b></td>
        </tr>
      </tbody>
    </table>
    {summary_html}
    {notes_html}
    </body></html>"""
    return _render_html_to_pdf(html, landscape=False)


def render_aging_pdf(vendor, report: dict) -> bytes:
    """Generate a clean A4 Landscape Invoice Aging Report PDF for a vendor."""
    theme = portal_theme()
    as_of_str = report["as_of"].strftime("%d %b %Y")
    header = _header_block(theme, f"Invoice Aging Report · {vendor.name}", [
        f"<b>As of {as_of_str}</b>",
        f"Open invoices: {len(report['rows'])}",
    ])

    summary_cards = ""
    if report["summary"]:
        rows_html = "".join(
            f"<tr><td><b>{escape(cur)}</b></td>"
            f"<td class='num'>{totals['count']}</td>"
            f"<td class='num'>{_money(totals['0-30'])}</td>"
            f"<td class='num'>{_money(totals['31-60'])}</td>"
            f"<td class='num'>{_money(totals['61-90'])}</td>"
            f"<td class='num'>{_money(totals['90+'])}</td>"
            f"<td class='num'><b>{_money(totals['total'])}</b></td></tr>"
            for cur, totals in report["summary"].items()
        )
        summary_cards = f"""
        <h2>Aging summary by currency</h2>
        <table class="data-table">
          <thead><tr><th>Currency</th><th class="num">Invoices</th><th class="num">0–30 days</th><th class="num">31–60 days</th><th class="num">61–90 days</th><th class="num">90+ days</th><th class="num">Total due</th></tr></thead>
          <tbody>{rows_html}</tbody>
        </table>
        """

    detail_rows = "".join(
        f"<tr>"
        f"<td><b>{escape(r['reference'])}</b></td>"
        f"<td>{escape(r['lpo_number'] or '—')}</td>"
        f"<td>{r['invoice_date'].strftime('%d %b %Y')}</td>"
        f"<td class='num'>{r['age_days']}</td>"
        f"<td>{escape(r['bucket'])} days</td>"
        f"<td>{escape(r['status'])}</td>"
        f"<td class='num'>{escape(r['currency'])} {_money(r['invoice_total'])}</td>"
        f"<td class='num'>{escape(r['currency'])} {_money(r['paid_total'])}</td>"
        f"<td class='num'><b>{escape(r['currency'])} {_money(r['balance'])}</b></td>"
        f"</tr>"
        for r in report["rows"]
    ) or "<tr><td colspan='9'>No open invoices as of this date.</td></tr>"

    html = f"""<!doctype html><html><head><meta charset="utf-8"><style>{_base_css(theme)}</style></head><body>
    {header}
    {summary_cards}
    <h2>Open invoices</h2>
    <table class="data-table">
      <thead>
        <tr>
          <th>Invoice</th><th>LPO</th><th>Invoice date</th><th class="num">Age</th><th>Bucket</th><th>Status</th>
          <th class="num">Total</th><th class="num">Paid</th><th class="num">Balance due</th>
        </tr>
      </thead>
      <tbody>{detail_rows}</tbody>
    </table>
    </body></html>"""
    return _render_html_to_pdf(html, landscape=True)


def render_statement_pdf(vendor, rows: list, summary: dict, start_date=None, end_date=None) -> bytes:
    """Generate a clean A4 Landscape Vendor Statement PDF."""
    theme = portal_theme()
    period = start_date.strftime("%d %b %Y") if start_date else "All available history"
    if end_date:
        period += f" to {end_date.strftime('%d %b %Y')}"
    header = _header_block(theme, f"Account Statement · {vendor.name}", [
        "<b>Vendor Statement</b>",
        f"Period: {escape(period)}",
    ])

    summary_html = ""
    if summary:
        srows = "".join(
            f"<tr><td><b>{escape(cur)}</b></td>"
            f"<td class='num'>{_money(t['opening'])}</td>"
            f"<td class='num'>{_money(t['invoices'])}</td>"
            f"<td class='num'>{_money(t['payments'])}</td>"
            f"<td class='num'><b>{_money(t['closing'])}</b></td></tr>"
            for cur, t in summary.items()
        )
        summary_html = f"""
        <h2>Account summary</h2>
        <table class="data-table">
          <thead><tr><th>Currency</th><th class="num">Opening balance</th><th class="num">Invoices</th><th class="num">Payments</th><th class="num">Closing balance</th></tr></thead>
          <tbody>{srows}</tbody>
        </table>
        """

    ledger_rows = "".join(
        f"<tr>"
        f"<td>{r['date'].strftime('%d %b %Y')}</td>"
        f"<td>{escape(r['kind'])}</td>"
        f"<td><b>{escape(r['reference'])}</b></td>"
        f"<td>{escape(r['description'])}</td>"
        f"<td>{escape(r['status'])}</td>"
        f"<td class='num'>{escape(r['currency']) + ' ' + _money(r['debit']) if r['debit'] is not None else '—'}</td>"
        f"<td class='num'>{escape(r['currency']) + ' ' + _money(r['credit']) if r['credit'] is not None else '—'}</td>"
        f"<td class='num'><b>{escape(r['currency'])} {_money(r['balance'])}</b></td>"
        f"</tr>"
        for r in rows
    ) or "<tr><td colspan='8'>No statement activity in this period.</td></tr>"

    html = f"""<!doctype html><html><head><meta charset="utf-8"><style>{_base_css(theme)}</style></head><body>
    {header}
    {summary_html}
    <h2>Ledger</h2>
    <table class="data-table">
      <thead>
        <tr>
          <th>Date</th><th>Type</th><th>Reference</th><th>Description</th><th>Status</th>
          <th class="num">Invoice</th><th class="num">Payment</th><th class="num">Balance</th>
        </tr>
      </thead>
      <tbody>{ledger_rows}</tbody>
    </table>
    </body></html>"""
    return _render_html_to_pdf(html, landscape=True)
