"""Excel version of the daily rejection value report, styled like the AI-TMS Broken Tools export
(teal header band, zebra rows, red key figures, frozen headers, filters, no gridlines)."""
import io
from datetime import datetime
from typing import Optional

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from app.schemas.reports import RejectionValueReportResponse

TEAL, ZEBRA, GREY, RED = "1E4E5C", "F2F6F7", "5B636E", "C53030"
COMPANY = "Vijay Spheroidals Pvt. Ltd."
SYSTEM = "Order Management System (OMS)"
INR = '"₹" #,##0.00'
THIN = Side(style="thin", color="D5DCE0")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)


def _fill(c): return PatternFill("solid", fgColor=c)


def _title(ws, text, sub, last_col):
    ws.sheet_view.showGridLines = False
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=last_col)
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=last_col)
    ws["A1"] = text; ws["A1"].font = Font(name="Calibri", size=16, bold=True, color=TEAL)
    ws["A2"] = sub; ws["A2"].font = Font(name="Calibri", size=10, color=GREY)
    ws.row_dimensions[1].height = 24


def _table(ws, headers, rows, widths, money_cols=(), center_cols=(), red_cols=(), date_cols=(), total=None):
    for j, h in enumerate(headers, 1):
        c = ws.cell(row=4, column=j, value=h)
        c.font = Font(name="Calibri", size=10, bold=True, color="FFFFFF"); c.fill = _fill(TEAL)
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True); c.border = BORDER
    ws.row_dimensions[4].height = 28
    for i, row in enumerate(rows):
        r = 5 + i
        for j, v in enumerate(row, 1):
            c = ws.cell(row=r, column=j, value=v)
            c.font = Font(name="Calibri", size=10, bold=j in red_cols, color=RED if j in red_cols else None)
            c.border = BORDER
            if i % 2 == 1: c.fill = _fill(ZEBRA)
            c.alignment = Alignment(horizontal="center" if j in center_cols else ("right" if j in money_cols else "left"), vertical="center")
            if j in money_cols: c.number_format = INR
            if j in date_cols: c.number_format = "dd-mmm-yyyy"
    end = 4 + len(rows)
    if total:
        r = end + 1
        for j, v in enumerate(total, 1):
            c = ws.cell(row=r, column=j, value=v)
            c.font = Font(name="Calibri", size=10, bold=True, color=TEAL); c.fill = _fill("DDE8EB"); c.border = BORDER
            c.alignment = Alignment(horizontal="center" if j in center_cols else ("right" if j in money_cols else "left"))
            if j in money_cols: c.number_format = INR
    for j, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(j)].width = w
    ws.freeze_panes = "A5"
    if rows: ws.auto_filter.ref = f"A4:{get_column_letter(len(headers))}{end}"
    ws.page_setup.orientation = "landscape"; ws.page_setup.fitToWidth = 1; ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_title_rows = "4:4"


def build_xlsx(rep: RejectionValueReportResponse, generated_by: Optional[str] = None) -> bytes:
    period = rep.from_date.strftime("%d %b %Y") if rep.from_date == rep.to_date else f"{rep.from_date.strftime('%d %b %Y')} to {rep.to_date.strftime('%d %b %Y')}"
    sub = f"{COMPANY}  |  {SYSTEM}  |  Period: {period}"
    wb = Workbook()

    # ---- Summary
    ws = wb.active; ws.title = "Summary"; ws.sheet_view.showGridLines = False
    ws.column_dimensions["A"].width = 36; ws.column_dimensions["B"].width = 58
    def band(r, text, size=11, bold=True):
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=2)
        c = ws.cell(row=r, column=1, value=text); c.font = Font(name="Calibri", size=size, bold=bold, color="FFFFFF"); c.fill = _fill(TEAL)
        c.alignment = Alignment(horizontal="left", vertical="center", indent=1)
        ws.cell(row=r, column=2).fill = _fill(TEAL)
    band(1, COMPANY.upper(), 18); ws.row_dimensions[1].height = 30
    band(2, SYSTEM, 11, False)
    ws.merge_cells("A4:B4"); ws["A4"] = "DAILY REJECTION VALUE REPORT"; ws["A4"].font = Font(name="Calibri", size=15, bold=True, color=TEAL)
    ws.merge_cells("A5:B5"); ws["A5"] = f"Period: {period}     |     Generated: {datetime.now().strftime('%d %b %Y %H:%M')} IST" + (f"     |     By: {generated_by}" if generated_by else "")
    ws["A5"].font = Font(name="Calibri", size=11, color=GREY)
    band(7, "KEY FIGURES")
    figures = [("Total rejection value", rep.total_value, True), ("Total rejected pieces", rep.total_pieces, False),
               ("Quality tickets (MRB)", rep.total_tickets, False), ("Days with rejections", len(rep.daily), False),
               ("Pieces without a price", rep.unpriced_pieces, False)]
    if rep.daily:
        worst = max(rep.daily, key=lambda d: d.value)
        figures.append(("Highest-loss day", f"{worst.day.strftime('%d-%b-%Y')}  (₹{worst.value:,.2f})", False))
    if rep.by_defect:
        top = rep.by_defect[0]
        figures.append(("Top defect by value", f"{top.defect_name or top.defect_code or 'Not recorded'}  (₹{top.value:,.2f})", False))
    r = 8
    for label, val, big in figures:
        a = ws.cell(row=r, column=1, value=label); a.font = Font(name="Calibri", size=11, bold=True, color=TEAL); a.fill = _fill(ZEBRA); a.border = BORDER
        b = ws.cell(row=r, column=2, value=val); b.alignment = Alignment(horizontal="left"); b.border = BORDER
        b.font = Font(name="Calibri", size=13 if big else 11, bold=big, color=RED if big else "000000")
        if label == "Total rejection value": b.number_format = INR
        if label == "Pieces without a price" and rep.unpriced_pieces: b.font = Font(name="Calibri", size=11, bold=True, color="B7791F")
        r += 1
    r += 1
    band(r, "HOW THIS REPORT IS CALCULATED"); r += 1
    notes = ["Counts pieces rejected by Quality (MRB) once the ticket is decided. Day = India plant day of the decision.",
             "Pieces sent for rework, concession, reclassified OK or returned to the supplier are not counted.",
             "Value = rejected pieces x product price: the PO line of the order, else the latest PO for the customer and part, else the latest schedule price.",
             "Pieces with no price anywhere are shown as 'No price' and are NOT included in the value total."]
    for n in notes:
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=2)
        c = ws.cell(row=r, column=1, value=n); c.font = Font(name="Calibri", size=10, color=GREY); c.alignment = Alignment(wrap_text=True, vertical="top")
        ws.row_dimensions[r].height = 28; r += 1
    r += 1
    ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=2)
    c = ws.cell(row=r, column=1, value="System-generated report. Values in Indian Rupees (INR)."); c.font = Font(name="Calibri", size=9, italic=True, color=GREY)

    # ---- By Day
    ws = wb.create_sheet("By Day"); _title(ws, f"Rejections by Day - {period}", sub, 6)
    rows = [[i + 1, d.day, d.tickets, d.pieces, d.value, d.unpriced_pieces] for i, d in enumerate(rep.daily)]
    _table(ws, ["S.No", "Date", "Quality Tickets", "Rejected Pcs", "Rejection Value", "Pcs Without Price"], rows, [7, 16, 16, 16, 22, 18],
           money_cols=(5,), center_cols=(1, 2, 3, 4, 6), red_cols=(5,), date_cols=(2,),
           total=["", "Total", rep.total_tickets, rep.total_pieces, rep.total_value, rep.unpriced_pieces] if rows else None)

    # ---- By Defect
    ws = wb.create_sheet("By Defect"); _title(ws, f"Rejections by Defect - {period}", sub, 5)
    rows = [[i + 1, d.defect_name or d.defect_code or "Not recorded", d.pieces, d.value,
             (d.value / rep.total_value) if rep.total_value else 0] for i, d in enumerate(rep.by_defect)]
    _table(ws, ["S.No", "Defect", "Rejected Pcs", "Rejection Value", "% of Value"], rows, [7, 34, 16, 22, 14],
           money_cols=(4,), center_cols=(1, 3, 5), red_cols=(4,),
           total=["", "Total", rep.total_pieces, rep.total_value, 1 if rep.total_value else 0] if rows else None)
    for r in range(5, 6 + len(rows)): ws.cell(row=r, column=5).number_format = "0.0%"

    # ---- Details
    ws = wb.create_sheet("Rejection Details"); _title(ws, f"Rejection Details - {period}", sub, 14)
    rows = [[n + 1, i.day, i.mrb_number, i.work_order_number or "", i.customer or "", i.part_number or "", i.part_name or "",
             i.defect_name or i.defect_code or "Not recorded", i.stage or "", i.pieces,
             i.unit_price if i.unit_price is not None else "No price", i.price_source, i.value, i.reviewed_by or ""]
            for n, i in enumerate(rep.items)]
    _table(ws, ["S.No", "Date", "MRB No.", "Work Order", "Customer", "Part No.", "Part Description", "Defect", "Stage",
                "Rejected Pcs", "Unit Price", "Price Source", "Rejection Value", "Decided By"], rows,
           [7, 13, 13, 13, 24, 16, 36, 20, 9, 12, 14, 14, 18, 18],
           money_cols=(11, 13), center_cols=(1, 2, 3, 4, 9, 10, 12), red_cols=(13,), date_cols=(2,),
           total=["", "", "", "", "", "", "", "", "Total", rep.total_pieces, "", "", rep.total_value, ""] if rows else None)

    out = io.BytesIO(); wb.save(out)
    return out.getvalue()
