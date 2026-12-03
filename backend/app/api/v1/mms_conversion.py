"""Conversion Material (OPERATIONS & PLANNING): bought-in blocks / profiles in MMS stock, counted in pieces.
The Planner reserves pieces of a GRN lot for a work order (the OAR comes from the work order); Stores issues them in MMS."""
from typing import List, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import require_roles
from app.core.database import get_db
from app.models.user import User, UserRole
from app.services.mms_conversion_service import MmsConversionService

router = APIRouter(prefix="/api/v1/conversion-material", tags=["conversion-material"])

ROLES = (UserRole.ADMIN, UserRole.CEO, UserRole.PLANNER)


class ReserveLine(BaseModel):
    oms_part_number: str = Field(..., min_length=1, max_length=100)
    lot_entry_id: int
    pieces: int = Field(..., gt=0)


class ReserveRequest(BaseModel):
    wo_number: str = Field(..., min_length=1)
    lines: List[ReserveLine] = Field(..., min_length=1)


class CancelRequest(BaseModel):
    reason: str = Field(..., min_length=3, max_length=500)


@router.get("/stock")
def stock(db: Session = Depends(get_db), user: User = Depends(require_roles(*ROLES))):
    """Pieces available per item and GRN lot, as published by MMS (after other reservations)."""
    data = MmsConversionService.stock()
    data["enabled"] = True
    return data


@router.get("/work-order/{wo_number}")
def work_order(wo_number: str, db: Session = Depends(get_db), user: User = Depends(require_roles(*ROLES))):
    """The work order the Planner picked, with the OAR that will be sent to MMS."""
    return MmsConversionService.lookup_work_order(db, wo_number)


@router.get("/reservations")
def reservations(wo_number: Optional[str] = Query(None), res_status: Optional[str] = Query(None, alias="status", pattern="^(RESERVED|ISSUED|CANCELLED)$"),
                 db: Session = Depends(get_db), user: User = Depends(require_roles(*ROLES))):
    return {"enabled": MmsConversionService.enabled(), "items": MmsConversionService.list_reservations(db, wo_number, res_status)}


@router.post("/reservations")
def reserve(payload: ReserveRequest, db: Session = Depends(get_db), user: User = Depends(require_roles(*ROLES))):
    return {"items": MmsConversionService.reserve(db, user, payload.wo_number, [l.model_dump() for l in payload.lines])}


@router.post("/reservations/{reservation_id}/cancel")
def cancel(reservation_id: str, payload: CancelRequest, db: Session = Depends(get_db), user: User = Depends(require_roles(*ROLES))):
    import uuid
    return MmsConversionService.cancel(db, uuid.UUID(reservation_id), payload.reason)


@router.post("/sync")
def sync(db: Session = Depends(get_db), user: User = Depends(require_roles(*ROLES))):
    """Pull the status of open reservations from MMS (Stores may have issued them)."""
    return {"changed": MmsConversionService.sync(db), "enabled": MmsConversionService.enabled()}
