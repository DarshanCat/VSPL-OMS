"""Super admin Data Editor API. Every route needs a super admin (ADMIN account flagged is_super_admin)."""
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import require_super_admin
from app.core.database import get_db
from app.models.user import User
from app.services import superadmin_edit_service as svc

router = APIRouter(prefix="/api/v1/superadmin", tags=["superadmin"])


class EditRequest(BaseModel):
    changes: Dict[str, Any] = Field(..., description="field -> new value")
    reason: str = Field(..., min_length=3, max_length=1000)
    expected_version: str = Field(..., description="version token returned when the record was opened")
    dry_run: bool = False


@router.get("/entities")
def entities(db: Session = Depends(get_db), _u: User = Depends(require_super_admin)):
    return svc.describe_entities(db)


@router.get("/history")
def history(entity: Optional[str] = None, record_id: Optional[str] = None, limit: int = Query(100, le=500),
            db: Session = Depends(get_db), _u: User = Depends(require_super_admin)):
    return svc.history(db, entity, record_id, limit)


@router.get("/search")
def search(q: str, db: Session = Depends(get_db), _u: User = Depends(require_super_admin)):
    """Search everything: the text is looked for in every editable table."""
    return svc.search_all(db, q)


@router.get("/{entity}/schema")
def schema(entity: str, _u: User = Depends(require_super_admin)):
    return svc.describe_entity(entity)


@router.get("/{entity}")
def list_rows(entity: str, q: Optional[str] = None, limit: int = Query(50, le=200), offset: int = 0,
              db: Session = Depends(get_db), _u: User = Depends(require_super_admin)):
    return svc.list_records(db, entity, q, limit, offset)


@router.get("/{entity}/{record_id}")
def get_row(entity: str, record_id: str, db: Session = Depends(get_db), _u: User = Depends(require_super_admin)):
    return svc.get_record(db, entity, record_id)


@router.patch("/{entity}/{record_id}")
def edit_row(entity: str, record_id: str, body: EditRequest, db: Session = Depends(get_db), user: User = Depends(require_super_admin)):
    return svc.apply_change(db, entity, record_id, body.changes, body.reason, body.expected_version, user, dry_run=body.dry_run)
