"""OMS -> MMS rejected-material notices (step 1 of docs/oms-mms-contract.md).

Everything is OFF unless MMS_INTEGRATION_ENABLED. MRB decisions are noticed from outside the MRB code (a session event after the
commit, on a session of its own), so a failure here can never break or delay an MRB decision. Sending happens on a background
thread; whatever is not taken by MMS stays queued and is retried by `retry_pending` (admin button / sweep).
"""
import json
import logging
import threading
import urllib.error
import urllib.request
from datetime import datetime
import uuid
from decimal import Decimal
from typing import Any, Callable, Dict, Iterable, List, Optional

from fastapi import HTTPException, status

from sqlalchemy import event
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.mms_notice import MmsRejectionGrn, MmsRejectionNotice, RejectionLotDecision
from app.models.mrb import MRBReview

logger = logging.getLogger("vspl.mms_link")
FINAL_MRB = ("APPROVED", "ADJUSTED", "REJECTED")
NOTICE_PATH = "/api/v1/oms-notices"
# VERIFIED_OK is deliberately absent: it only describes the OK pieces (the MRB form saves it by default when no rejections were
# reported, even if QA then enters rejected pieces), so rejected pieces on such a ticket still count.
NOT_MELTABLE = ("REWORK", "CONCESSION", "RECLASSIFY_OK", "RETURN_TO_SUPPLIER")

# () -> Google ID token for the audience. Replaced in tests.
TokenProvider = Callable[[str], str]


def _google_token(audience: str) -> str:
    from google.auth.transport.requests import Request
    from google.oauth2 import id_token
    return id_token.fetch_id_token(Request(), audience)


_token_provider: TokenProvider = _google_token
_spawn: Callable[[Callable[[], None]], None] = lambda fn: threading.Thread(target=fn, daemon=True).start()


def set_token_provider(fn: Optional[TokenProvider]) -> None:
    global _token_provider
    _token_provider = fn or _google_token


def set_spawner(fn: Optional[Callable[[Callable[[], None]], None]]) -> None:
    global _spawn
    _spawn = fn or (lambda f: threading.Thread(target=f, daemon=True).start())


def _now() -> datetime:
    return datetime.now()


def _iso(v) -> Optional[str]:
    return v.isoformat() if v is not None else None


class MmsLinkService:
    @staticmethod
    def enabled() -> bool:
        return bool(settings.MMS_INTEGRATION_ENABLED and (settings.MMS_API_URL or "").strip())

    # ------------------------------------------------------------------ what counts as rejected
    @staticmethod
    def rejected_pieces(m: MRBReview) -> int:
        """Rejected pieces of one decided MRB ticket that go back to MMS as material to melt or convert.
        Scrapped / rejected pieces count. Pieces that stay in production (rework, concession, reclassified OK) or go back to
        a supplier do not. The label VERIFIED_OK does not hide rejected pieces (see NOT_MELTABLE)."""
        if m.status == "REJECTED":
            return int(m.reported_ok_qty or 0) + int(m.reported_reject_qty or 0)
        if (m.disposition or "").upper() in NOT_MELTABLE:
            return 0
        rej = m.verified_reject_qty if m.verified_reject_qty is not None else (m.reported_reject_qty or 0)
        return int(rej)

    @staticmethod
    def _body(db: Session, m: MRBReview, pieces: int) -> Dict[str, Any]:
        wo = m.work_order
        order = wo.order if wo is not None else None
        part = order.part if order is not None else None
        return {
            "mrb_id": str(m.id), "mrb_number": m.mrb_number,
            "work_order_number": wo.wo_number if wo is not None else None,
            "part_number": part.part_number if part is not None else None,
            "part_name": part.description if part is not None else None,
            "heat_number": m.heat_number or (wo.heat_number if wo is not None else None),
            "pieces": pieces,
            "reason": (m.review_notes or m.floor_remarks or None),
            "defect_code": m.verified_defect_code or m.reported_defect_code,
            "reviewed_by": m.reviewed_by_name, "reviewed_at": _iso(m.reviewed_at),
        }

    # ------------------------------------------------------------------ queue
    @staticmethod
    def process_mrb_changes(db: Session, mrb_ids: Iterable) -> int:
        """Queue a notice for each newly decided ticket with rejected pieces. Returns how many were queued."""
        if not MmsLinkService.enabled():
            return 0
        queued = 0
        for m in db.query(MRBReview).filter(MRBReview.id.in_(list(mrb_ids))).all():
            if m.status not in FINAL_MRB or (m.reviewed_by_name or "").startswith("System ("):
                continue
            pieces = MmsLinkService.rejected_pieces(m)
            if pieces <= 0:
                continue
            if db.query(MmsRejectionNotice.id).filter(MmsRejectionNotice.mrb_id == m.id).first():
                continue
            db.add(MmsRejectionNotice(mrb_id=m.id, mrb_number=m.mrb_number, pieces=pieces,
                                      payload=json.dumps(MmsLinkService._body(db, m, pieces))))
            queued += 1
        if queued:
            db.commit()
        return queued

    # ------------------------------------------------------------------ send
    @staticmethod
    def _post(body: Dict[str, Any], path: str = NOTICE_PATH) -> Optional[str]:
        """POST one notice. None on success, else a short error. Never raises."""
        try:
            base = (settings.MMS_API_URL or "").rstrip("/")
            audience = (settings.MMS_API_AUDIENCE or base).strip()
            if not base:
                return "MMS_API_URL is not configured."
            token = _token_provider(audience)
            req = urllib.request.Request(
                base + path, data=json.dumps(body).encode("utf-8"), method="POST",
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json", "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=settings.MMS_API_TIMEOUT_SECONDS) as resp:
                return None if 200 <= resp.status < 300 else f"MMS answered {resp.status}."
        except urllib.error.HTTPError as e:
            try:
                detail = json.loads(e.read().decode("utf-8")).get("detail")
            except Exception:
                detail = None
            return f"MMS answered {e.code}" + (f": {str(detail)[:200]}" if detail else ".")
        except Exception as e:
            return f"Could not reach MMS: {str(e)[:200]}"

    @staticmethod
    def retry_pending(db: Session, mrb_id=None) -> int:
        """Send every queued notice, oldest first. A failed one is left for the next run. Returns how many were taken."""
        if not MmsLinkService.enabled():
            return 0
        q = db.query(MmsRejectionNotice).filter(MmsRejectionNotice.status == "PENDING")
        if mrb_id is not None:
            q = q.filter(MmsRejectionNotice.mrb_id == mrb_id)
        sent = 0
        for n in q.order_by(MmsRejectionNotice.created_at.asc()).all():
            err = MmsLinkService._post(json.loads(n.payload))
            n.attempts = (n.attempts or 0) + 1
            if err is None:
                n.status, n.sent_at, n.last_error = "SENT", _now(), None
                sent += 1
            else:
                n.last_error = err[:500]
        try:
            db.commit()
        except Exception:
            db.rollback()
        return sent


    # ------------------------------------------------------------------ MMS -> OMS: the rejection GRN
    @staticmethod
    def receive_grn(db: Session, mrb_id: uuid.UUID, grn_number: str, pieces_received: int, weight_kg: Decimal,
                    remarks: Optional[str], created_by: Optional[str], created_at: Optional[datetime]) -> tuple:
        """Store the GRN MMS booked for a lot. Returns (row, created).
        Same lot + same GRN number -> stored once (200). Same lot, different GRN number -> 409. Unknown lot -> 404.
        More pieces counted than OMS reported -> 422. Never touches MRB, production or stock."""
        notice = db.query(MmsRejectionNotice).filter(MmsRejectionNotice.mrb_id == mrb_id).first()
        if notice is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "OMS has no rejected lot with this MRB id.")
        existing = db.query(MmsRejectionGrn).filter(MmsRejectionGrn.mrb_id == mrb_id).first()
        if existing is not None:
            if existing.grn_number != grn_number:
                raise HTTPException(status.HTTP_409_CONFLICT, f"This lot already has GRN {existing.grn_number}; nothing was changed.")
            return existing, False
        clash = db.query(MmsRejectionGrn.id).filter(MmsRejectionGrn.grn_number == grn_number).first()
        if clash is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, "This GRN number already belongs to another lot; nothing was changed.")
        if pieces_received > notice.pieces:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                                f"MMS counted {pieces_received} but OMS reported {notice.pieces} for this lot.")
        row = MmsRejectionGrn(mrb_id=mrb_id, grn_number=grn_number, pieces_notified=notice.pieces, pieces_received=pieces_received,
                              weight_kg=weight_kg, remarks=remarks, created_by=created_by, mms_created_at=created_at)
        db.add(row)
        db.commit()
        db.refresh(row)
        return row, True

    # ------------------------------------------------------------------ Rejection Stock (read model for the OMS screen)
    @staticmethod
    def rejection_stock(db: Session, grn_status: Optional[str] = None, limit: int = 500) -> Dict[str, Any]:
        """One row per rejected lot reported to MMS, with whether Stores has booked its GRN."""
        grns = {g.mrb_id: g for g in db.query(MmsRejectionGrn).all()}
        decisions = {d.mrb_id: d for d in db.query(RejectionLotDecision).all()}
        rows: List[Dict[str, Any]] = []
        for n in db.query(MmsRejectionNotice).order_by(MmsRejectionNotice.created_at.desc(), MmsRejectionNotice.mrb_number.desc()).all():
            try:
                body = json.loads(n.payload or "{}")
            except Exception:
                body = {}
            g = grns.get(n.mrb_id)
            d = decisions.get(n.mrb_id)
            rows.append({
                "mrb_id": str(n.mrb_id), "mrb_number": n.mrb_number,
                "work_order_number": body.get("work_order_number"), "part_number": body.get("part_number"),
                "part_name": body.get("part_name"), "heat_number": body.get("heat_number"),
                "pieces_notified": n.pieces, "defect_code": body.get("defect_code"), "reason": body.get("reason"),
                "decided_by": body.get("reviewed_by"), "notified_at": _iso(n.created_at),
                "sent_to_mms": n.status == "SENT", "send_error": n.last_error if n.status != "SENT" else None,
                "grn_status": "GRN_DONE" if g is not None else "AWAITING_GRN",
                "grn_number": g.grn_number if g is not None else None,
                "pieces_received": g.pieces_received if g is not None else None,
                "weight_kg": str(g.weight_kg) if g is not None else None,
                "difference": (n.pieces - g.pieces_received) if g is not None else None,
                "remarks": g.remarks if g is not None else None, "grn_by": g.created_by if g is not None else None,
                "grn_at": _iso(g.mms_created_at or g.received_at) if g is not None else None,
                "decision": d.decision if d is not None else None,
                "decision_by": d.decided_by_name if d is not None else None,
                "decided_at": _iso(d.decided_at) if d is not None else None,
                "decision_remarks": d.remarks if d is not None else None,
                "conversion_wo_number": d.conversion_wo_number if d is not None else None,
                "destination_part_number": d.destination_part_number if d is not None else None,
                "decision_note": d.tracking_note if d is not None else None,
                "decision_sent_to_mms": (d.mms_status == "SENT") if d is not None else None,
                "decision_send_error": (d.mms_error if d.mms_status != "SENT" else None) if d is not None else None,
            })
        summary = {"total": len(rows), "awaiting_grn": sum(1 for r in rows if r["grn_status"] == "AWAITING_GRN"),
                   "grn_done": sum(1 for r in rows if r["grn_status"] == "GRN_DONE"),
                   "not_sent_to_mms": sum(1 for r in rows if not r["sent_to_mms"]),
                   "to_decide": sum(1 for r in rows if r["grn_status"] == "GRN_DONE" and r["decision"] is None),
                   "conversion": sum(1 for r in rows if r["decision"] == "CONVERSION"),
                   "melting": sum(1 for r in rows if r["decision"] == "MELTING")}
        if grn_status:
            rows = [r for r in rows if r["grn_status"] == grn_status]
        return {"summary": summary, "items": rows[:limit]}


# ------------------------------------------------------------------------------------------- MRB listener
# Same pattern as the DC link: collect ticket ids while the session flushes, look at them only after the commit.
@event.listens_for(Session, "after_flush")
def _mms_collect_mrb(session, flush_context):
    try:
        if not settings.MMS_INTEGRATION_ENABLED or session.info.get("mms_link_skip"):
            return
        ids = session.info.setdefault("mms_mrb_ids", set())
        for obj in list(session.new) + list(session.dirty):
            if isinstance(obj, MRBReview) and obj.id is not None:
                ids.add(obj.id)
    except Exception:
        pass


@event.listens_for(Session, "after_rollback")
def _mms_forget_mrb(session):
    session.info.pop("mms_mrb_ids", None)


@event.listens_for(Session, "after_commit")
def _mms_after_commit(session):
    ids = session.info.pop("mms_mrb_ids", None)
    if not ids or session.info.get("mms_link_skip"):
        return
    try:
        bind = session.get_bind()

        def work():
            try:
                with Session(bind=bind) as s2:
                    s2.info["mms_link_skip"] = True
                    s2.info["dc_link_skip"] = True
                    if MmsLinkService.process_mrb_changes(s2, ids):
                        MmsLinkService.retry_pending(s2)
            except Exception:
                logger.exception("MMS notice failed (it stays queued)")

        _spawn(work)
    except Exception:
        pass
