"""Setup F1 outcome (docs/setup-f1-outcome.md): for each setup, was every heat of every work order done at F1?

Done follows the F1 production entries of the heat. A heat that is not done once the setup day is over is
NOT_DONE: PPC writes why in a remarks box, and PPC + Sales receive a bell notification. Information only: nothing
on the shop floor reads these rows."""
from datetime import date, datetime
from typing import Dict, List, Optional
from zoneinfo import ZoneInfo

from fastapi import HTTPException, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.departments import normalize_stage
from app.models.audit import AuditLog
from app.models.production import ProductionUpdate
from app.models.setup_planning import PlanningSetup, SetupF1Outcome, WOHeat
from app.models.user import User, UserRole
from app.models.work_order import WORoute, WOStatus, WorkOrder
from app.services import inbox_service
from app.services.stage_plan_service import order_due_date

PPC_ROLES = (UserRole.PLANNER,)
NOTICE_ROLES = (UserRole.PLANNER, UserRole.SALES)
CLOSED = (WOStatus.CLOSED, WOStatus.DISPATCHED)


def _bad(detail, code: int = status.HTTP_400_BAD_REQUEST) -> HTTPException:
    return HTTPException(status_code=code, detail=detail)


def today() -> date:
    return datetime.now(ZoneInfo("Asia/Kolkata")).date()


def _key(heat: Optional[str]) -> str:
    return (heat or "").strip().upper()


def _f1_pieces_by_heat(db: Session, wo: WorkOrder, heats: List[str]) -> Dict[str, int]:
    """Pieces recorded at F1 (good + rejected) per heat. Entries without a heat count for the work order's only heat."""
    out = {_key(h): 0 for h in heats}
    rows = (db.query(ProductionUpdate.heat_number, func.coalesce(func.sum(ProductionUpdate.good_qty), 0),
                     func.coalesce(func.sum(ProductionUpdate.reject_qty), 0))
            .filter(ProductionUpdate.work_order_id == wo.id, func.upper(ProductionUpdate.stage) == "F1")
            .group_by(ProductionUpdate.heat_number).all())
    for heat, good, rej in rows:
        k = _key(heat)
        qty = int(good or 0) + int(rej or 0)
        if k in out:
            out[k] += qty
        elif not k and len(out) == 1:
            out[next(iter(out))] += qty
    return out


def _has_f1(db: Session, wo: WorkOrder) -> bool:
    return any(normalize_stage(s) == "F1" for (s,) in db.query(WORoute.stage).filter(WORoute.work_order_id == wo.id).all())


def _find_setup(db: Session, number: str, lock: bool = False) -> PlanningSetup:
    q = db.query(PlanningSetup).filter(PlanningSetup.setup_number == (number or "").strip())
    s = (q.with_for_update() if lock else q).first()
    if s is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Setup '{number}' not found.")
    return s


def _wo_text(wo: WorkOrder) -> Dict:
    o = wo.order
    due = order_due_date(o)
    return {"customer": o.customer.name if o and o.customer else None,
            "part": o.part.part_number if o and o.part else None,
            "oar": o.oar_number if o else None, "qty": wo.physical_wo_qty,
            "due": due.isoformat() if due else None}


def _notice(db: Session, kind: str, s: PlanningSetup, wo: WorkOrder, o: SetupF1Outcome, actor: Optional[User]) -> None:
    t = _wo_text(wo)
    where = f"Setup {s.setup_number}" + (f" ({s.setup_date:%d %b})" if s.setup_date else "")
    what = " · ".join(x for x in (t["customer"], t["part"], f"{t['qty']} pcs" if t["qty"] else None,
                                  f"due {t['due']}" if t["due"] else None) if x)
    if kind == "F1_NOT_DONE":
        title = f"{wo.wo_number} · heat {o.heat_number} not done at F1"
        body = f"{where}. {what}. Reason: {o.remarks}"
        roles, sev = NOTICE_ROLES, "warning"
    else:
        title = f"{wo.wo_number} · heat {o.heat_number} not done at F1: remark needed"
        body = f"{where}. {what}. Write why it was not done in the setup board."
        roles, sev = PPC_ROLES, "info"
    n = inbox_service.notify_roles(
        db, kind, title, body, roles, exclude_user_id=actor.id if actor else None, severity=sev,
        setup_number=s.setup_number, wo_number=wo.wo_number, heat_number=o.heat_number, outcome_id=o.id,
        link=f"/planning/setups/{s.setup_number}", created_by=actor.full_name if actor else "System")
    if n is not None and settings.F1_OUTCOME_EMAIL_ENABLED:
        _email(db, n, roles)


def _email(db: Session, n, roles) -> None:
    """Email copy of a notice. Off unless F1_OUTCOME_EMAIL_ENABLED; never lets a mail problem block the bell."""
    try:
        from app.services.notification_service import send_notice_email
        to = [u.email for u in inbox_service.users_with_roles(db, roles) if u.email]
        send_notice_email(n.title, f"{n.body}\n\nOpen OMS: /planning/setups/{n.setup_number}", to)
    except Exception:       # noqa: BLE001
        pass


def evaluate_setup(db: Session, s: PlanningSetup) -> List[SetupF1Outcome]:
    """Bring the outcome rows of a setup up to date (remarks are never touched). Does not commit."""
    day_over = bool(s.setup_date and today() > s.setup_date)
    wos = [w for w in db.query(WorkOrder).filter(WorkOrder.setup_id == s.id).order_by(WorkOrder.wo_number).all()
           if w.status not in CLOSED and w.current_stage != "Completed" and _has_f1(db, w)]
    out: List[SetupF1Outcome] = []
    now = datetime.utcnow()
    for wo in wos:
        heats = [h for (h,) in db.query(WOHeat.heat_number).filter(WOHeat.work_order_id == wo.id).order_by(WOHeat.heat_number).all()]
        if not heats:
            continue
        qty = _f1_pieces_by_heat(db, wo, heats)
        existing = {_key(r.heat_number): r for r in db.query(SetupF1Outcome).filter(
            SetupF1Outcome.setup_id == s.id, SetupF1Outcome.work_order_id == wo.id).all()}
        for h in heats:
            q = qty.get(_key(h), 0)
            new_status = "DONE" if q > 0 else ("NOT_DONE" if day_over else "PENDING")
            r = existing.get(_key(h))
            if r is None:
                r = SetupF1Outcome(setup_id=s.id, work_order_id=wo.id, heat_number=h, status="PENDING", f1_qty=0)
                db.add(r)
            prev = r.status
            r.status, r.f1_qty, r.evaluated_at = new_status, q, now
            db.flush()
            if new_status == "NOT_DONE" and prev != "NOT_DONE" and r.missing_notified_at is None:
                r.missing_notified_at = now
                _notice(db, "F1_NOT_DONE" if (r.remarks or "").strip() else "REMARK_MISSING", s, wo, r, None)
            out.append(r)
    return out


def board(db: Session, setup_number: str) -> Dict:
    s = _find_setup(db, setup_number)
    outcomes = evaluate_setup(db, s)
    db.commit()
    wos: Dict[str, Dict] = {}
    for r in outcomes:
        wo = db.query(WorkOrder).filter(WorkOrder.id == r.work_order_id).first()
        row = wos.setdefault(wo.wo_number, {"wo_number": wo.wo_number, **_wo_text(wo), "heats": []})
        row["heats"].append({"heat_number": r.heat_number, "status": r.status, "f1_qty": r.f1_qty, "remarks": r.remarks,
                             "remarks_by": r.remarks_by,
                             "remarks_at": r.remarks_at.isoformat() if r.remarks_at else None})
    rows = list(wos.values())
    heats = [h for w in rows for h in w["heats"]]
    return {
        "setup": {"setup_number": s.setup_number, "setup_date": s.setup_date.isoformat() if s.setup_date else None,
                  "status": s.status, "day_over": bool(s.setup_date and today() > s.setup_date)},
        "counts": {"done": sum(h["status"] == "DONE" for h in heats), "not_done": sum(h["status"] == "NOT_DONE" for h in heats),
                   "pending": sum(h["status"] == "PENDING" for h in heats),
                   "remark_missing": sum(h["status"] == "NOT_DONE" and not (h["remarks"] or "").strip() for h in heats)},
        "work_orders": rows,
    }


def save_remark(db: Session, setup_number: str, wo_number: str, heat_number: str, remarks: str, user: User) -> Dict:
    text = (remarks or "").strip()
    if len(text) < 3:
        raise _bad("Write why this heat was not done (at least a few words).")
    if len(text) > 2000:
        raise _bad("The remark is too long (2000 characters at most).")
    s = _find_setup(db, setup_number, lock=True)
    wo = db.query(WorkOrder).filter(WorkOrder.wo_number == (wo_number or "").strip()).first()
    if wo is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Work Order '{wo_number}' not found.")
    evaluate_setup(db, s)
    o = (db.query(SetupF1Outcome).filter(SetupF1Outcome.setup_id == s.id, SetupF1Outcome.work_order_id == wo.id,
                                         func.upper(SetupF1Outcome.heat_number) == _key(heat_number)).with_for_update().first())
    if o is None:
        raise _bad(f"Heat {heat_number} is not part of {wo.wo_number} in setup {s.setup_number}.", status.HTTP_404_NOT_FOUND)
    if o.status == "DONE":
        raise _bad(f"Heat {o.heat_number} of {wo.wo_number} is done at F1; there is nothing to explain.")
    changed = (o.remarks or "").strip() != text
    old = o.remarks
    o.remarks, o.remarks_by, o.remarks_at = text, user.full_name, datetime.utcnow()
    db.add(AuditLog(user_id=user.id, user_name=user.full_name, action="F1_OUTCOME_REMARK", entity="PlanningSetup",
                    entity_id=s.setup_number, old_value=old or None, new_value=text,
                    details=f"{wo.wo_number} heat {o.heat_number}: {o.status}"))
    db.flush()
    if changed and o.status == "NOT_DONE":
        o.missing_notified_at = o.missing_notified_at or datetime.utcnow()
        _notice(db, "F1_NOT_DONE", s, wo, o, user)
    db.commit()
    return {"ok": True, "status": o.status, "notified": bool(changed and o.status == "NOT_DONE")}


def run_all(db: Session) -> Dict:
    """For a scheduler: bring every open setup whose day has passed up to date (creates the reminders)."""
    n = 0
    for s in db.query(PlanningSetup).filter(PlanningSetup.status == "OPEN", PlanningSetup.setup_date.isnot(None)).all():
        evaluate_setup(db, s)
        n += 1
    db.commit()
    return {"setups_checked": n}
