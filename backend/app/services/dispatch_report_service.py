"""Dispatch Center reports: what the Dispatch Center tabs show (ready queue, shipments and invoices, payments, customer
returns) for a date range, rolled up by day and by month, for the dashboard page and the Excel download. Read-only.
Day = India plant day (IST)."""
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

IST = ZoneInfo("Asia/Kolkata")
MAX_DAYS = 400


def _day(dt: datetime) -> date:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(IST).date()


def _window(from_date: date, to_date: date):
    lo = datetime.combine(from_date - timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc)
    hi = datetime.combine(to_date + timedelta(days=2), datetime.min.time(), tzinfo=timezone.utc)
    return lo, hi


class DispatchReportService:
    @staticmethod
    def build(db: Session, from_date: Optional[date] = None, to_date: Optional[date] = None) -> Dict[str, Any]:
        from app.models.accounts import InvoicePayment
        from app.models.customer_return import CustomerReturn
        from app.models.dispatch import Dispatch
        from app.services.dispatch_service import DispatchService
        today = datetime.now(IST).date()
        to_date = to_date or today
        from_date = from_date or to_date
        if from_date > to_date:
            from_date, to_date = to_date, from_date
        if (to_date - from_date).days + 1 > MAX_DAYS:
            from_date = to_date - timedelta(days=MAX_DAYS - 1)
        lo, hi = _window(from_date, to_date)

        # ---- shipments in the range
        shipments: List[Dict[str, Any]] = []
        for d in db.query(Dispatch).filter(Dispatch.dispatch_date >= lo, Dispatch.dispatch_date < hi).all():
            if d.dispatch_date is None:
                continue
            day = _day(d.dispatch_date)
            if not (from_date <= day <= to_date):
                continue
            wo = d.work_order
            order = wo.order if wo is not None else None
            shipments.append({
                "day": day, "invoice_number": d.invoice_number, "wo_number": wo.wo_number if wo else None,
                "customer": (order.customer.name if order and order.customer else None),
                "customer_po": d.customer_po or (order.customer_po if order else None),
                "part_number": order.part.part_number if (order and order.part) else None,
                "qty": d.dispatched_qty or 0, "unit_price": d.unit_price or 0.0, "value": d.total_invoice_value or 0.0,
                "payment_status": d.payment_status, "paid": d.paid_amount or 0.0,
                "transporter": d.transporter, "vehicle": d.vehicle_number,
            })
        shipments.sort(key=lambda r: (r["day"], r["invoice_number"] or ""), reverse=True)

        daily: Dict[date, Dict[str, Any]] = {}
        monthly: Dict[tuple, Dict[str, Any]] = {}
        for r in shipments:
            a = daily.setdefault(r["day"], {"day": r["day"], "shipments": 0, "pieces": 0, "value": 0.0})
            m = monthly.setdefault((r["day"].year, r["day"].month), {"year": r["day"].year, "month": r["day"].month,
                                                                      "shipments": 0, "pieces": 0, "value": 0.0})
            for x in (a, m):
                x["shipments"] += 1
                x["pieces"] += r["qty"]
                x["value"] = round(x["value"] + r["value"], 2)

        # ---- invoices (those shipped in the range) with what has been collected so far
        inv: Dict[str, Dict[str, Any]] = {}
        for r in shipments:
            n = r["invoice_number"] or "-"
            i = inv.setdefault(n, {"invoice_number": n, "first_day": r["day"], "customer": r["customer"], "wos": set(), "pieces": 0,
                                   "amount": 0.0, "paid_on_dispatch": 0.0})
            i["first_day"] = min(i["first_day"], r["day"])
            i["wos"].add(r["wo_number"] or "")
            i["pieces"] += r["qty"]
            i["amount"] = round(i["amount"] + r["value"], 2)
            i["paid_on_dispatch"] = round(i["paid_on_dispatch"] + r["paid"], 2)
        pay_by_inv: Dict[str, float] = {}
        if inv:
            for p in db.query(InvoicePayment).filter(InvoicePayment.invoice_number.in_(list(inv))).all():
                pay_by_inv[p.invoice_number] = pay_by_inv.get(p.invoice_number, 0.0) + float(p.amount or 0)
        invoices = []
        for n, i in inv.items():
            paid = round(pay_by_inv.get(n, i["paid_on_dispatch"]), 2)
            out = round(i["amount"] - paid, 2)
            invoices.append({"invoice_number": n, "day": i["first_day"], "customer": i["customer"],
                             "work_orders": ", ".join(sorted(w for w in i["wos"] if w)), "pieces": i["pieces"],
                             "amount": i["amount"], "paid": paid, "outstanding": max(out, 0.0),
                             "status": "PAID" if (i["amount"] > 0 and out <= 0.005) else ("PARTIAL" if paid > 0 else "UNPAID")})
        invoices.sort(key=lambda r: (r["day"], r["invoice_number"]), reverse=True)

        # ---- payments received in the range
        payments = []
        for p in db.query(InvoicePayment).filter(InvoicePayment.received_date >= from_date, InvoicePayment.received_date <= to_date).all():
            payments.append({"day": p.received_date, "invoice_number": p.invoice_number, "amount": float(p.amount or 0),
                             "mode": p.mode, "reference": p.reference, "recorded_by": p.recorded_by_name})
        payments.sort(key=lambda r: r["day"], reverse=True)

        # ---- customer returns in the range
        returns = []
        for r in db.query(CustomerReturn).filter(CustomerReturn.complaint_date >= lo, CustomerReturn.complaint_date < hi).all():
            if r.complaint_date is None:
                continue
            day = _day(r.complaint_date)
            if from_date <= day <= to_date:
                returns.append({"day": day, "return_number": r.return_number, "customer": r.customer_name, "invoice_number": r.invoice_number,
                                "wo_number": r.original_wo_number, "part_number": r.part_number, "qty": r.returned_qty or 0,
                                "value": r.total_return_value or 0.0, "reason": r.complaint_reason, "status": r.status,
                                "conversion_wo": r.conversion_wo_number})
        returns.sort(key=lambda r: r["day"], reverse=True)

        # ---- ready-for-dispatch queue: a snapshot of right now
        ready = [{"wo_number": q.wo_number, "customer": q.customer_name, "customer_po": q.customer_po, "part_number": q.part_number,
                  "customer_part_number": q.customer_part_number, "order_qty": q.order_qty, "ready": q.ready_for_dispatch_qty,
                  "shipped": q.already_dispatched_qty, "unit_price": q.unit_price, "value": round(q.ready_for_dispatch_qty * (q.unit_price or 0), 2)}
                 for q in DispatchService.get_dispatch_queue(db)]

        billed = round(sum(i["amount"] for i in invoices), 2)
        collected = round(sum(i["paid"] for i in invoices), 2)
        return {
            "from_date": from_date, "to_date": to_date,
            "totals": {"shipments": len(shipments), "pieces": sum(r["qty"] for r in shipments), "value": round(sum(r["value"] for r in shipments), 2),
                       "invoices": len(invoices), "billed": billed, "collected": collected, "outstanding": round(max(billed - collected, 0), 2),
                       "payments_received": round(sum(p["amount"] for p in payments), 2), "payments_count": len(payments),
                       "returns": len(returns), "returns_pieces": sum(r["qty"] for r in returns), "returns_value": round(sum(r["value"] for r in returns), 2),
                       "ready_orders": len(ready), "ready_pieces": sum(r["ready"] for r in ready), "ready_value": round(sum(r["value"] for r in ready), 2)},
            "daily": [daily[k] for k in sorted(daily)], "monthly": [monthly[k] for k in sorted(monthly)],
            "shipments": shipments, "invoices": invoices, "payments": payments, "returns": returns, "ready": ready,
        }
