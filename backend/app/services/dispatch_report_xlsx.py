"""Excel for the Dispatch Center report, in the same professional style as the rejection report."""
import io
from datetime import datetime
from typing import Any, Dict, Optional

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font

from app.services.rejection_value_xlsx import COMPANY, GREY, RED, SYSTEM, TEAL, ZEBRA, BORDER, INR, _fill, _table, _title

MONTHS = ["", "January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]


def build_dispatch_xlsx(rep: Dict[str, Any], generated_by: Optional[str] = None) -> bytes:
    f, t = rep["from_date"], rep["to_date"]
    period = f.strftime("%d %b %Y") if f == t else f"{f.strftime('%d %b %Y')} to {t.strftime('%d %b %Y')}"
    sub = f"{COMPANY}  |  {SYSTEM}  |  Period: {period}"
    T = rep["totals"]
    wb = Workbook()

    ws = wb.active; ws.title = "Summary"; ws.sheet_view.showGridLines = False
    ws.column_dimensions["A"].width = 38; ws.column_dimensions["B"].width = 30
    def band(r, text, size=11, bold=True):
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=2)
        c = ws.cell(row=r, column=1, value=text); c.font = Font(name="Calibri", size=size, bold=bold, color="FFFFFF"); c.fill = _fill(TEAL)
        c.alignment = Alignment(horizontal="left", vertical="center", indent=1); ws.cell(row=r, column=2).fill = _fill(TEAL)
    band(1, COMPANY.upper(), 18); ws.row_dimensions[1].height = 30
    band(2, SYSTEM, 11, False)
    ws.merge_cells("A4:B4"); ws["A4"] = "DISPATCH CENTER REPORT"; ws["A4"].font = Font(name="Calibri", size=15, bold=True, color=TEAL)
    ws.merge_cells("A5:B5")
    ws["A5"] = f"Period: {period}     |     Generated: {datetime.now().strftime('%d %b %Y %H:%M')} IST" + (f"     |     By: {generated_by}" if generated_by else "")
    ws["A5"].font = Font(name="Calibri", size=11, color=GREY)
    rows = [("SHIPPED IN THE PERIOD", None, None),
            ("Shipments", T["shipments"], None), ("Pieces dispatched", T["pieces"], None), ("Dispatch value", T["value"], "money"),
            ("INVOICES (shipped in the period)", None, None),
            ("Invoices", T["invoices"], None), ("Billed", T["billed"], "money"), ("Collected so far", T["collected"], "money"),
            ("Outstanding", T["outstanding"], "money"),
            ("PAYMENTS RECEIVED IN THE PERIOD", None, None),
            ("Payments", T["payments_count"], None), ("Amount received", T["payments_received"], "money"),
            ("CUSTOMER RETURNS", None, None),
            ("Returns logged", T["returns"], None), ("Returned pieces", T["returns_pieces"], None), ("Return value", T["returns_value"], "money"),
            ("READY FOR DISPATCH (right now)", None, None),
            ("Work orders ready", T["ready_orders"], None), ("Pieces ready", T["ready_pieces"], None), ("Value ready", T["ready_value"], "money")]
    r = 7
    for label, val, kind in rows:
        if val is None:
            band(r, label)
        else:
            a = ws.cell(row=r, column=1, value=label); a.font = Font(name="Calibri", size=11, bold=True, color=TEAL); a.fill = _fill(ZEBRA); a.border = BORDER
            b = ws.cell(row=r, column=2, value=val); b.border = BORDER; b.alignment = Alignment(horizontal="left")
            b.font = Font(name="Calibri", size=11, bold=label in ("Dispatch value", "Outstanding"), color=RED if label == "Outstanding" else "000000")
            if kind == "money": b.number_format = INR
        r += 1
    r += 1
    ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=2)
    c = ws.cell(row=r, column=1, value="Day = India plant day. Values in Indian Rupees (INR). The ready-for-dispatch figures are a snapshot at download time.")
    c.font = Font(name="Calibri", size=9, italic=True, color=GREY)

    ws = wb.create_sheet("Daily"); _title(ws, f"Daily Dispatch - {period}", sub, 5)
    rows = [[i + 1, d["day"], d["shipments"], d["pieces"], d["value"]] for i, d in enumerate(rep["daily"])]
    _table(ws, ["S.No", "Date", "Shipments", "Pieces", "Dispatch Value"], rows, [7, 16, 14, 14, 22], money_cols=(5,), center_cols=(1, 2, 3, 4), red_cols=(5,), date_cols=(2,),
           total=["", "Total", T["shipments"], T["pieces"], T["value"]] if rows else None)

    ws = wb.create_sheet("Monthly"); _title(ws, f"Monthly Dispatch - {period}", sub, 5)
    rows = [[i + 1, f"{MONTHS[m['month']]} {m['year']}", m["shipments"], m["pieces"], m["value"]] for i, m in enumerate(rep["monthly"])]
    _table(ws, ["S.No", "Month", "Shipments", "Pieces", "Dispatch Value"], rows, [7, 20, 14, 14, 22], money_cols=(5,), center_cols=(1, 2, 3, 4), red_cols=(5,),
           total=["", "Total", T["shipments"], T["pieces"], T["value"]] if rows else None)

    ws = wb.create_sheet("Dispatch Details"); _title(ws, f"Dispatch Details - {period}", sub, 13)
    rows = [[i + 1, s["day"], s["invoice_number"], s["wo_number"] or "", s["customer"] or "", s["customer_po"] or "", s["part_number"] or "", s["qty"],
             s["unit_price"], s["value"], s["payment_status"], s["paid"], s["vehicle"] or ""] for i, s in enumerate(rep["shipments"])]
    _table(ws, ["S.No", "Date", "Invoice No.", "Work Order", "Customer", "Customer PO", "Part No.", "Pcs", "Price / Pc", "Value", "Payment", "Paid", "Vehicle"], rows,
           [7, 13, 18, 13, 28, 22, 16, 9, 13, 16, 13, 14, 16], money_cols=(9, 10, 12), center_cols=(1, 2, 4, 8, 11), red_cols=(10,), date_cols=(2,),
           total=["", "", "", "", "", "", "Total", T["pieces"], "", T["value"], "", "", ""] if rows else None)

    ws = wb.create_sheet("Invoices & Payments"); _title(ws, f"Invoices & Payment Realization - {period}", sub, 9)
    rows = [[i + 1, v["day"], v["invoice_number"], v["customer"] or "", v["work_orders"], v["pieces"], v["amount"], v["paid"], v["outstanding"], v["status"]] for i, v in enumerate(rep["invoices"])]
    _table(ws, ["S.No", "Date", "Invoice No.", "Customer", "Work Orders", "Pcs", "Amount", "Collected", "Outstanding", "Status"], rows,
           [7, 13, 18, 28, 26, 9, 16, 16, 16, 12], money_cols=(7, 8, 9), center_cols=(1, 2, 6, 10), red_cols=(9,), date_cols=(2,),
           total=["", "", "", "", "Total", T["pieces"], T["billed"], T["collected"], T["outstanding"], ""] if rows else None)

    ws = wb.create_sheet("Payments Received"); _title(ws, f"Payments Received - {period}", sub, 6)
    rows = [[i + 1, p["day"], p["invoice_number"], p["amount"], p["mode"] or "", p["reference"] or ""] for i, p in enumerate(rep["payments"])]
    _table(ws, ["S.No", "Date", "Invoice No.", "Amount", "Mode", "Reference"], rows, [7, 13, 18, 18, 14, 28], money_cols=(4,), center_cols=(1, 2, 5), date_cols=(2,),
           total=["", "", "Total", T["payments_received"], "", ""] if rows else None)

    ws = wb.create_sheet("Customer Returns"); _title(ws, f"Customer Complaints & Returns - {period}", sub, 11)
    rows = [[i + 1, r_["day"], r_["return_number"], r_["customer"], r_["invoice_number"] or "", r_["wo_number"] or "", r_["part_number"], r_["qty"], r_["value"], r_["status"], r_["reason"]] for i, r_ in enumerate(rep["returns"])]
    _table(ws, ["S.No", "Date", "Return No.", "Customer", "Invoice No.", "Work Order", "Part No.", "Pcs", "Value", "Status", "Reason"], rows,
           [7, 13, 14, 28, 18, 13, 16, 8, 16, 20, 44], money_cols=(9,), center_cols=(1, 2, 8), red_cols=(9,), date_cols=(2,),
           total=["", "", "", "", "", "", "Total", T["returns_pieces"], T["returns_value"], "", ""] if rows else None)

    ws = wb.create_sheet("Ready for Dispatch"); _title(ws, f"Ready for Dispatch Queue - snapshot {datetime.now().strftime('%d %b %Y %H:%M')} IST", sub, 9)
    rows = [[i + 1, q["wo_number"], q["customer"], q["customer_po"], q["part_number"], q["order_qty"], q["ready"], q["shipped"], q["value"]] for i, q in enumerate(rep["ready"])]
    _table(ws, ["S.No", "Work Order", "Customer", "Customer PO", "Part No.", "Order Qty", "Ready Pcs", "Shipped", "Ready Value"], rows,
           [7, 13, 30, 24, 16, 11, 11, 10, 16], money_cols=(9,), center_cols=(1, 2, 6, 7, 8),
           total=["", "", "", "", "Total", "", T["ready_pieces"], "", T["ready_value"]] if rows else None)

    out = io.BytesIO(); wb.save(out)
    return out.getvalue()
