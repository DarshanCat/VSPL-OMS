"""Part Tracker API (read-only). GET /api/v1/tracking/part?q=<internal part number>"""
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import require_roles
from app.core.database import get_db
from app.core.roles import (
    DISPATCH_EXECUTION_ROLES, MATERIAL_MOVEMENT_ROLES, PACKING_ROLES, PART_TRACKER_VIEW_ROLES, WO_EDIT_ROLES,
)
from app.models.user import User
from app.services.part_tracker_service import search_part

router = APIRouter(prefix="/api/v1/tracking", tags=["tracking"])


@router.get("/part")
def track_part(
    q: str = Query(..., min_length=1, max_length=100, description="Internal part number"),
    include_closed: bool = Query(False, description="Also list fully dispatched / closed work orders"),
    db: Session = Depends(get_db),
    user: User = Depends(require_roles(*PART_TRACKER_VIEW_ROLES)),
):
    """Every open, generated work order of the part, where the pieces are now, and the delivery commitment."""
    from app.api.v1.vendor import TRIP_SEND_ROLES
    result = search_part(db, q.strip(), include_closed=include_closed)
    # Which Act links the user may see (the target screens enforce their own roles on the backend too).
    result["permissions"] = {
        "move": user.has_any_role(*MATERIAL_MOVEMENT_ROLES),
        "vendor": user.has_any_role(*TRIP_SEND_ROLES),
        "packing": user.has_any_role(*PACKING_ROLES),
        "dispatch": user.has_any_role(*DISPATCH_EXECUTION_ROLES),
        "edit_wo": user.has_any_role(*WO_EDIT_ROLES),
    }
    return result
