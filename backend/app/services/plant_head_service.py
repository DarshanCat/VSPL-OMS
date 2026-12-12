"""Plant Head weekly dashboard: for work orders in setups, what has to be done and dispatched this week and next week,
following the commitment (promised delivery) date. Read-only; it reads the same live plan as the Customer Schedule
(commitment date from the OARs, planned finish of every stage from the work order's route).

A work order is listed in a week when
  - its commitment date falls in that week  -> it has to be DISPATCHED that week, or
  - a stage it has not finished yet is planned to finish that week -> that stage has to be DONE that week.
Work orders whose commitment date is before this week (and that are not dispatched) are OVERDUE.
Weeks run Monday to Sunday.
"""
from collections import defaultdict
from datetime import date, timedelta
from typing import Dict, List, Optional

from sqlalchemy.orm import Session

from app.models.work_order import WorkOrder
from app.services import customer_schedule_service as cs

PACK_STAGES = ("PACKING", "BSR", "DISPATCH")
FLOW = ["F1", "F2", "F3", "SP", "FI", "PACKING", "BSR", "DISPATCH"]


def week_bounds(today: date) -> Dict[str, date]:
    start = today - timedelta(days=today.weekday())
    return {"this_start": start, "this_end": start + timedelta(days=6),
            "next_start": start + timedelta(days=7), "next_end": start + timedelta(days=13)}


def _d(iso: Optional[str]) -> Optional[date]:
    return date.fromisoformat(iso) if iso else None


def _in(d: Optional[date], a: date, b: date) -> bool:
    return d is not None and a <= d <= b


def build(db: Session, today: Optional[date] = None, setup: Optional[str] = None, customer: Optional[str] = None,
          q: Optional[str] = None, include_no_setup: bool = True,
          date_from: Optional[date] = None, date_to: Optional[date] = None) -> Dict:
    today = today or date.today()
    w = week_bounds(today)
    wos: List[WorkOrder] = [x for x in db.query(WorkOrder).all() if x.status not in cs.CLOSED_STATUSES]
    rows, _order = cs.build_rows(db, wos, today)

    setups = sorted({r["setup_number"] for r in rows if r["setup_number"]})
    customers = sorted({r["customer"] for r in rows if r["customer"]}, key=str.lower)

    out: List[Dict] = []
    for r in rows:
        if not include_no_setup and not r["setup_number"]:
            continue
        if setup and (r["setup_number"] or "") != setup:
            continue
        if customer and r["customer"].strip().lower() != customer.strip().lower():
            continue
        if q:
            hay = " ".join([r["wo_number"], r["customer"], r["part_number"], r["description"], r["setup_number"] or "",
                            " ".join(r["oar_numbers"]), r["customer_po"] or ""]).lower()
            if not all(t in hay for t in q.lower().split()):
                continue
        commit = _d(r["commitment_date"])
        if (date_from or date_to) and (commit is None or (date_from and commit < date_from) or (date_to and commit > date_to)):
            continue                                       # date filter: commitment date between the two dates (inclusive)
        todo_now = [s for s in r["stages"] if not s["done"] and s["planned_end"]]
        this_wk = [s for s in todo_now if _in(_d(s["planned_end"]), w["this_start"], w["this_end"])]
        next_wk = [s for s in todo_now if _in(_d(s["planned_end"]), w["next_start"], w["next_end"])]
        behind = [s for s in todo_now if _d(s["planned_end"]) < w["this_start"]]       # planned earlier, still not done
        nxt = next((s for s in sorted(r["stages"], key=lambda s: s["sequence"]) if not s["done"]), None)
        if commit is None:
            due = "NO_DATE"
        elif commit < w["this_start"]:
            due = "OVERDUE"
        elif commit <= w["this_end"]:
            due = "THIS_WEEK"
        elif commit <= w["next_end"]:
            due = "NEXT_WEEK"
        else:
            due = "LATER"
        out.append({
            "wo_number": r["wo_number"], "customer": r["customer"], "setup_number": r["setup_number"], "part_number": r["part_number"],
            "description": r["description"], "qty": r["qty"], "oar_numbers": r["oar_numbers"], "customer_po": r["customer_po"],
            "current_stage": r["current_stage"], "status": r["status"], "commitment_date": r["commitment_date"], "completes_on": r["completes_on"],
            "slip_days": r["slip_days"], "on_time": r["on_time"], "fifo": None,
            "due": due,                                            # where the commitment date falls
            "dispatch_this_week": due == "THIS_WEEK", "dispatch_next_week": due == "NEXT_WEEK",
            "at_packing": (r["current_stage"] or "").strip().upper() in PACK_STAGES,
            "next_stage": nxt["stage"] if nxt else None, "next_stage_due": nxt["planned_end"] if nxt else None,
            "todo_this_week": [{"stage": s["stage"], "planned_end": s["planned_end"], "late_days": s["late_days"]} for s in this_wk],
            "todo_next_week": [{"stage": s["stage"], "planned_end": s["planned_end"]} for s in next_wk],
            "behind_stages": [{"stage": s["stage"], "planned_end": s["planned_end"], "late_days": s["late_days"]} for s in behind],
        })
    # FIFO over everything shown: earliest commitment first, no date last
    out.sort(key=lambda x: (x["commitment_date"] is None, x["commitment_date"] or "", x["wo_number"]))
    for i, x in enumerate(out, 1):
        x["fifo"] = i

    def tot(items):
        return {"wos": len(items), "pcs": sum(i["qty"] or 0 for i in items)}

    stage_this: Dict[str, Dict] = defaultdict(lambda: {"wos": 0, "pcs": 0})
    stage_next: Dict[str, Dict] = defaultdict(lambda: {"wos": 0, "pcs": 0})
    for x in out:
        for s in x["todo_this_week"]:
            stage_this[s["stage"]]["wos"] += 1
            stage_this[s["stage"]]["pcs"] += x["qty"] or 0
        for s in x["todo_next_week"]:
            stage_next[s["stage"]]["wos"] += 1
            stage_next[s["stage"]]["pcs"] += x["qty"] or 0

    def ordered(m):
        keys = sorted(m, key=lambda k: (FLOW.index(cs._norm(k)) if cs._norm(k) in FLOW else len(FLOW), k))
        return [{"stage": k, **m[k]} for k in keys]

    return {
        "as_of": today.isoformat(),
        "weeks": {k: v.isoformat() for k, v in w.items()},
        "setups": setups, "customers": customers,
        "kpis": {
            "overdue": tot([x for x in out if x["due"] == "OVERDUE"]),
            "dispatch_this_week": tot([x for x in out if x["due"] == "THIS_WEEK"]),
            "dispatch_next_week": tot([x for x in out if x["due"] == "NEXT_WEEK"]),
            "later": tot([x for x in out if x["due"] == "LATER"]),
            "no_date": tot([x for x in out if x["due"] == "NO_DATE"]),
            "ready_to_dispatch": tot([x for x in out if x["at_packing"]]),
            "total": tot(out),
        },
        "stages_this_week": ordered(stage_this), "stages_next_week": ordered(stage_next),
        "rows": out,
    }
