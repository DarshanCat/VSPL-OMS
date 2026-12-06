"""A4 tax invoice PDF (ReportLab, pure Python). Reads only the invoice snapshot, so a reprint never changes."""
from io import BytesIO
from typing import Dict

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

_ss = getSampleStyleSheet()
_N = ParagraphStyle("n", parent=_ss["Normal"], fontSize=8, leading=10)
_B = ParagraphStyle("b", parent=_N, fontName="Helvetica-Bold")
_H = ParagraphStyle("h", parent=_N, fontName="Helvetica-Bold", fontSize=14, leading=17)
_C = ParagraphStyle("c", parent=_N, alignment=1)
_R = ParagraphStyle("r", parent=_N, alignment=2)


def _p(text, style=_N):
    return Paragraph((str(text) if text not in (None, "") else "-").replace("&", "&amp;").replace("\n", "<br/>"), style)


def _money(v) -> str:
    return f"{float(v or 0):,.2f}"


def render_invoice_pdf(inv: Dict) -> bytes:
    """`inv` is SalesInvoiceService.serialize(...)."""
    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=12 * mm, rightMargin=12 * mm, topMargin=12 * mm, bottomMargin=14 * mm,
                            title=inv.get("invoice_number") or "Draft invoice")
    W = A4[0] - 24 * mm
    story = []
    draft = inv["status"] != "ISSUED"
    title = "TAX INVOICE" + ("  (DRAFT - NOT VALID)" if inv["status"] == "DRAFT" else "  (CANCELLED)" if inv["status"] == "CANCELLED" else "")
    story += [Paragraph(title, _H), Spacer(1, 3 * mm)]

    seller = f"<b>{inv.get('seller_name') or '-'}</b><br/>{(inv.get('seller_address') or '').replace(chr(10), '<br/>')}<br/>GSTIN: {inv.get('seller_gstin') or '-'}"
    meta = (f"<b>Invoice No:</b> {inv.get('invoice_number') or 'Not issued'}<br/><b>Date:</b> {inv.get('invoice_date') or '-'}<br/>"
            f"<b>Customer PO:</b> {inv.get('customer_po') or '-'}<br/><b>Place of supply:</b> {inv.get('place_of_supply') or '-'}")
    head = Table([[Paragraph(seller, _N), Paragraph(meta, _N)]], colWidths=[W * 0.58, W * 0.42])
    head.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.6, colors.black), ("INNERGRID", (0, 0), (-1, -1), 0.3, colors.grey), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    story += [head]

    bill = f"<b>Bill to</b><br/><b>{inv.get('bill_to_name') or '-'}</b><br/>{(inv.get('bill_to_address') or '').replace(chr(10), '<br/>')}<br/>GSTIN: {inv.get('bill_to_gstin') or '-'}"
    ship = f"<b>Ship to</b><br/>{(inv.get('ship_to_address') or '-').replace(chr(10), '<br/>')}"
    trn = (f"<b>Transporter:</b> {inv.get('transporter') or '-'}<br/><b>Vehicle:</b> {inv.get('vehicle_number') or '-'}<br/>"
           f"<b>E-way bill:</b> {inv.get('eway_bill_no') or '-'}")
    parties = Table([[Paragraph(bill, _N), Paragraph(ship, _N), Paragraph(trn, _N)]], colWidths=[W * 0.36, W * 0.34, W * 0.30])
    parties.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.6, colors.black), ("INNERGRID", (0, 0), (-1, -1), 0.3, colors.grey), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    story += [parties, Spacer(1, 3 * mm)]

    rows = [[_p("#", _B), _p("Description / Part", _B), _p("HSN", _B), _p("Qty", _B), _p("Rate", _B), _p("GST %", _B), _p("Amount", _B)]]
    for l in inv["lines"]:
        desc = f"<b>{l['part_number'] or '-'}</b>"
        if l.get("customer_part_number"):
            desc += f"<br/>Cust part: {l['customer_part_number']}"
        if l.get("description"):
            desc += f"<br/>{l['description']}"
        desc += f"<br/>WO {l['wo_number'] or '-'} / {l['oar_number'] or '-'}"
        rows.append([_p(l["line_no"]), Paragraph(desc.replace("&", "&amp;"), _N), _p(l["hsn_code"]), _p(f"{l['qty']} {l['unit']}", _R),
                     _p(_money(l["rate"]), _R), _p("-" if l["gst_rate"] is None else f"{l['gst_rate']:g}", _R), _p(_money(l["amount"]), _R)])
    items = Table(rows, colWidths=[W * 0.05, W * 0.38, W * 0.10, W * 0.10, W * 0.12, W * 0.08, W * 0.17], repeatRows=1)
    items.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.6, colors.black), ("INNERGRID", (0, 0), (-1, -1), 0.3, colors.grey),
                               ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e5e7eb")), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    story += [items, Spacer(1, 2 * mm)]

    tot = [[_p("Taxable value", _R), _p(_money(inv["taxable_total"]), _R)]]
    if inv["tax_mode"] == "INTER":
        tot.append([_p("IGST", _R), _p(_money(inv["igst_total"]), _R)])
    elif inv["tax_mode"] == "INTRA":
        tot += [[_p("CGST", _R), _p(_money(inv["cgst_total"]), _R)], [_p("SGST", _R), _p(_money(inv["sgst_total"]), _R)]]
    tot += [[_p("Round off", _R), _p(_money(inv["round_off"]), _R)], [_p("Grand total (INR)", _B), _p(_money(inv["grand_total"]), _B)]]
    t = Table(tot, colWidths=[W * 0.25, W * 0.17], hAlign="RIGHT")
    t.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.6, colors.black), ("LINEABOVE", (0, -1), (-1, -1), 0.6, colors.black)]))
    story += [t, Spacer(1, 2 * mm), Paragraph(f"<b>Amount in words:</b> {inv['amount_in_words']}", _N)]
    if inv.get("remarks"):
        story += [Spacer(1, 2 * mm), Paragraph(f"<b>Remarks:</b> {inv['remarks']}", _N)]

    def _page(canvas, d):
        canvas.saveState()
        if draft:
            canvas.setFont("Helvetica-Bold", 60)
            canvas.setFillColor(colors.Color(0.85, 0.85, 0.85, alpha=0.5))
            canvas.translate(A4[0] / 2, A4[1] / 2)
            canvas.rotate(45)
            canvas.drawCentredString(0, 0, "CANCELLED" if inv["status"] == "CANCELLED" else "DRAFT")
        canvas.restoreState()
        canvas.setFont("Helvetica", 7)
        canvas.drawString(12 * mm, 8 * mm, "This is a computer generated invoice." + (f"  Issued by {inv['issued_by_name']}" if inv.get("issued_by_name") else ""))
        canvas.drawRightString(A4[0] - 12 * mm, 8 * mm, f"Page {d.page}")

    doc.build(story, onFirstPage=_page, onLaterPages=_page)
    return buf.getvalue()
