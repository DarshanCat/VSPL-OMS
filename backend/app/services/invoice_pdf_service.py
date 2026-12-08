"""A4 tax invoice PDF in the familiar Tally layout (ReportLab, pure Python).
Reads only the invoice dict (SalesInvoiceService.serialize plus a few company extras), so a reprint never changes."""
from collections import OrderedDict
from decimal import Decimal, ROUND_HALF_UP
from io import BytesIO
from typing import Dict, List

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.services.sales_invoice_service import amount_in_words

_ss = getSampleStyleSheet()
_N = ParagraphStyle("n", parent=_ss["Normal"], fontName="Helvetica", fontSize=8, leading=10)
_S = ParagraphStyle("s", parent=_N, fontSize=7, leading=8.6)
_B = ParagraphStyle("b", parent=_N, fontName="Helvetica-Bold")
_BC = ParagraphStyle("bc", parent=_B, alignment=1)
_BR = ParagraphStyle("br", parent=_B, alignment=2)
_T = ParagraphStyle("t", parent=_N, fontName="Helvetica-Bold", fontSize=12, leading=15, alignment=1)
_CO = ParagraphStyle("co", parent=_N, fontName="Helvetica-Bold", fontSize=11, leading=13)
_C = ParagraphStyle("c", parent=_N, alignment=1)
_R = ParagraphStyle("r", parent=_N, alignment=2)
_RED = ParagraphStyle("red", parent=_N, textColor=colors.HexColor("#b91c1c"))
_BLACK = colors.black
_GREY = colors.HexColor("#9ca3af")


def _esc(text) -> str:
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\n", "<br/>")


def _p(text, style=_N):
    return Paragraph(_esc(text) if text not in (None, "") else "&nbsp;", style)


def _money(v) -> str:
    return f"{float(v or 0):,.2f}"


def _q(x: Decimal) -> Decimal:
    return x.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _rate(r) -> str:
    return "-" if r is None else f"{float(r):g}%"


def _tax_groups(inv: Dict) -> "OrderedDict[float, Decimal]":
    """Taxable value per GST rate, in the same way the totals were worked."""
    g: "OrderedDict[float, Decimal]" = OrderedDict()
    for l in inv["lines"]:
        r = float(l["gst_rate"]) if l.get("gst_rate") is not None else 0.0
        g[r] = g.get(r, Decimal("0")) + Decimal(str(l["amount"] or 0))
    return g


def render_invoice_pdf(inv: Dict) -> bytes:
    """`inv` is SalesInvoiceService.serialize(...) (optionally with seller_pan, bank_details, terms)."""
    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=10 * mm, rightMargin=10 * mm, topMargin=10 * mm, bottomMargin=14 * mm,
                            title=inv.get("invoice_number") or "Draft invoice")
    W = A4[0] - 20 * mm
    draft = inv["status"] != "ISSUED"
    mode = inv.get("tax_mode")
    box = [("BOX", (0, 0), (-1, -1), 0.8, _BLACK)]
    story: List = []

    title = "TAX INVOICE" + ("  (DRAFT - NOT VALID)" if inv["status"] == "DRAFT" else "  (CANCELLED)" if inv["status"] == "CANCELLED" else "")
    story += [Paragraph(title, _T), Spacer(1, 1.5 * mm)]

    # what still stops this invoice from being issued: shown on a draft so a blank HSN / GST / company is explained
    if inv["status"] == "DRAFT" and inv.get("issues"):
        items = "".join(f"&bull; {_esc(i)}<br/>" for i in inv["issues"][:12])
        more = f"<br/>...and {len(inv['issues']) - 12} more" if len(inv["issues"]) > 12 else ""
        warn = Table([[Paragraph(f"<b>Not ready to issue - fix these first:</b><br/>{items}{more}", _RED)]], colWidths=[W])
        warn.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.8, colors.HexColor("#b91c1c")), ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#fef2f2"))]))
        story += [warn, Spacer(1, 1.5 * mm)]

    # ---- header block: seller / consignee / buyer on the left, invoice particulars on the right
    if inv.get("seller_name"):
        seller = (f"<font size=11><b>{_esc(inv['seller_name'])}</b></font><br/>{_esc(inv.get('seller_address') or '')}<br/>"
                  f"GSTIN/UIN: <b>{_esc(inv.get('seller_gstin') or '-')}</b><br/>State Code: {_esc(inv.get('seller_state_code') or '-')}"
                  + (f"<br/>PAN: {_esc(inv['seller_pan'])}" if inv.get("seller_pan") else ""))
    else:
        seller = "<font color='#b91c1c'><b>Company profile not set</b><br/>Add it in Accounts &gt; Invoice settings.</font>"
    consignee = f"Consignee (Ship to)<br/><b>{_esc(inv.get('bill_to_name') or '-')}</b><br/>{_esc(inv.get('ship_to_address') or inv.get('bill_to_address') or '-')}"
    buyer = (f"Buyer (Bill to)<br/><b>{_esc(inv.get('bill_to_name') or '-')}</b><br/>{_esc(inv.get('bill_to_address') or '-')}<br/>"
             f"GSTIN/UIN: <b>{_esc(inv.get('bill_to_gstin') or '-')}</b><br/>Place of Supply: {_esc(inv.get('place_of_supply') or '-')}")
    left = Table([[Paragraph(seller, _N)], [Paragraph(consignee, _N)], [Paragraph(buyer, _N)]], colWidths=[W * 0.55])
    left.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, 1), 0.5, _BLACK), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                              ("LEFTPADDING", (0, 0), (-1, -1), 4), ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))

    def kv(k, v):
        return [Paragraph(f"{k}<br/><b>{_esc(v) if v else '-'}</b>", _N)]
    right = Table(
        [[kv("Invoice No.", inv.get("invoice_number") or "Not issued")[0], kv("Dated", inv.get("invoice_date"))[0]],
         [kv("Buyer's Order No. (Customer PO)", inv.get("customer_po"))[0], kv("E-way Bill No.", inv.get("eway_bill_no"))[0]],
         [kv("Transporter", inv.get("transporter"))[0], kv("Vehicle No.", inv.get("vehicle_number"))[0]],
         [kv("Mode of tax", {"INTRA": "CGST + SGST", "INTER": "IGST"}.get(mode or "", "Not set"))[0], kv("Place of Supply", inv.get("place_of_supply"))[0]]],
        colWidths=[W * 0.225, W * 0.225])
    right.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, _GREY), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                               ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    head = Table([[left, right]], colWidths=[W * 0.55, W * 0.45])
    head.setStyle(TableStyle(box + [("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEAFTER", (0, 0), (0, 0), 0.8, _BLACK),
                                    ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                                    ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))
    story += [head]

    # ---- items, with the tax rows inside the same table like Tally
    cw = [W * 0.045, W * 0.345, W * 0.09, W * 0.065, W * 0.10, W * 0.12, W * 0.07, W * 0.165]
    rows = [[_p("Sl", _BC), _p("Description of Goods", _B), _p("HSN/SAC", _BC), _p("GST %", _BC), _p("Quantity", _BR), _p("Rate", _BR), _p("per", _BC), _p("Amount", _BR)]]
    total_qty = 0
    unit = "NOS"
    for l in inv["lines"]:
        desc = f"<b>{_esc(l['part_number'] or '-')}</b>"
        if l.get("description"):
            desc += f"<br/>{_esc(l['description'])}"
        if l.get("customer_part_number"):
            desc += f"<br/>Cust part: {_esc(l['customer_part_number'])}"
        desc += (f"<br/><font size=7><b>PO:</b> {_esc(l.get('customer_po') or '-')} &nbsp;|&nbsp; <b>OAR:</b> {_esc(l['oar_number'] or '-')}"
                 f" &nbsp;|&nbsp; <b>WO:</b> {_esc(l['wo_number'] or '-')}</font>")
        unit = l.get("unit") or unit
        total_qty += int(l.get("qty") or 0)
        rows.append([_p(l["line_no"], _C), Paragraph(desc, _N), _p(l.get("hsn_code") or "-", _C), _p(_rate(l.get("gst_rate")), _C),
                     _p(f"{l['qty']} {l.get('unit') or ''}", _R), _p(_money(l["rate"]), _R), _p(l.get("unit") or "", _C), _p(_money(l["amount"]), _R)])
    groups = _tax_groups(inv)
    first_tax = len(rows)
    rows.append([_p(""), Paragraph("<b>Taxable value</b>", _R), "", "", "", "", "", _p(_money(inv["taxable_total"]), _R)])
    if mode == "INTRA":
        for r, base in groups.items():
            half = _q(base * Decimal(str(r)) / Decimal("200"))
            rows.append([_p(""), Paragraph(f"<i>Output CGST @ {r / 2:g}%</i>", _R), "", "", "", _p(f"{r / 2:g}", _R), _p("%", _C), _p(_money(half), _R)])
            rows.append([_p(""), Paragraph(f"<i>Output SGST @ {r / 2:g}%</i>", _R), "", "", "", _p(f"{r / 2:g}", _R), _p("%", _C), _p(_money(half), _R)])
    elif mode == "INTER":
        for r, base in groups.items():
            rows.append([_p(""), Paragraph(f"<i>Output IGST @ {r:g}%</i>", _R), "", "", "", _p(f"{r:g}", _R), _p("%", _C), _p(_money(_q(base * Decimal(str(r)) / Decimal("100"))), _R)])
    else:
        rows.append([_p(""), Paragraph("<font color='#b91c1c'><i>GST not applied: set the company and customer state code so CGST/SGST or IGST can be worked</i></font>", _R), "", "", "", "", "", _p("")])
    rows.append([_p(""), Paragraph("<i>Round off</i>", _R), "", "", "", "", "", _p(_money(inv["round_off"]), _R)])
    rows.append([_p(""), Paragraph("Total", _BR), "", "", _p(f"{total_qty} {unit}", _BR), "", "", _p("INR " + _money(inv["grand_total"]), _BR)])
    items = Table(rows, colWidths=cw, repeatRows=1)
    last = len(rows) - 1
    st = box + [("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f3f4f6")), ("LINEBELOW", (0, 0), (-1, 0), 0.6, _BLACK),
                ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEAFTER", (0, 0), (-2, last), 0.4, _GREY),
                ("LINEABOVE", (0, first_tax), (-1, first_tax), 0.5, _BLACK), ("LINEABOVE", (0, last), (-1, last), 0.8, _BLACK),
                ("SPAN", (1, first_tax), (6, first_tax))]
    st.append(("TOPPADDING", (0, first_tax + 1), (-1, last), 1))
    story += [items.setStyle(TableStyle(st)) or items]

    # ---- amount in words
    words = Table([[Paragraph(f"<font size=7>Amount Chargeable (in words)</font><br/><b>{_esc(inv['amount_in_words'])}</b>", _N), Paragraph("<font size=7>E. &amp; O.E.</font>", _R)]],
                  colWidths=[W * 0.85, W * 0.15])
    words.setStyle(TableStyle(box))
    story += [words]

    # ---- HSN / SAC summary
    hs: "OrderedDict[tuple, Decimal]" = OrderedDict()
    for l in inv["lines"]:
        k = (l.get("hsn_code") or "-", float(l["gst_rate"]) if l.get("gst_rate") is not None else 0.0)
        hs[k] = hs.get(k, Decimal("0")) + Decimal(str(l["amount"] or 0))
    if mode == "INTER":
        hdr = ["HSN/SAC", "Taxable Value", "Integrated Tax\nRate", "Amount", "Total Tax Amount"]
        cws = [W * 0.2, W * 0.25, W * 0.2, W * 0.15, W * 0.2]
    else:
        hdr = ["HSN/SAC", "Taxable Value", "Central Tax\nRate", "Amount", "State Tax\nRate", "Amount", "Total Tax Amount"]
        cws = [W * 0.17, W * 0.19, W * 0.11, W * 0.14, W * 0.11, W * 0.14, W * 0.14]
    hrows = [[_p(h, _BC) for h in hdr]]
    t_base = t_tax = Decimal("0")
    for (hsn, r), base in hs.items():
        if mode == "INTER":
            tax = _q(base * Decimal(str(r)) / Decimal("100"))
            hrows.append([_p(hsn, _C), _p(_money(base), _R), _p(f"{r:g}%", _C), _p(_money(tax), _R), _p(_money(tax), _R)])
        else:
            half = _q(base * Decimal(str(r)) / Decimal("200")) if mode == "INTRA" else Decimal("0")
            tax = half * 2
            hrows.append([_p(hsn, _C), _p(_money(base), _R), _p(f"{r / 2:g}%", _C), _p(_money(half), _R), _p(f"{r / 2:g}%", _C), _p(_money(half), _R), _p(_money(tax), _R)])
        t_base += base
        t_tax += tax
    tot_row = [_p("Total", _BC), _p(_money(t_base), _BR)]
    if mode == "INTER":
        tot_row += [_p(""), _p(_money(t_tax), _BR), _p(_money(t_tax), _BR)]
    else:
        tot_row += [_p(""), _p(_money(t_tax / 2), _BR), _p(""), _p(_money(t_tax / 2), _BR), _p(_money(t_tax), _BR)]
    hrows.append(tot_row)
    hsn_t = Table(hrows, colWidths=cws)
    hsn_t.setStyle(TableStyle(box + [("GRID", (0, 0), (-1, -1), 0.4, _GREY), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f3f4f6")), ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
    tax_words = Table([[Paragraph(f"<font size=7>Tax Amount (in words)</font> : <b>{_esc(amount_in_words(t_tax))}</b>", _N)]], colWidths=[W])
    tax_words.setStyle(TableStyle(box))
    if mode in ("INTRA", "INTER"):
        story += [hsn_t, tax_words]

    # ---- bank / declaration / signature
    foot_left = []
    if inv.get("bank_details"):
        foot_left.append(f"<b>Company's Bank Details</b><br/>{_esc(inv['bank_details'])}")
    foot_left.append("<b>Declaration</b><br/>" + (_esc(inv["terms"]) if inv.get("terms") else "We declare that this invoice shows the actual price of the goods described and that all particulars are true and correct."))
    if inv.get("remarks"):
        foot_left.append(f"<b>Remarks</b>: {_esc(inv['remarks'])}")
    sign = f"for <b>{_esc(inv.get('seller_name') or 'the Company')}</b><br/><br/><br/><br/>Authorised Signatory" + (f"<br/><font size=7>Issued by {_esc(inv['issued_by_name'])}</font>" if inv.get("issued_by_name") else "")
    foot = Table([[Paragraph("<br/><br/>".join(foot_left), _S), Paragraph(sign, _R)]], colWidths=[W * 0.62, W * 0.38])
    foot.setStyle(TableStyle(box + [("LINEAFTER", (0, 0), (0, 0), 0.4, _GREY), ("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
    story += [KeepTogether([foot]), Spacer(1, 1 * mm), Paragraph("This is a Computer Generated Invoice", ParagraphStyle("cg", parent=_S, alignment=1))]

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
        canvas.drawRightString(A4[0] - 10 * mm, 8 * mm, f"Page {d.page}")

    doc.build(story, onFirstPage=_page, onLaterPages=_page)
    return buf.getvalue()
