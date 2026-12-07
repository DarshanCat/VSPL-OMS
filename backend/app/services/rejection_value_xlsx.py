"""Excel version of the daily rejection value report, styled like the AI-TMS Broken Tools export
(teal header band, zebra rows, red key figures, frozen headers, filters, no gridlines)."""
import io
import calendar
from datetime import date, datetime, timedelta
from typing import Dict, Optional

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


LAKH = 100000.0
STAGES = ("F1", "F2", "F3", "FI")


def _monthly_sheet(wb, rep, year: int, month: int, sales: Dict[date, float], credit_rupees: float):
    """One month in the layout the plant already knows: Sales Report (date, daily sales, weekly plan, actual weekly sales)
    beside the Rejection Report (F1, F2, F3, FI, total), all in Rs lakhs, with a totals row, credit notes and total sales."""
    name = f"Report {calendar.month_abbr[month]}-{year}"
    ws = wb.create_sheet(name)
    ws.sheet_view.showGridLines = False
    days = [date(year, month, d) for d in range(1, calendar.monthrange(year, month)[1] + 1)
            if rep.from_date <= date(year, month, d) <= rep.to_date]
    # rejection value per day per stage (lakhs)
    rej: Dict[date, Dict[str, float]] = {}
    other = False
    for it in rep.items:
        if it.day.year != year or it.day.month != month:
            continue
        st = (it.stage or "").strip().upper()
        st = st if st in STAGES else "OTHER"
        other = other or st == "OTHER"
        rej.setdefault(it.day, {})
        rej[it.day][st] = rej[it.day].get(st, 0.0) + (it.value or 0.0) / LAKH
    cols = list(STAGES) + (["OTHER"] if other else [])
    first_rej = 3
    total_col = first_rej + len(cols)
    cream, lav, green, navy = "FFF2CC", "D9D2E9", "C6E0B4", "2B2B4B"
    thin = Side(style="thin", color="000000")
    box = Border(left=thin, right=thin, top=thin, bottom=thin)
    f = lambda **k: Font(name="Calibri", size=k.pop("size", 10), **k)

    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=2)
    c = ws.cell(row=1, column=1, value=f"Sales Report {calendar.month_name[month]} -{year}")
    c.font = f(size=12, bold=True); c.fill = _fill(cream); c.alignment = Alignment(horizontal="center", vertical="center")
    ws.merge_cells(start_row=1, start_column=first_rej, end_row=1, end_column=total_col)
    c = ws.cell(row=1, column=first_rej, value="Rejection Report")
    c.font = f(size=12, bold=True); c.fill = _fill(green); c.alignment = Alignment(horizontal="center", vertical="center")
    for col in range(1, total_col + 1):
        ws.cell(row=1, column=col).border = box
    ws.row_dimensions[1].height = 24
    heads = ["Date", "Daily Sales"] + [f"{'Other' if x == 'OTHER' else x}\nRejection" for x in cols] + ["Total\nRejection"]
    for j, h in enumerate(heads, 1):
        c = ws.cell(row=2, column=j, value=h)
        c.font = f(bold=True, size=9); c.border = box
        c.fill = _fill(lav if j <= 2 else green); c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws.row_dimensions[2].height = 30

    r0 = 3
    for i, d in enumerate(days):
        r = r0 + i
        ws.cell(row=r, column=1, value=d).number_format = "dd/mm/yyyy"
        ws.cell(row=r, column=2, value=round(sales.get(d, 0.0) / LAKH, 4)).number_format = "0.00"
        for k, st in enumerate(cols):
            ws.cell(row=r, column=first_rej + k, value=round(rej.get(d, {}).get(st, 0.0), 4)).number_format = "0.00"
        a, b = get_column_letter(first_rej), get_column_letter(first_rej + len(cols) - 1)
        ws.cell(row=r, column=total_col, value=f"=SUM({a}{r}:{b}{r})").number_format = "0.00"
        for col in range(1, total_col + 1):
            cc = ws.cell(row=r, column=col); cc.border = box; cc.font = f(bold=col == total_col)
            cc.alignment = Alignment(horizontal="left" if col == 1 else "right", vertical="center")
    end = r0 + len(days) - 1
    t = end + 1
    for col in range(1, total_col + 1):
        cc = ws.cell(row=t, column=col); cc.fill = _fill(navy); cc.border = box
        cc.font = f(bold=True, color="FFFFFF"); cc.alignment = Alignment(horizontal="center" if col == 1 else "right")
        L = get_column_letter(col)
        if col == 2 or col >= first_rej:
            cc.value = f"=SUM({L}{r0}:{L}{end})"; cc.number_format = "0.00"
    ws.cell(row=t, column=total_col).fill = _fill("FFFF00"); ws.cell(row=t, column=total_col).font = f(bold=True, color="FF0000", size=11)
    ws.cell(row=t + 2, column=1, value="Credit Notes(-)\nCustomer Rejection").font = f(bold=True, size=8, color="FF0000")
    ws.cell(row=t + 2, column=1).alignment = Alignment(wrap_text=True, horizontal="center")
    c = ws.cell(row=t + 2, column=2, value=round(credit_rupees / LAKH, 4)); c.number_format = "0.00"; c.font = f(bold=True, size=12, color="FF0000")
    ws.row_dimensions[t + 2].height = 26
    ws.cell(row=t + 3, column=1, value="Total sales").font = f(bold=True, color="FFFFFF"); ws.cell(row=t + 3, column=1).fill = _fill("000000")
    c = ws.cell(row=t + 3, column=2, value=f"=B{t}-B{t + 2}"); c.number_format = "0.00"; c.font = f(bold=True, size=12, color="FFFFFF"); c.fill = _fill("000000")
    ws.merge_cells(start_row=t + 2, start_column=first_rej, end_row=t + 2, end_column=total_col - 1)
    c = ws.cell(row=t + 2, column=first_rej, value="Total Internal Rejection"); c.font = f(bold=True, size=9); c.alignment = Alignment(horizontal="center", vertical="center")
    for col in range(first_rej, total_col + 1):
        ws.cell(row=t + 2, column=col).fill = _fill("00E5E5"); ws.cell(row=t + 2, column=col).border = box
    c = ws.cell(row=t + 2, column=total_col, value=f"={get_column_letter(total_col)}{t}"); c.number_format = "0.00"; c.font = f(bold=True, size=11)
    ws.cell(row=t + 5, column=1, value="All figures in Rs lakhs. Daily sales = invoice value of goods dispatched that day. Rejection = pieces rejected by Quality (MRB) x product price, by stage. "
            "Totals are formulas and update by themselves.").font = f(size=8, italic=True, color=GREY)
    ws.column_dimensions["A"].width = 14
    ws.column_dimensions["B"].width = 13
    for col in range(first_rej, total_col + 1):
        ws.column_dimensions[get_column_letter(col)].width = 11
    ws.freeze_panes = "B3"
    ws.page_setup.orientation = "portrait"; ws.page_setup.fitToWidth = 1; ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True


def build_xlsx(rep: RejectionValueReportResponse, generated_by: Optional[str] = None,
               monthly: Optional[Dict[str, Dict]] = None) -> bytes:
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

    # ---- Month sheets (the familiar Sales + Rejection report), placed first
    sales = (monthly or {}).get("sales", {})
    credit = (monthly or {}).get("credit", {})
    y, m = rep.from_date.year, rep.from_date.month
    month_sheets = []
    while (y, m) <= (rep.to_date.year, rep.to_date.month):
        _monthly_sheet(wb, rep, y, m, sales, credit.get((y, m), 0.0))
        month_sheets.append(wb[f"Report {calendar.month_abbr[m]}-{y}"])
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    for k, sh in enumerate(month_sheets):
        wb.move_sheet(sh, offset=-(wb.index(sh) - k))
    wb.active = 0

    out = io.BytesIO(); wb.save(out)
    return out.getvalue()
