"""Daily rejection value report for Accounts: rejected pieces x product price, per plant day (IST).

Reuses MmsLinkService.rejected_pieces so there is ONE definition of "rejected pieces" in the system, and the same
price order dispatch uses (PO line of the order, else latest PO line for customer+part, else latest schedule price).
Read-only: it changes no data."""
import csv
import io
from datetime import date, datetime, timedelta, timezone
from typing import Dict, Optional, Tuple
from zoneinfo import ZoneInfo

from sqlalchemy import desc
from sqlalchemy.orm import Session

from app.models.master_data import POLine, POMaster, ScheduleMaster
from app.models.mrb import MRBReview
from app.models.rejection_type import RejectionType
from app.schemas.reports import (
    RejectionValueDay, RejectionValueDefect, RejectionValueItem, RejectionValueReportResponse,
)
from app.services.mms_link_service import MmsLinkService

IST = ZoneInfo("Asia/Kolkata")
DECIDED = ("APPROVED", "ADJUSTED", "REJECTED")
MAX_DAYS = 366


def _ist_day(dt: datetime) -> date:
    if dt.tzinfo is None:  # SQLite hands back naive UTC
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(IST).date()


class RejectionValueReportService:
    @staticmethod
    def _price(db: Session, order, cache: Dict[Tuple, Tuple[Optional[float], str]]):
        if order is None:
            return None, "NONE"
        if order.po_line is not None and order.po_line.unit_price:
            return float(order.po_line.unit_price), "PO_LINE"
        key = (order.customer_id, order.part_id)
        if key in cache:
            return cache[key]
        res: Tuple[Optional[float], str] = (None, "NONE")
        if order.customer_id and order.part_id:
            pol = (db.query(POLine).join(POMaster)
                   .filter(POMaster.customer_id == order.customer_id, POLine.part_id == order.part_id)
                   .order_by(desc(POLine.created_at)).first())
            if pol is not None and pol.unit_price:
                res = (float(pol.unit_price), "PO_MASTER")
            else:
                sch = (db.query(ScheduleMaster)
                       .filter(ScheduleMaster.customer_id == order.customer_id, ScheduleMaster.part_id == order.part_id)
                       .order_by(desc(ScheduleMaster.created_at)).first())
                if sch is not None and sch.unit_price:
                    res = (float(sch.unit_price), "SCHEDULE")
        cache[key] = res
        return res

    @staticmethod
    def build(db: Session, from_date: Optional[date] = None, to_date: Optional[date] = None) -> RejectionValueReportResponse:
        today = datetime.now(IST).date()
        to_date = to_date or today
        from_date = from_date or to_date
        if from_date > to_date:
            from_date, to_date = to_date, from_date
        if (to_date - from_date).days + 1 > MAX_DAYS:
            from_date = to_date - timedelta(days=MAX_DAYS - 1)

        # Pad the UTC window by a day each side, then bucket by IST day exactly.
        lo = datetime.combine(from_date - timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc)
        hi = datetime.combine(to_date + timedelta(days=2), datetime.min.time(), tzinfo=timezone.utc)
        rows = (db.query(MRBReview)
                .filter(MRBReview.status.in_(DECIDED), MRBReview.reviewed_at.isnot(None),
                        MRBReview.reviewed_at >= lo, MRBReview.reviewed_at < hi)
                .order_by(MRBReview.reviewed_at).all())

        names = {r.code: r.name for r in db.query(RejectionType).all()}
        cache: Dict[Tuple, Tuple[Optional[float], str]] = {}
        days: Dict[date, RejectionValueDay] = {}
        defects: Dict[Optional[str], RejectionValueDefect] = {}
        items = []
        for m in rows:
            day = _ist_day(m.reviewed_at)
            if day < from_date or day > to_date:
                continue
            pieces = MmsLinkService.rejected_pieces(m)
            if pieces <= 0:
                continue
            wo = m.work_order
            order = wo.order if wo is not None else None
            price, source = RejectionValueReportService._price(db, order, cache)
            value = round(pieces * price, 2) if price is not None else 0.0
            code = m.verified_defect_code or m.reported_defect_code
            part = order.part if order is not None else None
            cust = order.customer if order is not None else None
            items.append(RejectionValueItem(
                day=day, mrb_number=m.mrb_number, work_order_number=wo.wo_number if wo is not None else None,
                customer=(getattr(cust, "name", None) or getattr(cust, "customer_code", None)) if cust is not None else None,
                part_number=part.part_number if part is not None else None,
                part_name=part.description if part is not None else None,
                defect_code=code, defect_name=names.get(code) if code else None, stage=m.stage,
                pieces=pieces, unit_price=price, price_source=source, value=value, reviewed_by=m.reviewed_by_name,
            ))
            d = days.setdefault(day, RejectionValueDay(day=day))
            d.tickets += 1
            d.pieces += pieces
            d.value = round(d.value + value, 2)
            if price is None:
                d.unpriced_pieces += pieces
            df = defects.setdefault(code, RejectionValueDefect(defect_code=code, defect_name=names.get(code) if code else None))
            df.pieces += pieces
            df.value = round(df.value + value, 2)

        daily = [days[k] for k in sorted(days)]
        return RejectionValueReportResponse(
            from_date=from_date, to_date=to_date,
            total_tickets=sum(d.tickets for d in daily), total_pieces=sum(d.pieces for d in daily),
            total_value=round(sum(d.value for d in daily), 2),
            unpriced_pieces=sum(d.unpriced_pieces for d in daily),
            daily=daily, by_defect=sorted(defects.values(), key=lambda x: -x.value),
            items=sorted(items, key=lambda i: (i.day, i.mrb_number), reverse=True),
        )

    @staticmethod
    def monthly_figures(db: Session, rep: RejectionValueReportResponse) -> Dict[str, Dict]:
        """Figures for the month-style Excel (Sales Report + Rejection Report): daily sales (dispatch value per IST day,
        rupees) and customer-return credit notes per month (rupees). Read-only."""
        from app.models.customer_return import CustomerReturn
        from app.models.dispatch import Dispatch
        lo = datetime.combine(rep.from_date - timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc)
        hi = datetime.combine(rep.to_date + timedelta(days=2), datetime.min.time(), tzinfo=timezone.utc)
        sales: Dict[date, float] = {}
        for d in db.query(Dispatch).filter(Dispatch.dispatch_date >= lo, Dispatch.dispatch_date < hi).all():
            if d.dispatch_date is None:
                continue
            day = _ist_day(d.dispatch_date)
            if rep.from_date <= day <= rep.to_date:
                sales[day] = sales.get(day, 0.0) + float(d.total_invoice_value or 0)
        credit: Dict[Tuple[int, int], float] = {}
        for r in db.query(CustomerReturn).filter(CustomerReturn.complaint_date >= lo, CustomerReturn.complaint_date < hi).all():
            if r.complaint_date is None:
                continue
            day = _ist_day(r.complaint_date)
            if rep.from_date <= day <= rep.to_date:
                credit[(day.year, day.month)] = credit.get((day.year, day.month), 0.0) + float(r.total_return_value or 0)
        return {"sales": sales, "credit": credit}

    @staticmethod
    def to_csv(rep: RejectionValueReportResponse, generated_by: Optional[str] = None) -> str:
        """Accounts-ready CSV: title block, summary, day-wise and defect-wise totals, then the ticket details.
        Starts with a UTF-8 BOM so Excel opens it correctly."""
        buf = io.StringIO()
        buf.write("\ufeff")
        w = csv.writer(buf)
        period = rep.from_date.isoformat() if rep.from_date == rep.to_date else f"{rep.from_date.isoformat()} to {rep.to_date.isoformat()}"
        money = lambda v: f"{v:.2f}"  # plain numbers so Excel can total them
        w.writerow(["VIJAY SPHEROIDALS PVT LTD"])
        w.writerow(["DAILY REJECTION VALUE REPORT"])
        w.writerow(["Period", period])
        w.writerow(["Generated on (IST)", datetime.now(IST).strftime("%d-%b-%Y %H:%M")])
        if generated_by:
            w.writerow(["Generated by", generated_by])
        w.writerow(["Basis", "Rejected pieces decided by Quality (MRB), valued at product price. Day = India plant day of the decision. "
                    "Pieces sent for rework, concession, reclassified OK or returned to supplier are excluded."])
        w.writerow(["Price source", "PO line of the order; else latest PO for the customer and part; else latest schedule price. "
                    "PO_LINE / PO_MASTER / SCHEDULE / NONE shown against each row."])
        w.writerow([])
        w.writerow(["SUMMARY"])
        w.writerow(["Total rejection value (INR)", money(rep.total_value)])
        w.writerow(["Total rejected pieces", rep.total_pieces])
        w.writerow(["Quality tickets", rep.total_tickets])
        w.writerow(["Pieces without a price (not in value)", rep.unpriced_pieces])
        w.writerow([])
        w.writerow(["DAY-WISE SUMMARY"])
        w.writerow(["Date", "Tickets", "Rejected Pcs", "Rejection Value (INR)", "Pcs Without Price"])
        for d in rep.daily:
            w.writerow([d.day.strftime("%d-%b-%Y"), d.tickets, d.pieces, money(d.value), d.unpriced_pieces])
        w.writerow(["Total", rep.total_tickets, rep.total_pieces, money(rep.total_value), rep.unpriced_pieces])
        w.writerow([])
        w.writerow(["DEFECT-WISE SUMMARY"])
        w.writerow(["Defect", "Rejected Pcs", "Rejection Value (INR)", "% of Value"])
        for d in rep.by_defect:
            pct = f"{(d.value / rep.total_value * 100):.1f}%" if rep.total_value else "-"
            w.writerow([d.defect_name or d.defect_code or "Not recorded", d.pieces, money(d.value), pct])
        w.writerow([])
        w.writerow(["REJECTION DETAILS"])
        w.writerow(["Date", "MRB No.", "Work Order", "Customer", "Part No.", "Part Description", "Defect", "Stage",
                    "Rejected Pcs", "Unit Price (INR)", "Price Source", "Rejection Value (INR)", "Decided By"])
        for i in rep.items:
            w.writerow([i.day.strftime("%d-%b-%Y"), i.mrb_number, i.work_order_number or "", i.customer or "",
                        i.part_number or "", i.part_name or "", i.defect_name or i.defect_code or "Not recorded",
                        i.stage or "", i.pieces, "NO PRICE" if i.unit_price is None else money(i.unit_price),
                        i.price_source, money(i.value), i.reviewed_by or ""])
        w.writerow(["TOTAL", "", "", "", "", "", "", "", rep.total_pieces, "", "", money(rep.total_value), ""])
        if rep.unpriced_pieces:
            w.writerow([])
            w.writerow(["NOTE", f"{rep.unpriced_pieces} rejected pieces have no price in PO Master or Schedule and are NOT included in the value total."])
        w.writerow([])
        w.writerow(["System-generated report from VSPL SMES. Values in Indian Rupees (INR)."])
        return buf.getvalue()
