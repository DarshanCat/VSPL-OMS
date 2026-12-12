"""Customer production schedule: for one customer, every OAR that already has a Work Order, with the part, the
promised (commitment) date and, stage by stage, when the work is planned to finish (P) and when it actually did (A).

Read-only. The dates are the ones planners already keep on each Work Order's route (wo_routes.planned_start /
planned_end, filled on release from the commitment date and edited by PPC or imported from a setup); the actual date
of a stage is the last time pieces were moved out of it, once the stage is complete. Planners change a planned date
with the existing PATCH /api/v1/work-orders/{wo}/stage-plan, so this report always shows the live plan.
"""
import io
from collections import defaultdict
from datetime import date
from typing import Dict, List, Optional

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlalchemy.orm import Session

from app.models.order import Order
from app.models.production_movement import ProductionMovement
from app.models.setup_planning import PlanningSetup
from app.models.work_order import WORoute, WorkOrder, WorkOrderOARAllocation, WOStatus
from app.services.stage_plan_service import order_due_date

CLOSED_STATUSES = (WOStatus.DISPATCHED, WOStatus.CLOSED)
DONE_STAGE = ("Completed", "Skip")


def _norm(stage: str) -> str:
    s = (stage or "").strip().upper()
    if s.endswith("(VENDOR)"):
        s = s[: -len("(VENDOR)")].strip()
    return "PACKING" if s in ("PACKING / BSR", "PACKING/BSR") else s


def _iso(d: Optional[date]) -> Optional[str]:
    return d.isoformat() if d else None


def _moved_date(m: ProductionMovement) -> Optional[date]:
    if m.movement_date:
        try:
            return date.fromisoformat(str(m.movement_date)[:10])
        except ValueError:
            pass
    return m.created_at.date() if m.created_at else None


def _customer_of(wo: WorkOrder) -> str:
    o = wo.order
    return (o.customer.name if o is not None and o.customer is not None else "") or ""


def _wos(db: Session, include_closed: bool) -> List[WorkOrder]:
    q = db.query(WorkOrder)
    if not include_closed:
        q = q.filter(~WorkOrder.status.in_(CLOSED_STATUSES))
    return q.all()


def customers(db: Session, include_closed: bool = False) -> List[Dict]:
    """Customers that have at least one Work Order, with how many."""
    count: Dict[str, int] = defaultdict(int)
    for wo in _wos(db, include_closed):
        name = _customer_of(wo)
        if name:
            count[name] += 1
    return [{"customer": c, "work_orders": n} for c, n in sorted(count.items(), key=lambda x: x[0].lower())]


def _matches(r: Dict, part: Optional[str], q: Optional[str]) -> bool:
    if part and (r["part_number"] or "").strip().lower() != part.strip().lower():
        return False
    if q:
        hay = " ".join([r["part_number"], r["description"], r["wo_number"], r["customer_po"] or "", " ".join(r["oar_numbers"])]).lower()
        return all(t in hay for t in q.lower().split())
    return True


def build_rows(db: Session, wos: List[WorkOrder], today: date) -> tuple:
    """The schedule row of every work order given (commitment date, stage plan with P / A dates, slip). Also used by the
    Plant Head dashboard. Returns (rows, stage_order)."""
    wo_ids = [w.id for w in wos]

    routes: Dict[str, List[WORoute]] = defaultdict(list)
    actual: Dict[tuple, date] = {}
    allocs: Dict[str, List[Order]] = defaultdict(list)
    setups: Dict[str, str] = {}
    if wo_ids:
        for r in db.query(WORoute).filter(WORoute.work_order_id.in_(wo_ids)).order_by(WORoute.sequence).all():
            routes[str(r.work_order_id)].append(r)
        for m in db.query(ProductionMovement).filter(ProductionMovement.work_order_id.in_(wo_ids)).all():
            d = _moved_date(m)
            key = (str(m.work_order_id), _norm(m.from_stage))
            if d and (key not in actual or d > actual[key]):
                actual[key] = d
        order_by_id = {str(o.id): o for o in db.query(Order).all()}
        for a in db.query(WorkOrderOARAllocation).filter(WorkOrderOARAllocation.work_order_id.in_(wo_ids)).all():
            o = order_by_id.get(str(a.order_id))
            if o is not None:
                allocs[str(a.work_order_id)].append(o)
        sids = {w.setup_id for w in wos if w.setup_id}
        if sids:
            setups = {str(s.id): s.setup_number for s in db.query(PlanningSetup).filter(PlanningSetup.id.in_(sids)).all()}

    rows: List[Dict] = []
    stage_order: List[str] = []
    for wo in wos:
        orders = allocs.get(str(wo.id)) or ([wo.order] if wo.order is not None else [])
        dues = [d for d in (order_due_date(o) for o in orders) if d]
        commit = min(dues) if dues else None
        stages: List[Dict] = []
        for r in routes.get(str(wo.id), []):
            key = _norm(r.stage)
            if key not in stage_order:
                stage_order.append(key)
            done = (r.stage_status or "") in DONE_STAGE
            act = actual.get((str(wo.id), key)) if done else None
            late_days = None
            if act and r.planned_end and act > r.planned_end:
                late_days = (act - r.planned_end).days
            elif not done and r.planned_end and r.planned_end < today:
                late_days = (today - r.planned_end).days
            stages.append({"stage": r.stage, "key": key, "sequence": r.sequence, "planned_start": _iso(r.planned_start),
                           "planned_end": _iso(r.planned_end), "actual_end": _iso(act), "done": done,
                           "status": r.stage_status, "late_days": late_days, "plan_source": r.plan_source})
        finish = next((s["planned_end"] for s in reversed(stages) if s["planned_end"]), None)
        fin_date = date.fromisoformat(finish) if finish else None
        slip = (fin_date - commit).days if (fin_date and commit) else None
        pt = wo.order.part if wo.order is not None else None
        rows.append({
            "wo_number": wo.wo_number, "customer": _customer_of(wo), "status": getattr(wo.status, "value", wo.status), "current_stage": wo.current_stage,
            "qty": wo.physical_wo_qty,
            "oar_numbers": [o.oar_number for o in orders if o.oar_number], "customer_po": next((o.customer_po for o in orders if o.customer_po), ""),
            "part_number": pt.part_number if pt else "", "description": (pt.description if pt else "") or "",
            "setup_number": setups.get(str(wo.setup_id)) if wo.setup_id else None,
            "commitment_date": _iso(commit), "completes_on": finish,
            "slip_days": slip,                                  # > 0: planned to finish after the promised date
            "on_time": None if slip is None else slip <= 0,
            "stages": stages,
        })
    return rows, stage_order


def build(db: Session, customer: str, include_closed: bool = False, today: Optional[date] = None,
          part: Optional[str] = None, q: Optional[str] = None) -> Dict:
    today = today or date.today()
    want = (customer or "").strip().lower()
    wos = [w for w in _wos(db, include_closed) if _customer_of(w).strip().lower() == want]
    rows, stage_order = build_rows(db, wos, today)
    # FIFO: the order to build in = earliest commitment first, latest last (no date at the very end).
    # The rank is given over all the customer's work orders, so it stays the same when a filter is on.
    rows.sort(key=lambda r: (r["commitment_date"] is None, r["commitment_date"] or "", r["wo_number"]))
    for i, r in enumerate(rows, 1):
        r["fifo"] = i
    parts = sorted({r["part_number"] for r in rows if r["part_number"]})          # every part of the customer, before filtering
    rows = [r for r in rows if _matches(r, part, q)]
    # columns follow the shop-floor flow, whatever order the work orders happened to list their stages in
    flow = ["F1", "F2", "F3", "SP", "FI", "PACKING", "BSR", "DISPATCH"]
    stage_order.sort(key=lambda k: (flow.index(k) if k in flow else len(flow), k))
    return {"customer": customer, "as_of": today.isoformat(), "stage_order": stage_order, "include_closed": include_closed, "parts": parts,
            "count": len(rows), "late_count": sum(1 for r in rows if r["on_time"] is False), "rows": rows}


def _dmy(iso: Optional[str]) -> str:
    return date.fromisoformat(iso).strftime("%d-%m") if iso else ""


def export(db: Session, customer: str, include_closed: bool = False, today: Optional[date] = None,
           part: Optional[str] = None, q: Optional[str] = None) -> bytes:
    """Excel in the layout customers send: one line per Work Order, P (planned) and A (actual) under each stage."""
    data = build(db, customer, include_closed, today, part, q)
    stages = data["stage_order"]
    wb = Workbook()
    ws = wb.active
    ws.title = "Schedule"
    navy, amber = "1F3864", "F4B183"
    ws.append([f"{customer} - production schedule", None])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append([f"As of {date.fromisoformat(data['as_of']).strftime('%d %b %Y')}  |  P = planned finish, A = actual finish"])
    head1 = ["FIFO #", "OAR", "Work order", "Customer PO", "Internal part no.", "Customer part / description", "Qty", "Setup"]
    head2 = [None] * len(head1)
    for s in stages:
        head1 += [s, None]
        head2 += ["P", "A"]
    head1 += ["Committed delivery date", "Planned to complete", "Status"]
    head2 += [None, None, None]
    ws.append([])
    ws.append(head1)
    ws.append(head2)
    hr = 4
    for c in range(1, len(head1) + 1):
        for r in (hr, hr + 1):
            cell = ws.cell(row=r, column=c)
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor=navy)
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    for i, _s in enumerate(stages):
        ws.merge_cells(start_row=hr, start_column=9 + i * 2, end_row=hr, end_column=10 + i * 2)
    late_fill = PatternFill("solid", fgColor="F8CBAD")
    ok_fill = PatternFill("solid", fgColor="C6E0B4")
    for r in data["rows"]:
        by = {s["key"]: s for s in r["stages"]}
        line = [r["fifo"], ", ".join(r["oar_numbers"]), r["wo_number"], r["customer_po"], r["part_number"], r["description"], r["qty"], r["setup_number"] or ""]
        for k in stages:
            s = by.get(k)
            line += [_dmy(s["planned_end"]) if s else "", _dmy(s["actual_end"]) if s else ""]
        status = "" if r["on_time"] is None else ("On time" if r["on_time"] else f"Late by {r['slip_days']} d")
        line += [r["commitment_date"] and date.fromisoformat(r["commitment_date"]).strftime("%d-%m-%Y") or "",
                 r["completes_on"] and date.fromisoformat(r["completes_on"]).strftime("%d-%m-%Y") or "", status]
        ws.append(line)
        row_no = ws.max_row
        for i, k in enumerate(stages):
            s = by.get(k)
            if s and s["late_days"]:
                ws.cell(row=row_no, column=9 + i * 2 + (1 if s["actual_end"] else 0)).fill = late_fill
            elif s and s["done"]:
                ws.cell(row=row_no, column=10 + i * 2).fill = ok_fill
        if r["on_time"] is not None:
            ws.cell(row=row_no, column=len(line)).fill = ok_fill if r["on_time"] else late_fill
    widths = [8, 16, 12, 18, 18, 28, 7, 14] + [7, 7] * len(stages) + [16, 16, 14]
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = ws.cell(row=hr + 2, column=9)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
