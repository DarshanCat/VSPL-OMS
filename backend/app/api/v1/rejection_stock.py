"""Rejection Stock (OPERATIONS & PLANNING): the lots the MRB rejected, reported to MMS, and whether Stores has booked the GRN.
Read-only in OMS: the GRN is created in MMS and arrives through /api/v1/integrations/mms/rejection-grn."""
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import require_roles
from app.core.database import get_db
from app.models.user import User, UserRole
from app.services.mms_link_service import MmsLinkService

router = APIRouter(prefix="/api/v1/rejection-stock", tags=["rejection-stock"])

VIEW_ROLES = (UserRole.ADMIN, UserRole.CEO, UserRole.PLANNER)   # the same people who see the menu item


@router.get("")
def list_rejection_stock(
    grn_status: Optional[str] = Query(None, alias="status", pattern="^(AWAITING_GRN|GRN_DONE)$"),
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(*VIEW_ROLES)),
):
    """Summary counts plus one row per rejected lot. `enabled` is false while the MMS link is switched off."""
    data = MmsLinkService.rejection_stock(db, grn_status)
    data["enabled"] = MmsLinkService.enabled()
    return data
