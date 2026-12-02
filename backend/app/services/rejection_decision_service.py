"""The Planner's decision for a rejected lot (Rejection Stock): CONVERSION or MELTING.

Only lots whose rejection GRN Stores has already booked in MMS can be decided (the counted pieces and weight are known then).
One decision per lot, never changed.

CONVERSION  The counted pieces become a new work order. This goes through the EXISTING Rejection Tracking disposition
            (RejectionService.create_disposition), which is the one ledger of what has happened to rejected pieces: it creates the
            conversion work order WITHOUT touching live WIP, checks the Conversion Part Mapping and consumes the pieces from the
            tracking record, so the same pieces can never be converted twice (here or in Rejection Tracking).
MELTING     The lot is sent to MMS stock as rejected material for melting. If a matching Rejection Tracking record has the pieces
            left, a SCRAP disposition marked SENT_FOR_MELTING is recorded on it too, so Rejection Tracking shows them as handled.

The decision is saved first and then sent to MMS (outbox row, background thread, Resend). An MMS outage never loses a decision.
"""
import logging
import uuid
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from fastapi import HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.audit import AuditLog
from app.models.mms_notice import MmsRejectionGrn, MmsRejectionNotice, RejectionLotDecision
from app.models.mrb import MRBReview
from app.models.nc import NCRecord
from app.models.rejection_disposition import RejectionDisposition
from app.models.order import Part
from app.models.user import User
from app.models.work_order import WorkOrder
from app.schemas.rejection import DispositionCreate
from app.services import mms_link_service
from app.services.conversion_mapping_service import ConversionMappingService
from app.services.mms_link_service import MmsLinkService
from app.services.rejection_service import ALL_ROUTE_STAGES, RejectionService, _consumed_qty

logger = logging.getLogger("vspl.rejection_decision")
DECISION_PATH = "/api/v1/oms-notices/decision"
MELTING_DESTINATION = "MMS Stores - rejected castings for melting"


class LotDecisionRequest(BaseModel):
    decision: Literal["CONVERSION", "MELTING"]
    remarks: Optional[str] = Field(None, max_length=1000)
    # CONVERSION only
    conversion_type: Optional[Literal["CONVERT_PART", "SAME_PART"]] = "CONVERT_PART"
    conversion_wo_number: Optional[str] = Field(None, max_length=100)
    destination_oar_number: Optional[str] = Field(None, max_length=100)
    entry_stage: Optional[str] = Field(None, max_length=20)
    reason: Optional[str] = Field(None, max_length=2000)


def _bad(detail: str, code: int = status.HTTP_400_BAD_REQUEST) -> HTTPException:
    return HTTPException(status_code=code, detail=detail)


def _iso(v) -> Optional[str]:
    return v.isoformat() if v is not None else None


def _load_lot(db: Session, mrb_id: str):
    try:
        mid = uuid.UUID(str(mrb_id))
    except ValueError:
        raise _bad("Invalid lot id.", status.HTTP_422_UNPROCESSABLE_ENTITY)
    notice = db.query(MmsRejectionNotice).filter(MmsRejectionNotice.mrb_id == mid).first()
    if notice is None:
        raise _bad("This rejected lot was not found.", status.HTTP_404_NOT_FOUND)
    grn = db.query(MmsRejectionGrn).filter(MmsRejectionGrn.mrb_id == mid).first()
    mrb = db.query(MRBReview).filter(MRBReview.id == mid).first()
    return mid, notice, grn, mrb


def _tracking_record(db: Session, mrb: Optional[MRBReview], need: int) -> Optional[NCRecord]:
    """The newest open Rejection Tracking record of this lot's work order and gate that still has `need` pieces undispositioned."""
    if mrb is None:
        return None
    for nc in db.query(NCRecord).filter(NCRecord.work_order_id == mrb.work_order_id, NCRecord.stage == mrb.stage) \
            .order_by(NCRecord.created_at.desc()).all():
        if nc.qty - _consumed_qty(db, nc.id) >= need:
            return nc
    return None


class RejectionDecisionService:
    # ------------------------------------------------------------------ what the planner needs to fill in the form
    @staticmethod
    def options(db: Session, mrb_id: str) -> Dict[str, Any]:
        _mid, notice, grn, mrb = _load_lot(db, mrb_id)
        wo = db.query(WorkOrder).filter(WorkOrder.id == mrb.work_order_id).first() if mrb else None
        part = wo.order.part if (wo is not None and wo.order is not None) else None
        pieces = grn.pieces_received if grn is not None else None
        nc = _tracking_record(db, mrb, pieces or 1)
        mappings = []
        if part is not None:
            mappings = [m.model_dump() for m in ConversionMappingService.list_mappings(db, source_part_number=part.part_number, active_only=True)]
        decided = db.query(RejectionLotDecision).filter(RejectionLotDecision.mrb_id == notice.mrb_id).first()
        return {
            "mrb_id": str(notice.mrb_id), "mrb_number": notice.mrb_number,
            "work_order_number": wo.wo_number if wo else None, "stage": mrb.stage if mrb else None,
            "source_part_number": part.part_number if part else None, "source_part_description": part.description if part else None,
            "pieces": pieces, "weight_kg": str(grn.weight_kg) if grn is not None else None,
            "grn_booked": grn is not None, "already_decided": decided is not None,
            "tracking_record": ({"nc_number": nc.nc_number, "remaining": nc.qty - _consumed_qty(db, nc.id)} if nc is not None else None),
            "approved_destinations": mappings, "entry_stages": ALL_ROUTE_STAGES,
        }

    # ------------------------------------------------------------------ decide
    @staticmethod
    def decide(db: Session, mrb_id: str, req: LotDecisionRequest, user: User) -> RejectionLotDecision:
        mid, notice, grn, mrb = _load_lot(db, mrb_id)
        if grn is None:
            raise _bad("Stores has not booked the rejection GRN for this lot yet. Decide after the GRN is done.", status.HTTP_409_CONFLICT)
        if db.query(RejectionLotDecision.id).filter(RejectionLotDecision.mrb_id == mid).first() is not None:
            raise _bad("This lot has already been decided. A decision cannot be changed.", status.HTTP_409_CONFLICT)
        qty = int(grn.pieces_received)
        now = datetime.now()
        who = user.full_name or user.email

        nc = _tracking_record(db, mrb, qty)
        row = RejectionLotDecision(
            mrb_id=mid, decision=req.decision, pieces=qty, decided_by_id=user.id, decided_by_name=who, decided_at=now,
            remarks=(req.remarks or "").strip() or None, mms_status="PENDING", mms_attempts=0,
        )

        if req.decision == "CONVERSION":
            cwo = (req.conversion_wo_number or "").strip()
            oar = (req.destination_oar_number or "").strip()
            stage = (req.entry_stage or "").strip().upper()
            reason = (req.reason or "").strip()
            if not cwo or not oar or not stage:
                raise _bad("Conversion work order name, destination OAR and entry stage are required for a conversion.")
            if stage not in ALL_ROUTE_STAGES:
                raise _bad(f"Entry stage must be one of {', '.join(ALL_ROUTE_STAGES)}.")
            if len(reason) < 3:
                raise _bad("A reason for the conversion is required.")
            if nc is None:
                raise _bad(
                    f"No open Rejection Tracking record has {qty} pieces left for this lot (work order "
                    f"{_wo(notice)}). Ask Quality to check Rejection Tracking before converting.",
                    status.HTTP_409_CONFLICT)
            row.conversion_type = req.conversion_type or "CONVERT_PART"
            row.conversion_wo_number, row.destination_oar_number, row.entry_stage, row.nc_number = cwo, oar, stage, nc.nc_number
            db.add(row)
            try:
                db.flush()
            except IntegrityError:
                db.rollback()
                raise _bad("This lot has already been decided. A decision cannot be changed.", status.HTTP_409_CONFLICT)
            try:
                # Commits the new work order, the Conversion record and the consumed pieces TOGETHER with this decision row.
                RejectionService.create_disposition(db, DispositionCreate(
                    nc_number=nc.nc_number, action=row.conversion_type, quantity=qty, destination_oar_number=oar, entry_stage=stage,
                    conversion_wo_number=cwo, reason=reason, remarks=row.remarks or f"Rejection Stock decision for {notice.mrb_number}",
                ), current_user=user)
            except Exception:
                db.rollback()             # no decision without its conversion
                raise
            new_wo = db.query(WorkOrder).filter(WorkOrder.wo_number == cwo).first()
            part = new_wo.order.part if (new_wo is not None and new_wo.order is not None) else None
            row = db.query(RejectionLotDecision).filter(RejectionLotDecision.mrb_id == mid).one()
            row.destination_part_number = part.part_number if part else None
            row.tracking_note = f"Converted through Rejection Tracking {nc.nc_number}: new work order {cwo}."
        else:
            if nc is not None:
                row.nc_number = nc.nc_number
                record_remaining = nc.qty - _consumed_qty(db, nc.id)
                db.add(RejectionDisposition(
                    nc_record_id=nc.id, action="SCRAP", quantity=qty, authorized_by_id=user.id, authorized_by_name=who,
                    remarks=row.remarks or f"Rejection Stock decision for {notice.mrb_number}: sent to MMS for melting",
                    melting_status="SENT_FOR_MELTING", melting_destination=MELTING_DESTINATION, melting_sent_by_id=user.id,
                    melting_sent_by_name=who, melting_sent_at=now,
                    melting_remarks=f"Rejection GRN {grn.grn_number}, {grn.weight_kg} kg",
                ))
                if record_remaining - qty <= 0 and nc.status != "Closed":
                    nc.status = "Closed"
                    nc.date_closed = now
                row.tracking_note = f"Recorded as scrap sent for melting on Rejection Tracking {nc.nc_number}."
            else:
                row.tracking_note = "No matching Rejection Tracking record had these pieces left; only the decision was saved."
            db.add(row)
            try:
                db.flush()
            except IntegrityError:
                db.rollback()
                raise _bad("This lot has already been decided. A decision cannot be changed.", status.HTTP_409_CONFLICT)

        db.add(AuditLog(
            user_id=user.id, user_name=who, action=f"REJECTION_LOT_{req.decision}", entity="RejectionLot", entity_id=notice.mrb_number,
            old_value=f"Lot {notice.mrb_number}: {qty} pcs counted, GRN {grn.grn_number}",
            new_value=f"Decision {req.decision}" + (f", work order {row.conversion_wo_number}" if row.conversion_wo_number else ""),
            details=row.remarks,
        ))
        db.commit()
        db.refresh(row)
        RejectionDecisionService.send_in_background(row.id)
        return row

    # ------------------------------------------------------------------ send to MMS
    @staticmethod
    def _body(db: Session, d: RejectionLotDecision) -> Dict[str, Any]:
        return {
            "mrb_id": str(d.mrb_id), "decision": d.decision, "decided_by": d.decided_by_name or "Planner", "decided_at": _iso(d.decided_at),
            "conversion_wo_number": d.conversion_wo_number, "destination_part_number": d.destination_part_number, "remarks": d.remarks,
        }

    @staticmethod
    def send_pending(db: Session, only_id=None) -> int:
        """Send every decision MMS has not taken yet, oldest first. A failed one stays queued. Returns how many MMS took."""
        if not MmsLinkService.enabled():
            return 0
        q = db.query(RejectionLotDecision).filter(RejectionLotDecision.mms_status == "PENDING")
        if only_id is not None:
            q = q.filter(RejectionLotDecision.id == only_id)
        sent = 0
        for d in q.order_by(RejectionLotDecision.decided_at.asc()).all():
            err = MmsLinkService._post(RejectionDecisionService._body(db, d), DECISION_PATH)
            d.mms_attempts = (d.mms_attempts or 0) + 1
            if err is None:
                d.mms_status, d.mms_sent_at, d.mms_error = "SENT", datetime.now(), None
                sent += 1
            else:
                d.mms_error = err[:500]
        try:
            db.commit()
        except Exception:
            db.rollback()
        return sent

    @staticmethod
    def send_in_background(decision_id) -> None:
        """Fire and forget after the decision is saved. A failure leaves it PENDING for Resend; it never reaches the caller."""
        if not MmsLinkService.enabled():
            return

        def work():
            try:
                from app.core.database import SessionLocal
                with SessionLocal() as s2:
                    s2.info["mms_link_skip"] = True
                    s2.info["dc_link_skip"] = True
                    RejectionDecisionService.send_pending(s2, decision_id)
            except Exception:
                logger.exception("Sending the rejection decision to MMS failed (it stays queued)")

        try:
            mms_link_service._spawn(work)
        except Exception:
            logger.exception("Could not start the send to MMS (the decision stays queued)")


def _wo(notice: MmsRejectionNotice) -> str:
    import json
    try:
        return json.loads(notice.payload or "{}").get("work_order_number") or "-"
    except Exception:
        return "-"
