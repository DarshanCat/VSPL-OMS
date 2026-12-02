"""OMS -> MMS rejected-material notices: see what was queued or sent, and resend. Answers 503 until MMS_INTEGRATION_ENABLED."""
import uuid
from datetime import datetime
from decimal import Decimal
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import require_roles
from app.core.config import settings
from app.core.database import get_db
from app.core.mms_service_auth import require_mms_service
from app.models.mms_notice import MmsRejectionNotice
from app.models.user import User, UserRole
from app.services.mms_link_service import MmsLinkService

router = APIRouter(prefix="/api/v1/mms-link", tags=["mms-link"])


def _require_enabled():
    if not MmsLinkService.enabled():
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="The MMS link is switched off.")


def _row(n: MmsRejectionNotice) -> dict:
    return {"id": str(n.id), "mrb_id": str(n.mrb_id), "mrb_number": n.mrb_number, "pieces": n.pieces, "status": n.status,
            "attempts": n.attempts, "last_error": n.last_error,
            "created_at": n.created_at.isoformat() if n.created_at else None,
            "sent_at": n.sent_at.isoformat() if n.sent_at else None}


@router.get("/notices")
def list_notices(db: Session = Depends(get_db), user: User = Depends(require_roles(UserRole.ADMIN, UserRole.QUALITY, UserRole.PLANNER))) -> List[dict]:
    _require_enabled()
    return [_row(n) for n in db.query(MmsRejectionNotice).order_by(MmsRejectionNotice.created_at.desc()).limit(200).all()]


@router.post("/notices/retry")
def retry(db: Session = Depends(get_db), user: User = Depends(require_roles(UserRole.ADMIN, UserRole.QUALITY, UserRole.PLANNER))) -> dict:
    _require_enabled()
    return {"sent": MmsLinkService.retry_pending(db)}


# --------------------------------------------------------------------------- MMS -> OMS (rejection GRN status)
inbound = APIRouter(prefix="/api/v1/integrations/mms", tags=["mms-link-inbound"])


class RejectionGrnEvent(BaseModel):
    mrb_id: uuid.UUID
    mrb_number: Optional[str] = Field(None, max_length=50)
    grn_number: str = Field(..., min_length=1, max_length=50)
    pieces_notified: Optional[int] = Field(None, ge=0)          # informational; OMS compares with its own record
    pieces_received: int = Field(..., gt=0, le=1_000_000)
    # A plain number on purpose: OMS's global validation-error handler cannot serialize a Decimal limit. Converted to an exact
    # 4-decimal value below.
    weight_kg: float = Field(..., gt=0, le=10_000_000)
    remarks: Optional[str] = Field(None, max_length=1000)
    created_by: Optional[str] = Field(None, max_length=100)
    created_at: Optional[datetime] = None


@inbound.post("/rejection-grn", status_code=status.HTTP_201_CREATED)
def receive_rejection_grn(body: RejectionGrnEvent, response: Response, db: Session = Depends(get_db), _caller: str = Depends(require_mms_service)):
    """MMS tells OMS the GRN of a rejected lot is done. 201 stored, 200 already stored (safe to resend), 404 unknown lot,
    409 the lot already has a different GRN, 422 invalid numbers."""
    row, created = MmsLinkService.receive_grn(db, body.mrb_id, body.grn_number.strip(), body.pieces_received, Decimal(str(body.weight_kg)).quantize(Decimal("0.0001")),
                                              (body.remarks or "").strip() or None, body.created_by, body.created_at)
    if not created:
        response.status_code = status.HTTP_200_OK
    return {"mrb_id": str(row.mrb_id), "grn_number": row.grn_number, "stored": created}
