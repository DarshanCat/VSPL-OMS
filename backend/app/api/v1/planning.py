from datetime import date
from typing import Dict

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_roles
from app.core.database import get_db
from app.core.gate_scope import deny_if_supervisor
from app.core.roles import PLANNING_ROLES
from app.models.audit import AuditLog
from app.models.planning import StageLeadTime
from app.models.user import User
from app.services import customer_schedule_service as customer_schedule
from app.services import plant_head_service as plant_head
from app.services.stage_plan_service import EDITABLE_STAGES, STAGE_LEAD_DAYS, load_lead_days

router = APIRouter(prefix="/api/v1/planning", tags=["planning"])


class LeadTimesUpdate(BaseModel):
    days: Dict[str, int] = Field(..., description="Stage -> standard calendar days, e.g. {'F1': 3}")


def _current(db: Session) -> dict:
    merged = load_lead_days(db)
    saved = {r.stage.upper() for r in db.query(StageLeadTime).all()}
    return {
        "stages": [
            {"stage": s, "days": merged[s], "default_days": STAGE_LEAD_DAYS.get(s), "customised": s in saved}
            for s in EDITABLE_STAGES
        ]
    }


@router.get("/lead-times")
def get_lead_times(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Standard days per stage used to auto-fill stage plan dates on release."""
    return _current(db)


@router.put("/lead-times")
def update_lead_times(
    payload: LeadTimesUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(*PLANNING_ROLES)),
):
    """PPC sets standard days per stage. Applies to WOs released/edited from now on;
    existing plan dates are not changed."""
    before = load_lead_days(db)
    changes = []
    for raw_stage, days in payload.days.items():
        stage = raw_stage.strip().upper()
        if stage not in EDITABLE_STAGES:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Unknown stage '{raw_stage}'.")
        if not 0 <= days <= 60:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"{stage}: days must be between 0 and 60.")
        if before.get(stage) == days:
            continue
        row = db.query(StageLeadTime).filter(StageLeadTime.stage == stage).first()
        if row is None:
            db.add(StageLeadTime(stage=stage, days=days, updated_by=user.id))
        else:
            row.days, row.updated_by = days, user.id
        changes.append(f"{stage}: {before.get(stage)} -> {days}")
    if changes:
        db.add(AuditLog(
            user_id=user.id, user_name=user.full_name, action="LEAD_TIMES_UPDATED",
            entity="StageLeadTime", entity_id="lead-times", new_value="; ".join(changes),
        ))
        db.commit()
    return _current(db)


# ------------------------------------------------------------------ customer production schedule
@router.get("/plant-head")
def plant_head_dashboard(setup: str = Query(None), customer: str = Query(None), q: str = Query(None),
                         date_from: date = Query(None), date_to: date = Query(None),
                         db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Plant Head follow-up: work orders by commitment date - what to do and dispatch this week and next week."""
    deny_if_supervisor(user)
    return plant_head.build(db, setup=setup, customer=customer, q=q, date_from=date_from, date_to=date_to)


@router.get("/customer-schedule/customers")
def customer_schedule_customers(include_closed: bool = False, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Customers that have Work Orders (for the picker), with how many."""
    deny_if_supervisor(user)
    return {"customers": customer_schedule.customers(db, include_closed)}


@router.get("/customer-schedule")
def customer_schedule_report(customer: str = Query(..., min_length=1), include_closed: bool = False,
                             part: str = Query(None), q: str = Query(None),
                             db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """One customer's OARs that already have a Work Order: part, commitment date and the planned / actual finish of every stage."""
    deny_if_supervisor(user)
    return customer_schedule.build(db, customer, include_closed, part=part, q=q)


@router.get("/customer-schedule/export.xlsx")
def customer_schedule_export(customer: str = Query(..., min_length=1), include_closed: bool = False,
                             part: str = Query(None), q: str = Query(None),
                             db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    deny_if_supervisor(user)
    content = customer_schedule.export(db, customer, include_closed, part=part, q=q)
    safe = "".join(ch if ch.isalnum() else "_" for ch in customer)[:40] or "customer"
    return Response(content=content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="schedule_{safe}.xlsx"'})
