"""Rejection Stock (OPERATIONS & PLANNING): the lots the MRB rejected, reported to MMS, and whether Stores has booked the GRN.
Read-only in OMS: the GRN is created in MMS and arrives through /api/v1/integrations/mms/rejection-grn."""
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import require_roles
from app.core.database import get_db
from app.models.user import User, UserRole
from app.services.mms_link_service import MmsLinkService
from app.services.rejection_decision_service import LotDecisionRequest, RejectionDecisionService

router = APIRouter(prefix="/api/v1/rejection-stock", tags=["rejection-stock"])

VIEW_ROLES = (UserRole.ADMIN, UserRole.CEO, UserRole.PLANNER)   # the same people who see the menu item
DECIDE_ROLES = (UserRole.ADMIN, UserRole.CEO, UserRole.PLANNER)  # who decides conversion or melting for a lot


@router.get("")
def list_rejection_stock(
    grn_status: Optional[str] = Query(None, alias="status", pattern="^(AWAITING_GRN|GRN_DONE)$"),
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(*VIEW_ROLES)),
):
    """Summary counts plus one row per rejected lot. `enabled` is false while the MMS link is switched off."""
    data = MmsLinkService.rejection_stock(db, grn_status)
    data["enabled"] = MmsLinkService.enabled()
    data["can_decide"] = user.has_any_role(*DECIDE_ROLES)
    return data


@router.get("/{mrb_id}/options")
def lot_options(mrb_id: str, db: Session = Depends(get_db), user: User = Depends(require_roles(*DECIDE_ROLES))):
    """What the Planner needs to decide a lot: counted pieces and weight, the source part, the approved destination parts (Conversion
    Part Mapping) and the Rejection Tracking record the pieces come from."""
    return RejectionDecisionService.options(db, mrb_id)


@router.post("/{mrb_id}/decision")
def decide_lot(mrb_id: str, payload: LotDecisionRequest, db: Session = Depends(get_db), user: User = Depends(require_roles(*DECIDE_ROLES))):
    """The Planner decides CONVERSION or MELTING for a lot whose rejection GRN is booked. One decision per lot, never changed."""
    d = RejectionDecisionService.decide(db, mrb_id, payload, user)
    return {"mrb_id": str(d.mrb_id), "decision": d.decision, "pieces": d.pieces, "conversion_wo_number": d.conversion_wo_number,
            "destination_part_number": d.destination_part_number, "note": d.tracking_note, "sent_to_mms": d.mms_status == "SENT"}


@router.post("/resend")
def resend_decisions(db: Session = Depends(get_db), user: User = Depends(require_roles(*DECIDE_ROLES))):
    """Send every decision MMS has not taken yet."""
    return {"sent": RejectionDecisionService.send_pending(db), "enabled": MmsLinkService.enabled()}
