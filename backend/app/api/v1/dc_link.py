"""DC Software <-> OMS vendor dispatch sync: the SCM screen's API and the calls DC Software makes into OMS.

Contract: dc-oms-integration-contract.md. Everything answers 503 until DC_INTEGRATION_ENABLED is on.
"""
from datetime import date
from typing import List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import require_roles
from app.core.config import settings
from app.core.database import get_db
from app.models.user import User
from app.services.dc_link_service import DcLinkService
from app.services.vendor_trip_service import SCM_ROLES
from app.api.v1.vendor import TRIP_SEND_ROLES

# --------------------------------------------------------------------------- SCM: plan and follow dispatches
router = APIRouter(prefix="/api/v1/vendor/intents", tags=["dc-link"])


class PlanDispatchRequest(BaseModel):
    """Production Entry, At Vendor: the pieces and the receive gate. Vendor and process come from DC Software."""
    wo_number: str = Field(..., min_length=1, max_length=100)
    stage: str = Field(..., min_length=1, max_length=50)
    qty: int = Field(..., gt=0, le=1_000_000)
    vendor_name: Optional[str] = Field(None, max_length=200)
    process_name: Optional[str] = Field(None, max_length=200)
    target_return_stage: Optional[str] = Field(None, max_length=50)
    source_state: Optional[str] = Field(None, max_length=20)
    remarks: Optional[str] = Field(None, max_length=1000)
    expected_return_date: Optional[date] = None


class CancelPlanRequest(BaseModel):
    reason: str = Field(..., min_length=3, max_length=500)


@router.get("/config")
def link_config(user: User = Depends(require_roles(*SCM_ROLES))):
    return {"enabled": DcLinkService.enabled(), "dc_configured": DcLinkService.outbound_configured(),
            "inbound_configured": bool((settings.DC_INBOUND_TOKEN or "").strip())}


@router.get("")
def list_intents(status_filter: Optional[str] = Query("OPEN", alias="status"), limit: int = Query(200, ge=1, le=500),
                 db: Session = Depends(get_db), user: User = Depends(require_roles(*SCM_ROLES))):
    DcLinkService.require_enabled()
    return DcLinkService.list(db, status_filter, limit)


@router.post("")
def plan_dispatch(payload: PlanDispatchRequest, db: Session = Depends(get_db), user: User = Depends(require_roles(*TRIP_SEND_ROLES))):
    i = DcLinkService.plan(db, payload.wo_number, payload.stage, payload.qty, payload.target_return_stage, payload.source_state,
                           user=user, vendor_name=payload.vendor_name, process_name=payload.process_name, remarks=payload.remarks,
                           expected_return_date=payload.expected_return_date)
    return DcLinkService.to_dict(db, i)


@router.post("/{intent_id}/resend")
def resend_to_dc(intent_id: str, db: Session = Depends(get_db), user: User = Depends(require_roles(*SCM_ROLES))):
    return DcLinkService.to_dict(db, DcLinkService.resend(db, intent_id))


@router.post("/retry")
def retry_outbound(db: Session = Depends(get_db), user: User = Depends(require_roles(*SCM_ROLES))):
    """Send any message DC Software has not taken yet (MRB result, SCM approval)."""
    DcLinkService.require_enabled()
    return {"sent": DcLinkService.retry_outbound(db)}


class CloseShortRequest(BaseModel):
    reason: str = Field(..., min_length=3, max_length=500)


@router.post("/{intent_id}/close-short")
def close_short(intent_id: str, payload: CloseShortRequest, db: Session = Depends(get_db), user: User = Depends(require_roles(*SCM_ROLES))):
    """SCM closes pieces that never came back as scrap, so the trip can finish."""
    return DcLinkService.to_dict(db, DcLinkService.close_short(db, intent_id, payload.reason, user))


@router.post("/{intent_id}/approve")
def approve_return(intent_id: str, db: Session = Depends(get_db), user: User = Depends(require_roles(*SCM_ROLES))):
    """SCM approves the work returned from the vendor, after MRB. DC Software then moves on."""
    return DcLinkService.to_dict(db, DcLinkService.approve(db, intent_id, user))


@router.post("/{intent_id}/cancel")
def cancel_plan(intent_id: str, payload: CancelPlanRequest, db: Session = Depends(get_db), user: User = Depends(require_roles(*SCM_ROLES))):
    return DcLinkService.to_dict(db, DcLinkService.cancel(db, intent_id, payload.reason, user))


@router.post("/{intent_id}/cancel-with-dc")
def cancel_trip_with_dc(intent_id: str, payload: CancelPlanRequest, db: Session = Depends(get_db), user: User = Depends(require_roles(*SCM_ROLES))):
    """SCM/Admin cancels a trip whose DC exists (nothing received yet). DC Software deletes the DC; the pieces return to their gate."""
    i, _ = DcLinkService.cancel_with_dc(db, intent_id, payload.reason, user)
    return DcLinkService.to_dict(db, i)


# --------------------------------------------------------------------------- DC Software -> OMS
def require_dc_token(x_dc_token: Optional[str] = Header(None)) -> None:
    """Shared-secret header, checked in constant time. 503 while the link is off or has no token."""
    if not settings.DC_INTEGRATION_ENABLED or not (settings.DC_INBOUND_TOKEN or "").strip():
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "The DC Software link is not enabled.")
    if not DcLinkService.token_ok(x_dc_token):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid DC integration token.")


inbound = APIRouter(prefix="/api/v1/integrations/dc", tags=["dc-link-inbound"], dependencies=[Depends(require_dc_token)])


class _Event(BaseModel):
    event_id: str = Field(..., min_length=1, max_length=100)
    intent_id: str = Field(..., min_length=1, max_length=64)


class FulfilledEvent(_Event):
    dc_number: str = Field(..., min_length=1, max_length=100)
    dc_id: Optional[str] = Field(None, max_length=100)
    created_at: Optional[str] = None
    vendor_name: Optional[str] = Field(None, max_length=200)      # chosen by Stores in the DC
    process_name: Optional[str] = Field(None, max_length=200)
    dc_date: Optional[str] = Field(None, max_length=40)


class DispatchedEvent(_Event):
    dc_number: str = Field(..., min_length=1, max_length=100)
    dc_id: Optional[str] = Field(None, max_length=100)
    dispatched_qty: int = Field(..., gt=0, le=1_000_000)
    vendor_name: Optional[str] = Field(None, max_length=200)
    vehicle_number: Optional[str] = Field(None, max_length=100)
    dispatched_at: Optional[str] = None


class SecurityReturnEvent(_Event):
    returned_qty: Optional[int] = Field(None, ge=0)
    returned_at: Optional[str] = None


class ReturnedEvent(_Event):
    good_qty: int = Field(0, ge=0, le=1_000_000)
    rejected_qty: int = Field(0, ge=0, le=1_000_000)
    scrap_qty: int = Field(0, ge=0, le=1_000_000)
    received_at: Optional[str] = None
    inward_dc_number: Optional[str] = Field(None, max_length=100)


@inbound.post("/wo-intent-fulfilled")
def wo_intent_fulfilled(p: FulfilledEvent, db: Session = Depends(get_db)):
    return DcLinkService.on_dc_created(db, p.event_id, p.intent_id, p.dc_number, p.dc_id, p.vendor_name, p.process_name, p.dc_date)


@inbound.post("/vendor-trips")
def open_vendor_trip(p: DispatchedEvent, db: Session = Depends(get_db)):
    return DcLinkService.on_dispatched(db, p.event_id, p.intent_id, p.dc_number, p.dispatched_qty, p.vendor_name,
                                       p.vehicle_number, p.dispatched_at)


@inbound.post("/vendor-trips/{dc_number}/security-return")
def security_return(dc_number: str, p: SecurityReturnEvent, db: Session = Depends(get_db)):
    return DcLinkService.on_security_return(db, p.event_id, p.intent_id, dc_number, p.returned_qty, p.returned_at)


@inbound.post("/vendor-trips/{dc_number}/returns")
def record_return(dc_number: str, p: ReturnedEvent, db: Session = Depends(get_db)):
    return DcLinkService.on_returned(db, p.event_id, p.intent_id, dc_number, p.good_qty, p.rejected_qty, p.scrap_qty,
                                     p.received_at, p.inward_dc_number)
