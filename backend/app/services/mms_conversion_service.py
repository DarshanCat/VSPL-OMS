"""Conversion material (bought-in blocks and profiles counted in pieces) from MMS stock.

The Planner sees the pieces MMS holds per item and GRN, picks an existing work order (its OAR comes with it) and reserves pieces.
MMS holds them and Stores issues exactly those pieces. OFF unless MMS_INTEGRATION_ENABLED. See docs/oms-mms-contract.md.
"""
import json
import urllib.error
import urllib.request
from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.mms_conversion import MmsConversionReservation
from app.models.order import Order  # noqa: F401  (relationship target)
from app.models.work_order import WorkOrder
from app.services import mms_link_service as link

STOCK_PATH = "/api/v1/integration/oms/conversion-stock"
RES_PATH = "/api/v1/integration/oms/reservations"
CLOSED_WO = ("dispatched", "closed")


def _wo_status(wo: WorkOrder) -> str:
    return str(getattr(wo.status, "value", wo.status) or "").lower()


class MmsConversionService:
    @staticmethod
    def enabled() -> bool:
        return link.MmsLinkService.enabled()

    @staticmethod
    def _call(method: str, path: str, body: Optional[Dict[str, Any]] = None) -> Any:
        """One call to MMS. Returns the JSON answer; turns every failure into an HTTPException the screen can show."""
        if not MmsConversionService.enabled():
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "The MMS link is switched off.")
        base = (settings.MMS_API_URL or "").rstrip("/")
        audience = (settings.MMS_API_AUDIENCE or base).strip()
        try:
            token = link._token_provider(audience)
            req = urllib.request.Request(
                base + path, method=method, data=json.dumps(body).encode("utf-8") if body is not None else None,
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json", "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=settings.MMS_API_TIMEOUT_SECONDS) as resp:
                return json.loads(resp.read().decode("utf-8") or "null")
        except urllib.error.HTTPError as e:
            try:
                detail = json.loads(e.read().decode("utf-8")).get("detail")
            except Exception:
                detail = None
            code = e.code if e.code in (404, 409, 422) else status.HTTP_502_BAD_GATEWAY
            raise HTTPException(code, f"MMS: {detail}" if detail else f"MMS answered {e.code}.")
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Could not reach MMS: {str(e)[:200]}")

    # ------------------------------------------------------------------ read
    @staticmethod
    def stock() -> Dict[str, Any]:
        return MmsConversionService._call("GET", STOCK_PATH)

    @staticmethod
    def lookup_work_order(db: Session, wo_number: str) -> Dict[str, Any]:
        wo = MmsConversionService._open_wo(db, wo_number)
        order = wo.order
        part = order.part if order is not None else None
        return {"wo_number": wo.wo_number, "oar_reference": MmsConversionService.oar_of(wo), "status": _wo_status(wo),
                "part_number": part.part_number if part is not None else None, "physical_wo_qty": wo.physical_wo_qty}

    @staticmethod
    def oar_of(wo: WorkOrder) -> Optional[str]:
        """The OAR(s) this work order belongs to: its order, plus every order of a clubbed work order."""
        nums: List[str] = []
        if wo.order is not None and wo.order.oar_number:
            nums.append(wo.order.oar_number)
        for a in wo.oar_allocations or []:
            n = a.order.oar_number if a.order is not None else None
            if n and n not in nums:
                nums.append(n)
        return ", ".join(nums)[:200] or None

    @staticmethod
    def _open_wo(db: Session, wo_number: str) -> WorkOrder:
        wo = db.query(WorkOrder).filter(WorkOrder.wo_number == (wo_number or "").strip()).first()
        if wo is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"Work order '{wo_number}' was not found.")
        if _wo_status(wo) in CLOSED_WO:
            raise HTTPException(status.HTTP_409_CONFLICT, f"Work order {wo.wo_number} is {_wo_status(wo)}; pieces cannot be reserved for it.")
        return wo

    @staticmethod
    def list_reservations(db: Session, wo_number: Optional[str] = None, res_status: Optional[str] = None) -> List[Dict[str, Any]]:
        q = db.query(MmsConversionReservation)
        if wo_number:
            q = q.filter(MmsConversionReservation.wo_number == wo_number.strip())
        if res_status:
            q = q.filter(MmsConversionReservation.status == res_status.upper())
        return [MmsConversionService._row(r) for r in q.order_by(MmsConversionReservation.created_at.desc()).limit(500).all()]

    @staticmethod
    def _row(r: MmsConversionReservation) -> Dict[str, Any]:
        return {"id": str(r.id), "wo_number": r.wo_number, "oar_reference": r.oar_reference, "item_code": r.item_code,
                "item_name": r.item_name, "oms_part_number": r.oms_part_number, "grn_number": r.grn_number, "pieces": r.pieces,
                "status": r.status, "issue_slip_number": r.issue_slip_number,
                "issued_at": r.issued_at.isoformat() if r.issued_at else None, "cancel_reason": r.cancel_reason,
                "created_by": r.created_by, "created_at": r.created_at.isoformat() if r.created_at else None}

    # ------------------------------------------------------------------ reserve / cancel / sync
    @staticmethod
    def reserve(db: Session, user, wo_number: str, lines: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Reserve pieces of one or more GRN lots for a work order. The OAR is read from the work order, never typed."""
        wo = MmsConversionService._open_wo(db, wo_number)
        if not lines:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Choose at least one lot and number of pieces.")
        oar = MmsConversionService.oar_of(wo)
        answer = MmsConversionService._call("POST", RES_PATH, {
            "oms_wo_id": str(wo.id), "oms_wo_number": wo.wo_number, "oar_reference": oar,
            "lines": [{"oms_part_number": l["oms_part_number"], "lot_entry_id": int(l["lot_entry_id"]), "pieces": int(l["pieces"])} for l in lines]})
        part_by_lot = {int(l["lot_entry_id"]): l["oms_part_number"] for l in lines}
        out = []
        for m in answer or []:
            row = db.query(MmsConversionReservation).filter(MmsConversionReservation.mms_reservation_id == m["id"]).first()
            if row is None:
                row = MmsConversionReservation(
                    work_order_id=wo.id, wo_number=wo.wo_number, oar_reference=oar, mms_reservation_id=m["id"],
                    oms_part_number=part_by_lot.get(m["lot_entry_id"]), lot_entry_id=m["lot_entry_id"], pieces=int(Decimal(str(m["pieces"]))),
                    created_by=getattr(user, "full_name", None) or getattr(user, "email", None))
                db.add(row)
            MmsConversionService._apply(row, m)
            out.append(row)
        db.commit()
        return [MmsConversionService._row(r) for r in out]

    @staticmethod
    def _apply(row: MmsConversionReservation, m: Dict[str, Any]) -> None:
        row.status = m.get("status") or row.status
        row.item_code, row.item_name, row.grn_number = m.get("item_code"), m.get("item_name"), m.get("grn_number")
        row.issue_slip_number = m.get("issue_slip_number")
        row.cancel_reason = m.get("cancel_reason") or row.cancel_reason
        row.issued_at = datetime.fromisoformat(m["issued_at"].replace("Z", "+00:00")) if m.get("issued_at") else row.issued_at
        row.synced_at = datetime.now()

    @staticmethod
    def cancel(db: Session, reservation_id, reason: str) -> Dict[str, Any]:
        row = db.query(MmsConversionReservation).filter(MmsConversionReservation.id == reservation_id).first()
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Reservation not found.")
        if row.status == "CANCELLED":
            return MmsConversionService._row(row)
        m = MmsConversionService._call("POST", f"{RES_PATH}/{row.mms_reservation_id}/cancel", {"reason": reason})
        MmsConversionService._apply(row, m)
        db.commit()
        return MmsConversionService._row(row)

    @staticmethod
    def sync(db: Session, wo_number: Optional[str] = None) -> int:
        """Pull the current status of reservations from MMS (Stores may have issued some). Returns how many changed."""
        q = db.query(MmsConversionReservation).filter(MmsConversionReservation.status == "RESERVED")
        if wo_number:
            q = q.filter(MmsConversionReservation.wo_number == wo_number.strip())
        open_rows = {r.mms_reservation_id: r for r in q.all()}
        if not open_rows:
            return 0
        wo_ids = {r.work_order_id for r in open_rows.values()}
        changed = 0
        for wid in wo_ids:
            for m in MmsConversionService._call("GET", f"{RES_PATH}?oms_wo_id={wid}") or []:
                row = open_rows.get(m["id"])
                if row is not None and m.get("status") != row.status:
                    MmsConversionService._apply(row, m)
                    changed += 1
        db.commit()
        return changed
