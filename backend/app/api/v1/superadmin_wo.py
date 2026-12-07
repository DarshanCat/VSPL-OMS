"""Super admin Work Order control API (quantity, move forward / backward)."""
from typing import Dict, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import require_super_admin
from app.core.database import get_db
from app.models.user import User
from app.services import superadmin_wo_service as svc

router = APIRouter(prefix="/api/v1/superadmin-wo", tags=["superadmin"])


class WoAction(BaseModel):
    action: str = Field(..., description="set_quantity | place")
    new_qty: Optional[int] = None
    target: Optional[str] = Field(None, description="a stage of the route, or BSR_READY")
    reason: str = Field(..., min_length=3, max_length=1000)
    expected_version: str
    dry_run: bool = False
    allocations: Optional[Dict[str, int]] = Field(None, description="merged work orders: order id -> quantity")
    force_payments: bool = False


@router.get("/{wo_number}")
def get_state(wo_number: str, db: Session = Depends(get_db), _u: User = Depends(require_super_admin)):
    return svc.state(db, wo_number)


@router.post("/{wo_number}")
def apply_action(wo_number: str, body: WoAction, db: Session = Depends(get_db), user: User = Depends(require_super_admin)):
    return svc.apply(db, wo_number, body.action, body.reason, body.expected_version, user,
                     new_qty=body.new_qty, target=body.target, dry_run=body.dry_run,
                     allocations=body.allocations, force_payments=body.force_payments)
