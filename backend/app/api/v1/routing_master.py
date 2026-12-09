"""Routing Master API (information only). Read: ROUTING_MASTER_VIEW_ROLES. Load / change: ROUTING_MASTER_EDIT_ROLES."""
from typing import Optional

from fastapi import APIRouter, Depends, File, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import require_roles
from app.core.database import get_db
from app.core.roles import ROUTING_MASTER_EDIT_ROLES, ROUTING_MASTER_VIEW_ROLES
from app.models.user import User
from app.services import routing_master_service as svc

router = APIRouter(prefix="/api/v1/routing-master", tags=["routing-master"])
_view = require_roles(*ROUTING_MASTER_VIEW_ROLES)
_edit = require_roles(*ROUTING_MASTER_EDIT_ROLES)


class MapPart(BaseModel):
    family_code: str = Field(..., min_length=1, max_length=20)


@router.get("/summary")
def summary(db: Session = Depends(get_db), _u: User = Depends(_view)):
    return svc.summary(db)


@router.get("/gates")
def gates(db: Session = Depends(get_db), _u: User = Depends(_view)):
    return svc.list_gates(db)


@router.get("/stages")
def stages(q: Optional[str] = None, gate: Optional[str] = None, db: Session = Depends(get_db), _u: User = Depends(_view)):
    return svc.list_stages(db, q, gate)


@router.get("/families")
def families(db: Session = Depends(get_db), _u: User = Depends(_view)):
    return svc.list_families(db)


@router.get("/families/{family_code}")
def family(family_code: str, db: Session = Depends(get_db), _u: User = Depends(_view)):
    return svc.get_family(db, family_code)


@router.get("/parts")
def parts(q: Optional[str] = None, mapping_status: Optional[str] = None, family_code: Optional[str] = None, how: Optional[str] = None,
          limit: int = Query(50, le=200), offset: int = 0, db: Session = Depends(get_db), _u: User = Depends(_view)):
    return svc.list_parts(db, q, mapping_status, family_code, limit, offset, how)


@router.get("/part-route")
def part_route(part: str, db: Session = Depends(get_db), _u: User = Depends(_view)):
    """Family, gate path and stages for an OMS part number (Internal ID) or a full VSPL part code."""
    return svc.part_route(db, part)


@router.patch("/parts/{part_code}")
def map_part(part_code: str, body: MapPart, db: Session = Depends(get_db), user: User = Depends(_edit)):
    return svc.map_part(db, part_code, body.family_code.strip(), user)


class AutoMap(BaseModel):
    levels: list[str] = Field(default_factory=lambda: ["High", "Medium", "Low"])


class BulkMap(BaseModel):
    family_code: str = Field(..., min_length=1, max_length=20)
    q: Optional[str] = None
    mapping_status: Optional[str] = None
    expected_count: int = Field(..., ge=1)


@router.post("/auto-map")
def auto_map(body: AutoMap, db: Session = Depends(get_db), user: User = Depends(_edit)):
    """Map the workbook's own High / Medium suggestions to their families (Low only if asked)."""
    return svc.run_auto_map(db, body.levels, user)


@router.get("/parts/open-count")
def open_count(q: Optional[str] = None, mapping_status: Optional[str] = None, db: Session = Depends(get_db), _u: User = Depends(_view)):
    return {"count": svc.open_parts_count(db, q, mapping_status)}


@router.post("/parts/bulk-map")
def bulk_map(body: BulkMap, db: Session = Depends(get_db), user: User = Depends(_edit)):
    return svc.bulk_map(db, body.family_code.strip(), body.q, body.mapping_status, body.expected_count, user)


@router.get("/exceptions")
def exceptions(type: Optional[str] = None, db: Session = Depends(get_db), _u: User = Depends(_view)):
    return svc.list_exceptions(db, type)


@router.get("/imports")
def imports(db: Session = Depends(get_db), _u: User = Depends(_view)):
    return svc.list_imports(db)


@router.post("/imports")
async def upload(file: UploadFile = File(...), db: Session = Depends(get_db), user: User = Depends(_edit)):
    """Check a workbook. Nothing in the Routing Master changes until the import is applied."""
    return svc.check_upload(db, await file.read(), file.filename or "routing_master.xlsx", user)


@router.get("/imports/{import_id}")
def get_import(import_id: str, db: Session = Depends(get_db), _u: User = Depends(_view)):
    return svc.import_to_dict(svc.get_import(db, import_id))


@router.post("/imports/{import_id}/apply")
def apply(import_id: str, db: Session = Depends(get_db), user: User = Depends(_edit)):
    return svc.apply_import(db, import_id, user)


@router.delete("/imports/{import_id}")
def discard(import_id: str, db: Session = Depends(get_db), user: User = Depends(_edit)):
    return svc.discard_import(db, import_id, user)


@router.post("/imports/{import_id}/undo")
def undo(import_id: str, db: Session = Depends(get_db), user: User = Depends(_edit)):
    return svc.undo_import(db, import_id, user)
