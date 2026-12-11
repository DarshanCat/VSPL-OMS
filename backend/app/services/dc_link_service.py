"""DC Software <-> OMS vendor dispatch sync, version 2 (contract: dc-oms-integration-contract.md, VERSION 2 block).

The person at the gate picks a quantity and the gate it should be received at, in Production Entry. OMS asks DC Software
to make the DC; Stores enter the vendor and process there. From then on DC Software reports and OMS follows:

    PLANNED -> DC_CREATED -> AT_VENDOR -> SECURITY_IN -> RECEIVED -> MRB_DONE -> APPROVED        (CANCELLED only from PLANNED)
    Requested   DC created    Outside      Inside        Store count   MRB done    SCM approved

Safety rules:
  * Nothing here counts production. The trip is opened at Send and closed at the Store entry by the existing
    VendorTripService (send / record_return), so every existing counting rule and audit line still applies. The pieces
    leave the gate at Send (a placeholder trip), which means production entry and moves cannot touch them.
  * Everything is off unless DC_INTEGRATION_ENABLED (and vendor trips) are on.
  * Telling DC never blocks or rolls back OMS work: failures are stored and resent (planning request on the intent,
    later messages in an outbox).
  * Every inbound event carries an event_id, recorded in the same transaction as the change it causes, so a retry of
    the same event is a no-op and can never be applied twice.
  * MRB decisions are noticed from outside the MRB code (a session event after the commit), so a failure here can never
    break an MRB decision; a sweep (refresh) repairs anything missed.
"""
import hmac
import json
import secrets
import urllib.error
import urllib.request
import uuid
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from fastapi import HTTPException, status
from sqlalchemy import event
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import hash_password
from app.models.audit import AuditLog
from app.models.dc_intent import DcIntegrationEvent, DcIntentReview, DcOutboundEvent, VendorDispatchIntent
from app.models.mrb import MRBReview
from app.models.production import ProductionUpdate
from app.models.setup_planning import WOHeat
from app.models.production_movement import StageWIP
from app.models.user import User, UserRole
from app.models.vendor import VendorDispatch
from app.models.work_order import WORoute, WorkOrder
from app.services.oms_integration_service import OMSIntegrationService, match_route_stage
from app.services.vendor_trip_service import COMPLETED, UNPROCESSED, VendorTripService, _remaining, is_scm

SERVICE_USER_EMAIL = "dc-integration@system.vspl"
CANCEL_WITH_DC_ROLES = (UserRole.SCM, UserRole.ADMIN)
PENDING_VENDOR = "Awaiting DC"                      # the trip's vendor until Stores create the DC
_NO_RETURN_GATES = ("DISPATCH",)
FINAL_MRB = ("APPROVED", "ADJUSTED", "REJECTED")
EDITOR_RECEIPT = "data-editor-receipt"                 # outbound event: super admin Data Editor closed / corrected a DC trip


def _bad(detail: str, code: int = status.HTTP_400_BAD_REQUEST) -> HTTPException:
    return HTTPException(status_code=code, detail=detail)


def _now() -> datetime:
    return datetime.now()


def _iso(d: Any) -> Optional[str]:
    if d is None:
        return None
    return d.isoformat() if hasattr(d, "isoformat") else str(d)


class DcLinkService:
    # ------------------------------------------------------------------------- switches
    @staticmethod
    def enabled() -> bool:
        return bool(settings.DC_INTEGRATION_ENABLED) and VendorTripService.enabled()

    @staticmethod
    def outbound_configured() -> bool:
        return bool(settings.DC_API_URL.strip() and settings.DC_API_TOKEN.strip())

    @staticmethod
    def require_enabled() -> None:
        if not DcLinkService.enabled():
            raise _bad("The DC Software link is not enabled.", status.HTTP_503_SERVICE_UNAVAILABLE)

    @staticmethod
    def token_ok(presented: Optional[str]) -> bool:
        expected = (settings.DC_INBOUND_TOKEN or "").strip()
        return bool(expected) and bool(presented) and hmac.compare_digest(presented.strip(), expected)

    # --------------------------------------------------------------------- service user
    @staticmethod
    def service_user(db: Session) -> User:
        """The reserved, password-less account that DC Software's calls act as. It has the SCM role so the
        vendor trip service's role checks and audit trail work unchanged, and nobody knows its password."""
        u = db.query(User).filter(User.email == SERVICE_USER_EMAIL).first()
        if u is None:
            u = User(full_name="DC Software (integration)", email=SERVICE_USER_EMAIL,
                     hashed_password=hash_password(secrets.token_urlsafe(48)), role=UserRole.SCM,
                     is_active=True, must_change_password=False)
            db.add(u)
            db.flush()
        elif not u.is_active:
            u.is_active = True
            db.flush()
        return u

    # --------------------------------------------------------------------------- helpers
    @staticmethod
    def _wo(db: Session, wo_number: str) -> WorkOrder:
        wo = db.query(WorkOrder).filter(WorkOrder.wo_number == (wo_number or "").strip()).first()
        if not wo:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"Work Order '{wo_number}' not found.")
        return wo

    @staticmethod
    def _trip(db: Session, i: VendorDispatchIntent) -> Optional[VendorDispatch]:
        if i.trip_id:
            return db.query(VendorDispatch).filter(VendorDispatch.id == i.trip_id).first()
        return None

    @staticmethod
    def get(db: Session, intent_id: str) -> VendorDispatchIntent:
        try:
            i = db.query(VendorDispatchIntent).filter(VendorDispatchIntent.id == intent_id).first()
        except Exception:
            db.rollback()
            i = None
        if not i:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Planned dispatch not found.")
        return i

    # ----------------------------------------------------------------------- Send to vendor
    @staticmethod
    def plan(db: Session, wo_number: str, stage: str, qty: int, target_return_stage: Optional[str],
             source_state: Optional[str] = None, user: Optional[User] = None, vendor_name: Optional[str] = None,
             process_name: Optional[str] = None, remarks: Optional[str] = None,
             expected_return_date: Optional[date] = None) -> VendorDispatchIntent:
        """Production Entry 'Send to vendor' with the DC link on: pieces and the receive gate. The pieces leave the gate
        now (a placeholder trip through the normal trip code); DC Software is asked to create the DC."""
        DcLinkService.require_enabled()
        if qty is None or int(qty) <= 0:
            raise _bad("Pieces to send must be greater than zero.")
        if source_state is not None and source_state not in (UNPROCESSED, COMPLETED):
            raise _bad("source_state must be UNPROCESSED or COMPLETED.")
        wo = DcLinkService._wo(db, wo_number)
        routes = [r.stage for r in db.query(WORoute).filter(WORoute.work_order_id == wo.id).order_by(WORoute.sequence).all()]
        matched = match_route_stage(stage, routes)
        if not matched:
            raise _bad(f"Stage '{stage}' is not part of the route for WO '{wo.wo_number}'. Valid route: {' -> '.join(routes)}")
        ret = matched
        if (target_return_stage or "").strip():
            ret = match_route_stage(target_return_stage, routes)
            if not ret:
                raise _bad(f"Receive gate '{target_return_stage}' is not part of the route for WO '{wo.wo_number}'.")
            if ret != matched and (ret.upper() in _NO_RETURN_GATES or routes.index(ret) < routes.index(matched)):
                raise _bad(f"The pieces cannot be received at '{ret}' from {matched}: choose {matched} or a later gate (not Dispatch).")

        intent = VendorDispatchIntent(
            id=uuid.uuid4(), work_order_id=wo.id, stage=matched, source_state=source_state, qty=int(qty),
            vendor_name=(vendor_name or "").strip() or None, process_name=(process_name or "").strip() or None,
            target_return_stage=ret, remarks=(remarks or "").strip() or None, expected_return_date=expected_return_date,
            status="PLANNED", planned_by=user.id if user else None, planned_by_name=user.full_name if user else None)
        intent.placeholder_dc = f"REQ-{intent.id.hex[:10].upper()}"
        db.add(intent)
        db.flush()
        db.add(AuditLog(
            user_id=user.id if user else None, user_name=user.full_name if user else "SCM",
            action="VENDOR_DISPATCH_PLANNED", entity="WorkOrder", entity_id=wo.wo_number,
            new_value=f"Sent {qty} pcs from {matched} to a vendor, to be received at {ret}",
            details="DC Software is asked to create the DC. The vendor, DC number and process come from DC Software."))
        try:
            # send() checks the pieces and the user's right to send from this gate, then commits the request and the trip together.
            res = VendorTripService.send(
                db, wo.wo_number, matched, int(qty), intent.vendor_name or PENDING_VENDOR, intent.placeholder_dc,
                source_state=source_state, process_name=intent.process_name, remarks=intent.remarks, current_user=user, origin="DC")
        except HTTPException:
            db.rollback()
            raise
        trip = db.query(VendorDispatch).filter(VendorDispatch.id == res["trip_id"]).first()
        intent.trip_id = trip.id
        intent.source_state = trip.source_state
        trip.target_return_stage = ret
        db.commit()
        DcLinkService.notify_dc(db, intent, "PLAN")          # never raises; a failure is stored for a resend
        db.refresh(intent)
        return intent

    # ------------------------------------------------------------------------- outbound
    @staticmethod
    def _post_dc_ex(path: str, body: Dict[str, Any]) -> tuple:
        """POST to DC Software. Returns (outcome, message): ("ok", None), ("refused", why) when DC Software answered with a
        4xx (it looked at the request and said no), or ("unavailable", why) when it could not be reached or failed (5xx,
        timeout, not configured). Never raises."""
        try:
            if not DcLinkService.outbound_configured():
                return "unavailable", "DC_API_URL / DC_API_TOKEN are not configured."
            req = urllib.request.Request(
                settings.DC_API_URL.rstrip("/") + path, data=json.dumps(body).encode("utf-8"), method="POST",
                headers={"x-oms-token": settings.DC_API_TOKEN, "Content-Type": "application/json", "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=settings.DC_API_TIMEOUT_SECONDS) as resp:
                return ("ok", None) if 200 <= resp.status < 300 else ("unavailable", f"DC Software answered {resp.status}.")
        except urllib.error.HTTPError as e:
            try:
                detail = json.loads(e.read().decode("utf-8")).get("error")
            except Exception:
                detail = None
            msg = f"DC Software answered {e.code}" + (f": {detail}" if detail else ".")
            return ("refused" if 400 <= e.code < 500 else "unavailable"), msg
        except Exception as e:  # unreachable, timeout, bad config...
            return "unavailable", f"Could not reach DC Software: {str(e)[:200]}"

    @staticmethod
    def _post_dc(path: str, body: Dict[str, Any]) -> Optional[str]:
        """POST to DC Software. Returns None on success, else a short error. Never raises."""
        outcome, msg = DcLinkService._post_dc_ex(path, body)
        return None if outcome == "ok" else msg

    @staticmethod
    def _payload(db: Session, intent: VendorDispatchIntent, action: str) -> Dict[str, Any]:
        wo = db.query(WorkOrder).filter(WorkOrder.id == intent.work_order_id).first()
        order = wo.order if wo is not None else None
        part = order.part if order is not None else None
        heats = [h.heat_number for h in db.query(WOHeat).filter(WOHeat.work_order_id == intent.work_order_id)
                 .order_by(WOHeat.added_at.asc()).all() if h.heat_number]
        if not heats and wo is not None and wo.heat_number:
            heats = [wo.heat_number]
        return {
            "action": action, "intent_id": str(intent.id), "wo_number": wo.wo_number if wo else None,
            "part_number": part.part_number if part else None, "part_description": part.description if part else None,
            "material_grade": part.grade if part else None, "heat_numbers": heats,
            "customer_name": order.customer.name if order is not None and order.customer is not None else None,
            "stage": intent.stage, "source_state": intent.source_state, "qty": intent.qty,
            "vendor_name": intent.vendor_name, "process_name": intent.process_name,
            "target_return_stage": intent.target_return_stage, "expected_return_date": _iso(intent.expected_return_date),
            "remarks": intent.remarks, "planned_by": intent.planned_by_name, "planned_at": _iso(intent.planned_at),
        }

    @staticmethod
    def notify_dc(db: Session, intent: VendorDispatchIntent, action: str = "PLAN") -> bool:
        """Tell DC Software about the dispatch. Never raises: the outcome is stored on the intent."""
        err = None
        try:
            err = DcLinkService._post_dc("/api/integrations/oms/wo-intent", DcLinkService._payload(db, intent, action))
        except Exception as e:
            err = f"Could not build the request: {str(e)[:200]}"
        try:
            intent.dc_notify_attempts = (intent.dc_notify_attempts or 0) + 1
            if err is None:
                intent.dc_notified_at = _now()
                intent.dc_notify_error = None
            else:
                intent.dc_notify_error = err[:500]
            db.commit()
        except Exception:
            db.rollback()
        return err is None

    @staticmethod
    def _enqueue(db: Session, intent: VendorDispatchIntent, event_type: str, path: str, body: Dict[str, Any]) -> DcOutboundEvent:
        """Queue a message for DC Software (committed with the change that caused it) and try to send it."""
        eid = str(uuid.uuid4())
        ev = DcOutboundEvent(event_id=eid, event_type=event_type, intent_id=intent.id,
                             payload=json.dumps({"path": path, "body": {**body, "event_id": eid}}))
        db.add(ev)
        db.flush()
        return ev

    @staticmethod
    def queue_editor_receipt(db: Session, intent: VendorDispatchIntent, counted_qty: int, actor: User, reason: str,
                             source: str, wo_number: str) -> DcOutboundEvent:
        """The Data Editor says `counted_qty` pieces (cumulative) came back from the vendor on this intent's DC. Queued in the
        caller's transaction (so it exists only if the OMS change commits) and sent after the commit with send_editor_events.
        A DC Software outage or refusal never rolls back or blocks the OMS change."""
        return DcLinkService._enqueue(db, intent, EDITOR_RECEIPT, "/api/integrations/oms/data-editor-receipt", {
            "intent_id": str(intent.id), "dc_number": intent.dc_number, "wo_number": wo_number, "counted_qty": int(counted_qty),
            "applied_by": actor.full_name or actor.email, "reason": (reason or "")[:500], "source": source, "applied_at": _iso(_now())})

    @staticmethod
    def send_editor_events(db: Session, intent_ids) -> None:
        """After the OMS change committed: try to deliver. Never raises."""
        try:
            for iid in intent_ids:
                DcLinkService.retry_outbound(db, iid)
        except Exception:
            db.rollback()

    @staticmethod
    def editor_sync_for_wo(db: Session, work_order_id) -> List[Dict[str, Any]]:
        """What happened to the Data Editor messages of a work order's DCs (shown to the admin): SENT, PENDING (waiting for DC
        Software) or REFUSED (with DC Software's reason)."""
        out = []
        rows = (db.query(DcOutboundEvent, VendorDispatchIntent).join(VendorDispatchIntent, VendorDispatchIntent.id == DcOutboundEvent.intent_id)
                .filter(VendorDispatchIntent.work_order_id == work_order_id, DcOutboundEvent.event_type == EDITOR_RECEIPT)
                .order_by(DcOutboundEvent.created_at.desc()).limit(20).all())
        for ev, it in rows:
            body = json.loads(ev.payload).get("body", {})
            out.append({"event_id": ev.event_id, "dc_number": it.dc_number, "counted_qty": body.get("counted_qty"), "status": ev.status,
                        "error": ev.last_error, "attempts": ev.attempts, "created_at": _iso(ev.created_at), "sent_at": _iso(ev.sent_at)})
        return out

    @staticmethod
    def resend_editor_event(db: Session, event_id: str) -> DcOutboundEvent:
        """Admin: send a REFUSED / PENDING Data Editor message again (after DC Software was fixed)."""
        ev = db.query(DcOutboundEvent).filter(DcOutboundEvent.event_id == event_id, DcOutboundEvent.event_type == EDITOR_RECEIPT).first()
        if ev is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Message not found.")
        if ev.status == "SENT":
            return ev
        ev.status = "PENDING"
        db.commit()
        DcLinkService.retry_outbound(db, ev.intent_id)
        db.refresh(ev)
        return ev

    @staticmethod
    def retry_outbound(db: Session, only_intent=None) -> int:
        """Send every queued message, oldest first. A dispatch's messages go in order: if one fails, its later ones wait.
        Returns how many were sent."""
        q = db.query(DcOutboundEvent).filter(DcOutboundEvent.status == "PENDING")
        if only_intent is not None:
            q = q.filter(DcOutboundEvent.intent_id == only_intent)
        blocked, sent = set(), 0
        for ev in q.order_by(DcOutboundEvent.created_at.asc()).all():
            if ev.intent_id in blocked:
                continue
            data = json.loads(ev.payload)
            outcome, err = DcLinkService._post_dc_ex(data["path"], data["body"])
            ev.attempts = (ev.attempts or 0) + 1
            if outcome == "ok":
                ev.status, ev.sent_at, ev.last_error = "SENT", _now(), None
                sent += 1
            elif outcome == "refused" and ev.event_type == EDITOR_RECEIPT:
                # DC Software looked and said no (cancelled DC, already beyond Store...). Retrying cannot change that, so the
                # reason is kept for the admin and the message stops; it never blocks the dispatch's other messages.
                ev.status, ev.last_error = "REFUSED", (err or "")[:500]
            else:
                ev.last_error = (err or "")[:500]
                blocked.add(ev.intent_id)
        try:
            db.commit()
        except Exception:
            db.rollback()
        return sent

    # ------------------------------------------------------------------------ SCM actions
    @staticmethod
    def resend(db: Session, intent_id: str) -> VendorDispatchIntent:
        DcLinkService.require_enabled()
        i = DcLinkService.get(db, intent_id)
        if i.status == "PLANNED":
            DcLinkService.notify_dc(db, i, "PLAN")
        DcLinkService.retry_outbound(db, i.id)
        db.refresh(i)
        return i

    @staticmethod
    def cancel(db: Session, intent_id: str, reason: str, user: Optional[User] = None) -> VendorDispatchIntent:
        DcLinkService.require_enabled()
        why = (reason or "").strip()
        if len(why) < 3:
            raise _bad("A reason is required to cancel a planned dispatch.")
        i = DcLinkService.get(db, intent_id)
        if i.status != "PLANNED":
            raise _bad("Only a dispatch that DC Software has not turned into a DC yet can be cancelled here.", status.HTTP_409_CONFLICT)
        wo = db.query(WorkOrder).filter(WorkOrder.id == i.work_order_id).first()
        i.status = "CANCELLED"
        i.cancelled_at = _now()
        i.cancel_reason = why[:500]
        db.add(AuditLog(user_id=user.id if user else None, user_name=user.full_name if user else "SCM",
                        action="VENDOR_DISPATCH_PLAN_CANCELLED", entity="WorkOrder", entity_id=wo.wo_number if wo else "",
                        new_value=f"Cancelled sent dispatch of {i.qty} pcs: {why}"))
        trip = DcLinkService._trip(db, i)
        try:
            if trip is not None and trip.status == "AT_VENDOR":
                # the pieces go back to the gate they left from; commits this change together with the cancelled trip
                VendorTripService.cancel(db, str(trip.id), f"Cancelled before DC: {why}", current_user=DcLinkService.service_user(db))
            else:
                db.commit()
        except HTTPException:
            db.rollback()
            raise
        DcLinkService.notify_dc(db, i, "CANCEL")
        db.refresh(i)
        return i

    @staticmethod
    def can_cancel_with_dc(user: Optional[User]) -> bool:
        """Only SCM and Admin may cancel a trip whose DC exists (it deletes that DC in DC Software)."""
        if user is None:
            return False
        return any(r in CANCEL_WITH_DC_ROLES for r in (user.role, getattr(user, "secondary_role", None)) if r is not None)

    @staticmethod
    def cancel_with_dc(db: Session, intent_id: str, reason: str, user: Optional[User] = None) -> tuple:
        """SCM/Admin cancels a dispatch whose DC already exists, while nothing at all has been received.

        Order of work (so nothing is left half-done):
          1. every OMS check, with no change made;
          2. ask DC Software to delete its DC. DC Software decides whether that is safe; if it says no (409 ...) the trip and
             the dispatch stay exactly as they were and SCM sees DC Software's reason;
          3. cancel the trip (the pieces go back to their gate), the dispatch and write the audit line in ONE commit.
        If DC Software cannot be reached at step 2 the cancel still goes ahead and the delete request waits in the outbox
        and is retried (a later refusal stays visible on the dispatch as an unsent message).
        Returns (intent, trip_response)."""
        DcLinkService.require_enabled()
        if not DcLinkService.can_cancel_with_dc(user):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Only SCM or Admin can cancel a trip that has a DC.")
        why = (reason or "").strip()
        if len(why) < 3:
            raise _bad("A reason is required to cancel a trip that has a DC.")
        i = DcLinkService.get(db, intent_id)
        if i.status == "PLANNED":
            raise _bad("DC Software has not created a DC for this dispatch yet; cancel it as a planned dispatch instead.", status.HTTP_409_CONFLICT)
        if i.status not in ("DC_CREATED", "AT_VENDOR"):
            raise _bad(f"This dispatch is {i.status.replace('_', ' ').lower()}; a trip with a DC can be cancelled only before anything is received.", status.HTTP_409_CONFLICT)
        trip = DcLinkService._trip(db, i)
        if (i.received_qty or 0) > 0 or (i.attributed_qty or 0) > 0 or trip is None or trip.status != "AT_VENDOR" \
                or (trip.received_qty or 0) > 0 or (trip.scrap_qty or 0) > 0:
            raise _bad("Pieces have already been received or scrapped on this trip, so it cannot be cancelled.", status.HTTP_409_CONFLICT)
        if not i.dc_number:
            raise _bad("This dispatch has no DC number yet.", status.HTTP_409_CONFLICT)
        wo = db.query(WorkOrder).filter(WorkOrder.id == i.work_order_id).first()
        who = user.full_name if user else "SCM"
        dc_no = i.dc_number
        body = {"intent_id": str(i.id), "dc_number": dc_no, "reason": why, "cancelled_by": who}

        outcome, err = DcLinkService._post_dc_ex("/api/integrations/oms/cancel-dc", {**body, "event_id": str(uuid.uuid4())})
        if outcome == "refused":
            raise _bad(f"DC #{dc_no} was not removed and the trip is unchanged. {err}", status.HTTP_409_CONFLICT)

        i.status = "CANCELLED"
        i.cancelled_at = _now()
        i.cancel_reason = why[:500]
        db.add(AuditLog(user_id=user.id if user else None, user_name=who, action="VENDOR_TRIP_CANCELLED_WITH_DC",
                        entity="WorkOrder", entity_id=wo.wo_number if wo else "",
                        old_value=f"{i.qty} pcs at {i.vendor_name or 'vendor'} on DC #{dc_no}",
                        new_value=f"Cancelled trip and removed DC #{dc_no}: {why}",
                        details=("DC Software deleted the DC." if outcome == "ok"
                                 else f"DC Software could not be reached ({err}); the DC delete is queued for retry.")))
        if outcome != "ok":
            DcLinkService._enqueue(db, i, "cancel-dc", "/api/integrations/oms/cancel-dc", body)
        try:
            # the pieces go back to the gate they left from; commits trip, dispatch, audit and outbox row together
            resp = VendorTripService.cancel(db, str(trip.id), f"Cancelled with DC #{dc_no}: {why}", current_user=user)
        except HTTPException:
            db.rollback()
            raise
        db.refresh(i)
        return i, resp

    @staticmethod
    def close_short(db: Session, intent_id: str, reason: str, user: Optional[User] = None) -> VendorDispatchIntent:
        """SCM closes the pieces that never came back (short or lost) as scrap so the trip can finish."""
        DcLinkService.require_enabled()
        if not is_scm(user):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Only SCM can close missing pieces.")
        why = (reason or "").strip()
        if len(why) < 3:
            raise _bad("A reason is required to close missing pieces.")
        i = DcLinkService.get(db, intent_id)
        trip = DcLinkService._trip(db, i)
        if i.status not in ("RECEIVED", "MRB_DONE") or trip is None or trip.status != "PARTIALLY_RECEIVED":
            raise _bad("There are no missing pieces to close for this dispatch.", status.HTTP_409_CONFLICT)
        missing = _remaining(trip)
        VendorTripService.record_return(db, str(trip.id), good_qty=0, scrap_qty=missing,
                                        remarks=f"Closed short by SCM: {why}", current_user=user)
        db.refresh(i)
        return i

    @staticmethod
    def approve(db: Session, intent_id: str, user: Optional[User] = None) -> VendorDispatchIntent:
        """SCM approves the returned work after MRB. DC Software then moves on to its next step."""
        DcLinkService.require_enabled()
        if not is_scm(user):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Only SCM can approve a vendor return.")
        i = DcLinkService.get(db, intent_id)
        if i.status != "MRB_DONE":
            raise _bad(f"This dispatch is {i.status.replace('_', ' ').lower()}; it can be approved once the MRB is done.", status.HTTP_409_CONFLICT)
        trip = DcLinkService._trip(db, i)
        if trip is not None and trip.status == "PARTIALLY_RECEIVED":
            raise _bad(f"{_remaining(trip)} pieces are still missing. Close them short first, then approve.", status.HTTP_409_CONFLICT)
        i.status = "APPROVED"
        i.approved_at = _now()
        i.approved_by = user.id
        i.approved_by_name = user.full_name
        wo = db.query(WorkOrder).filter(WorkOrder.id == i.work_order_id).first()
        db.add(AuditLog(user_id=user.id, user_name=user.full_name, action="VENDOR_RETURN_SCM_APPROVED", entity="WorkOrder",
                        entity_id=wo.wo_number if wo else "", new_value=f"Approved the work returned on DC #{i.dc_number}"))
        DcLinkService._enqueue(db, i, "scm-approval", "/api/integrations/oms/scm-approval", {
            "intent_id": str(i.id), "dc_number": i.dc_number, "approved_by": user.full_name, "approved_at": _iso(i.approved_at)})
        db.commit()
        DcLinkService.retry_outbound(db, i.id)
        db.refresh(i)
        return i

    @staticmethod
    def intent_for_trip(db: Session, trip_id: str) -> Optional[VendorDispatchIntent]:
        try:
            return db.query(VendorDispatchIntent).filter(VendorDispatchIntent.trip_id == trip_id).first()
        except Exception:
            db.rollback()
            return None

    @staticmethod
    def refuse_manual_change(db: Session, trip_id: str, what: str) -> None:
        """A trip that belongs to a DC Software dispatch is received (and cancelled) through that dispatch, never by hand,
        or the count could be entered twice."""
        try:
            i = db.query(VendorDispatchIntent).filter(VendorDispatchIntent.trip_id == trip_id).first()
        except Exception:
            db.rollback()
            return
        if i is not None and i.status != "CANCELLED":
            raise _bad(f"This trip belongs to a dispatch made through DC Software (DC #{i.dc_number or 'pending'}). "
                       f"It is {'received when Store counts it in DC Software' if what == 'receive' else 'cancelled by SCM or Admin from the dispatch (this removes the DC), and only while nothing has been received'}.",
                       status.HTTP_409_CONFLICT)

    @staticmethod
    def list(db: Session, status_filter: Optional[str] = None, limit: int = 200) -> List[Dict[str, Any]]:
        try:
            DcLinkService.retry_outbound(db)                 # whenever SCM looks, anything stuck gets another try
        except Exception:
            db.rollback()
        q = db.query(VendorDispatchIntent)
        sf = (status_filter or "").upper()
        if sf and sf != "ALL":
            if sf == "OPEN":
                q = q.filter(VendorDispatchIntent.status.in_(("PLANNED", "DC_CREATED", "AT_VENDOR", "SECURITY_IN", "RECEIVED", "MRB_DONE")))
            else:
                q = q.filter(VendorDispatchIntent.status == sf)
        rows = q.order_by(VendorDispatchIntent.planned_at.desc()).limit(limit).all()
        return [DcLinkService.to_dict(db, i) for i in rows]

    @staticmethod
    def to_dict(db: Session, i: VendorDispatchIntent) -> Dict[str, Any]:
        wo = db.query(WorkOrder).filter(WorkOrder.id == i.work_order_id).first()
        order = wo.order if wo is not None else None
        trip = DcLinkService._trip(db, i)
        unsent = db.query(DcOutboundEvent).filter(DcOutboundEvent.intent_id == i.id, DcOutboundEvent.status == "PENDING").all()
        return {
            "id": str(i.id), "wo_number": wo.wo_number if wo else None,
            "part_number": order.part.part_number if order is not None and order.part is not None else None,
            "stage": i.stage, "source_state": i.source_state, "qty": i.qty, "vendor_name": i.vendor_name,
            "process_name": i.process_name, "target_return_stage": i.target_return_stage, "remarks": i.remarks,
            "expected_return_date": _iso(i.expected_return_date), "status": i.status, "dc_number": i.dc_number,
            "dc_date": i.dc_date, "received_qty": i.received_qty or 0, "mrb_applicable": i.mrb_applicable,
            "reviewed_ok": i.reviewed_ok or 0, "reviewed_reject": i.reviewed_reject or 0, "reviewed_scrap": i.reviewed_scrap or 0,
            "missing_qty": _remaining(trip) if trip is not None and trip.status == "PARTIALLY_RECEIVED" else 0,
            "trip_status": trip.status if trip is not None else None,
            "cancellable_with_dc": bool(i.status in ("DC_CREATED", "AT_VENDOR") and (i.received_qty or 0) == 0
                                        and (i.attributed_qty or 0) == 0 and trip is not None and trip.status == "AT_VENDOR"
                                        and (trip.received_qty or 0) == 0 and (trip.scrap_qty or 0) == 0),
            "planned_by_name": i.planned_by_name, "planned_at": _iso(i.planned_at),
            "dc_notified_at": _iso(i.dc_notified_at), "dc_notify_error": i.dc_notify_error,
            "outbound_error": next((e.last_error for e in unsent if e.last_error), None), "outbound_pending": len(unsent),
            "dc_created_at": _iso(i.dc_created_at), "out_at": _iso(i.out_at), "security_in_at": _iso(i.security_in_at),
            "received_at": _iso(i.received_at), "mrb_done_at": _iso(i.mrb_done_at), "approved_at": _iso(i.approved_at),
            "approved_by_name": i.approved_by_name, "cancelled_at": _iso(i.cancelled_at), "cancel_reason": i.cancel_reason,
        }

    # ------------------------------------------------------------------------- inbound
    @staticmethod
    def _seen(db: Session, event_id: str) -> bool:
        return db.query(DcIntegrationEvent).filter(DcIntegrationEvent.event_id == event_id).first() is not None

    @staticmethod
    def _remember(db: Session, event_id: str, event_type: str, intent: VendorDispatchIntent) -> None:
        """Recorded BEFORE the change commits, so the event and its effect commit (or roll back) together."""
        db.add(DcIntegrationEvent(event_id=event_id, event_type=event_type, intent_id=intent.id))
        db.flush()

    @staticmethod
    def _intent_for(db: Session, intent_id: str, dc_number: Optional[str] = None) -> VendorDispatchIntent:
        i = None
        try:
            i = db.query(VendorDispatchIntent).filter(VendorDispatchIntent.id == intent_id).first()
        except Exception:
            db.rollback()
        if i is None and dc_number:
            i = db.query(VendorDispatchIntent).filter(VendorDispatchIntent.dc_number == dc_number).first()
        if i is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Planned dispatch not found.")
        return i

    @staticmethod
    def _reply(i: VendorDispatchIntent, duplicate: bool = False) -> Dict[str, Any]:
        out = {"ok": True, "intent_id": str(i.id), "status": i.status}
        if duplicate:
            out["duplicate"] = True
        return out

    @staticmethod
    def _adopt_dc(db: Session, i: VendorDispatchIntent, dc: str, vendor: Optional[str], process: Optional[str]) -> None:
        """Stores created the DC: the placeholder trip becomes the real one (vendor, DC number, process). Not committed here."""
        trip = DcLinkService._trip(db, i)
        if trip is None:
            return
        clash = db.query(VendorDispatch).filter(VendorDispatch.dc_number.ilike(dc), VendorDispatch.status != "CANCELLED",
                                                VendorDispatch.id != trip.id).first()
        if clash is not None:
            raise _bad(f"DC #{dc} is already recorded on another vendor trip. One DC is one trip.", status.HTTP_409_CONFLICT)
        trip.dc_number = dc
        if vendor:
            trip.vendor_name = vendor
        if process:
            trip.process_name = process

    @staticmethod
    def on_dc_created(db: Session, event_id: str, intent_id: str, dc_number: str, dc_id: Optional[str],
                      vendor_name: Optional[str] = None, process_name: Optional[str] = None,
                      dc_date: Optional[str] = None) -> Dict[str, Any]:
        DcLinkService.require_enabled()
        i = DcLinkService._intent_for(db, intent_id)
        if DcLinkService._seen(db, event_id):
            return DcLinkService._reply(i, True)
        dc = (dc_number or "").strip()
        if not dc:
            raise _bad("dc_number is required.")
        if i.status == "CANCELLED":
            raise _bad("This planned dispatch was cancelled in OMS.", status.HTTP_409_CONFLICT)
        if i.status != "PLANNED":
            if i.dc_number and i.dc_number.lower() == dc.lower():
                return DcLinkService._reply(i, True)         # same DC, already past this step
            raise _bad(f"This dispatch is already {i.status}; it cannot become DC #{dc}.", status.HTTP_409_CONFLICT)
        try:
            DcLinkService._adopt_dc(db, i, dc, (vendor_name or "").strip() or None, (process_name or "").strip() or None)
        except HTTPException:
            db.rollback()
            raise
        DcLinkService._remember(db, event_id, "wo-intent-fulfilled", i)
        i.status = "DC_CREATED"
        i.dc_number = dc
        i.dc_id = dc_id or None
        i.dc_date = (dc_date or "")[:40] or None
        i.vendor_name = (vendor_name or "").strip() or i.vendor_name
        i.process_name = (process_name or "").strip() or i.process_name
        i.dc_created_at = _now()
        i.dc_notify_error = None
        db.commit()
        return DcLinkService._reply(i)

    @staticmethod
    def on_dispatched(db: Session, event_id: str, intent_id: str, dc_number: str, dispatched_qty: int,
                      vendor_name: Optional[str], vehicle_number: Optional[str], dispatched_at: Optional[str]) -> Dict[str, Any]:
        """Security gate OUT. The trip is already open since Send, so this records the time and checks the piece count."""
        DcLinkService.require_enabled()
        i = DcLinkService._intent_for(db, intent_id)
        if DcLinkService._seen(db, event_id):
            return DcLinkService._reply(i, True)
        dc = (dc_number or "").strip()
        if not dc:
            raise _bad("dc_number is required.")
        if i.status in ("AT_VENDOR", "SECURITY_IN", "RECEIVED", "MRB_DONE", "APPROVED") and i.dc_number and i.dc_number.lower() == dc.lower():
            return DcLinkService._reply(i, True)
        if i.status not in ("PLANNED", "DC_CREATED"):
            raise _bad(f"This dispatch is {i.status}; it cannot be dispatched.", status.HTTP_409_CONFLICT)
        if i.dc_number and i.dc_number.lower() != dc.lower():
            raise _bad(f"This dispatch belongs to DC #{i.dc_number}, not DC #{dc}.", status.HTTP_409_CONFLICT)
        trip = DcLinkService._trip(db, i)
        if trip is None:
            raise _bad("The vendor trip for this dispatch is not open in OMS.", status.HTTP_409_CONFLICT)
        qty = int(dispatched_qty or 0)
        if qty <= 0:
            raise _bad("dispatched_qty must be more than zero.")
        if qty > trip.dispatched_qty:
            raise _bad(f"Security dispatched {qty} pcs, but only {trip.dispatched_qty} pcs were sent from the gate in OMS. "
                       f"Ask the gate to cancel and send again with the right quantity.", status.HTTP_409_CONFLICT)
        if qty < trip.dispatched_qty:
            # The vehicle really left with fewer pieces than the gate planned (a split load, a second DC for the rest). The
            # security record is what physically left, so the trip shrinks to it and the rest stay at the gate, free to be
            # sent again. Refusing here (the old 409) left the DC unable to ever send its return and close.
            if (trip.received_qty or 0) > 0 or (trip.scrap_qty or 0) > 0:
                raise _bad(f"Security dispatched {qty} pcs, but this trip already has returns recorded against "
                           f"{trip.dispatched_qty} pcs.", status.HTTP_409_CONFLICT)
            was = trip.dispatched_qty
            trip.dispatched_qty = qty
            i.qty = qty
            wo = db.query(WorkOrder).filter(WorkOrder.id == trip.work_order_id).first()
            db.add(AuditLog(user_name="DC Software", action="VENDOR_TRIP_QTY_REDUCED_BY_DC", entity="WorkOrder",
                            entity_id=wo.wo_number if wo else "", old_value=f"{was} pcs planned at the gate (DC #{dc})",
                            new_value=f"{qty} pcs left through security",
                            details=f"{was - qty} pcs stay at {trip.dispatch_stage}."))
            db.flush()
            if wo is not None:
                OMSIntegrationService.recompute_work_order(db, wo)
        try:
            if i.status == "PLANNED":                           # the dc-created message was lost: adopt the DC now
                DcLinkService._adopt_dc(db, i, dc, (vendor_name or "").strip() or None, None)
        except HTTPException:
            db.rollback()
            raise
        DcLinkService._remember(db, event_id, "vendor-trips", i)
        i.dc_number = dc
        i.status = "AT_VENDOR"
        i.out_at = _now()
        i.dc_notify_error = None
        if vehicle_number:
            trip.remarks = f"{trip.remarks or ''} | Vehicle {vehicle_number}".strip(" |")
        db.commit()
        return DcLinkService._reply(i)

    @staticmethod
    def on_security_return(db: Session, event_id: str, intent_id: str, dc_number: str, returned_qty: Optional[int],
                           returned_at: Optional[str]) -> Dict[str, Any]:
        """Security gate IN: the material is inside. Records the time only; nothing moves."""
        DcLinkService.require_enabled()
        i = DcLinkService._intent_for(db, intent_id, dc_number)
        if DcLinkService._seen(db, event_id):
            return DcLinkService._reply(i, True)
        if i.status in ("SECURITY_IN", "RECEIVED", "MRB_DONE", "APPROVED"):
            return DcLinkService._reply(i, True)
        if i.status != "AT_VENDOR":
            raise _bad(f"This dispatch is {i.status}; it cannot come back through the gate yet.", status.HTTP_409_CONFLICT)
        DcLinkService._remember(db, event_id, "security-return", i)
        i.status = "SECURITY_IN"
        i.security_in_at = _now()
        db.commit()
        return DcLinkService._reply(i)

    @staticmethod
    def _add_extra_pieces(db: Session, i: VendorDispatchIntent, trip: VendorDispatch, extra: int, dc_number: str) -> None:
        """Store counted more than was sent (the vendor made extra pieces). The extra pieces are added to the work order, the
        same way F1 excess production is: released quantity, the dispatch gate's entered pieces and every route target go up,
        and the trip now covers them, so the normal receive counts everything once. Nothing is committed here: the return that
        follows commits it, or refuses and keeps nothing. The order/PO quantity is not changed."""
        sent = int(trip.dispatched_qty or 0)
        if extra > sent:
            raise _bad(f"Store counted {extra} pieces more than the {sent} sent for DC #{dc_number}; that looks like a typing error. "
                       f"Check the count, or raise the work order quantity in Planning.", status.HTTP_409_CONFLICT)
        wo = db.query(WorkOrder).filter(WorkOrder.id == i.work_order_id).with_for_update().first()
        wip = db.query(StageWIP).filter(StageWIP.work_order_id == i.work_order_id, StageWIP.stage == trip.dispatch_stage).with_for_update().first()
        if wo is None or wip is None:
            raise _bad("The work order or its gate record was not found, so the extra pieces cannot be added.", status.HTTP_409_CONFLICT)
        before = int(wo.physical_wo_qty or 0)
        wo.physical_wo_qty = before + extra
        wo.excess_qty = int(getattr(wo, "excess_qty", 0) or 0) + extra
        for r in db.query(WORoute).filter(WORoute.work_order_id == wo.id).all():
            r.stage_target_qty = wo.physical_wo_qty
        wip.ent_qty = int(wip.ent_qty or 0) + extra
        if trip.source_state == UNPROCESSED:
            wip.inproc_qty = int(wip.inproc_qty or 0) + extra       # they come back to be counted as work done at the gate
        else:
            wip.ok_qty = int(wip.ok_qty or 0) + extra              # finished pieces: already produced, come back as stock
        trip.dispatched_qty = sent + extra
        i.qty = int(i.qty or 0) + extra
        db.add(AuditLog(
            user_id=None, user_name="DC Software (Store count)", action="VENDOR_EXTRA_PIECES", entity="WorkOrder", entity_id=wo.wo_number,
            old_value=f"Released {before} pcs; {sent} sent on DC #{dc_number}",
            new_value=f"Released {wo.physical_wo_qty} pcs (+{extra} extra from the vendor)",
            details=f"Store counted {sent + extra} pcs against {sent} sent; the extra {extra} pcs were added to the work order. Order/PO quantity unchanged."))

    @staticmethod
    def _closed_by_editor(db: Session, i: VendorDispatchIntent) -> bool:
        """True when the Data Editor (not a Store count) closed this dispatch's trip."""
        return db.query(DcOutboundEvent.id).filter(DcOutboundEvent.intent_id == i.id, DcOutboundEvent.event_type == EDITOR_RECEIPT).first() is not None

    @staticmethod
    def on_returned(db: Session, event_id: str, intent_id: str, dc_number: str, good_qty: int, rejected_qty: int,
                    scrap_qty: int, received_at: Optional[str], inward_dc_number: Optional[str]) -> Dict[str, Any]:
        """Store entry: the pieces it counted land at the gate chosen at Send, and the trip closes. SCM enters nothing."""
        DcLinkService.require_enabled()
        i = DcLinkService._intent_for(db, intent_id, dc_number)
        if DcLinkService._seen(db, event_id):
            return DcLinkService._reply(i, True)
        if i.status not in ("AT_VENDOR", "SECURITY_IN", "RECEIVED"):
            if DcLinkService._closed_by_editor(db, i):
                # The admin already closed this trip in the Data Editor: these pieces are in OMS once. Accept the DC's count,
                # change nothing (no double counting), so DC Software marks its message as delivered and stops retrying.
                DcLinkService._remember(db, event_id, "returns", i)
                db.commit()
                return {**DcLinkService._reply(i), "already_received_in_oms": True}
            raise _bad(f"This dispatch is {i.status}; nothing can be received yet.", status.HTTP_409_CONFLICT)
        trip = DcLinkService._trip(db, i)
        if trip is None:
            raise _bad("The vendor trip for this DC is not open in OMS.", status.HTTP_409_CONFLICT)
        good, scrap = int(good_qty or 0), int(scrap_qty or 0) + int(rejected_qty or 0)
        if good + scrap <= 0:
            raise _bad("The Store count must be more than zero.")
        svc = DcLinkService.service_user(db)
        extra = good + scrap - _remaining(trip) if trip.status in ("AT_VENDOR", "PARTIALLY_RECEIVED") else 0
        if extra > 0:
            DcLinkService._add_extra_pieces(db, i, trip, extra, dc_number)
        first = i.status != "RECEIVED"
        # Will these pieces make a new entry at the receive gate (so MRB can review them)? Pieces that left unprocessed do
        # (they come back to be worked or are moved on to a later gate). Completed pieces returning to the same gate do not.
        needs_entry = good > 0 and (trip.source_state == UNPROCESSED or i.target_return_stage != trip.dispatch_stage)
        DcLinkService._remember(db, event_id, "returns", i)
        if first:
            i.mrb_applicable = bool(needs_entry)
            i.mrb_baseline = json.dumps([str(m) for (m,) in db.query(MRBReview.id).filter(
                MRBReview.work_order_id == i.work_order_id, MRBReview.stage == i.target_return_stage).all()])
        i.status = "RECEIVED"
        i.received_qty = (i.received_qty or 0) + good
        i.received_at = i.received_at or _now()
        i.security_in_at = i.security_in_at or _now()
        try:
            # commits this change together with the return (pieces land at the chosen gate), or refuses and keeps nothing
            VendorTripService.record_return(
                db, str(trip.id), good_qty=good, scrap_qty=scrap, inward_dc=inward_dc_number,
                remarks=f"Counted by Store in DC Software, DC #{i.dc_number}", current_user=svc,
                destination_stage=i.target_return_stage)
        except HTTPException as ex:
            db.rollback()
            if ex.status_code == status.HTTP_400_BAD_REQUEST:      # an impossible count for this trip is a conflict, not a bad request
                raise _bad(str(ex.detail), status.HTTP_409_CONFLICT)
            raise
        db.refresh(i)
        if not i.mrb_applicable:
            DcLinkService._finish_review(db, i, applicable=False)       # nothing to review: SCM can approve at once
        else:
            DcLinkService.refresh_reviews(db, i)                         # entries made already are not counted (baseline)
        db.refresh(i)
        return DcLinkService._reply(i)

    # --------------------------------------------------------------------------- MRB
    @staticmethod
    def _mrb_split(m: MRBReview) -> tuple:
        """(ok, rejection, scrap) of one decided MRB ticket."""
        if m.status == "REJECTED":
            return 0, int(m.reported_ok_qty or 0) + int(m.reported_reject_qty or 0), 0
        ok = m.verified_ok_qty if m.verified_ok_qty is not None else (m.reported_ok_qty or 0)
        rej = m.verified_reject_qty if m.verified_reject_qty is not None else (m.reported_reject_qty or 0)
        if "SCRAP" in (m.disposition or "").upper():
            return int(ok), 0, int(rej)
        return int(ok), int(rej), 0

    @staticmethod
    def _is_system_ticket(db: Session, m: MRBReview) -> bool:
        if (m.reviewed_by_name or "").startswith("System ("):
            return True
        if m.production_update_id:
            pu = db.query(ProductionUpdate).filter(ProductionUpdate.id == m.production_update_id).first()
            if pu is not None and (pu.production_type or "").upper() == "VENDOR":
                return True
        return False

    @staticmethod
    def refresh_reviews(db: Session, i: VendorDispatchIntent) -> None:
        """Claim the gate entries (MRB tickets) that cover the received pieces, add their decisions, and when every
        received piece is reviewed send the result to DC Software. Safe to run any number of times."""
        if i.status != "RECEIVED" or not i.mrb_applicable:
            return
        baseline = set(json.loads(i.mrb_baseline or "[]"))
        claimed = {str(r.mrb_id) for r in db.query(DcIntentReview).all()}
        if (i.attributed_qty or 0) < (i.received_qty or 0):
            cands = db.query(MRBReview).filter(MRBReview.work_order_id == i.work_order_id, MRBReview.stage == i.target_return_stage) \
                .order_by(MRBReview.created_at.asc(), MRBReview.mrb_number.asc()).all()
            for m in cands:
                if str(m.id) in baseline or str(m.id) in claimed or DcLinkService._is_system_ticket(db, m):
                    continue
                room = (i.received_qty or 0) - (i.attributed_qty or 0)
                if room <= 0:
                    break
                reported = int(m.reported_ok_qty or 0) + int(m.reported_reject_qty or 0)
                take = min(reported, room)
                if take <= 0:
                    continue
                db.add(DcIntentReview(intent_id=i.id, mrb_id=m.id, qty=take))
                i.attributed_qty = (i.attributed_qty or 0) + take
                claimed.add(str(m.id))
            db.flush()
        links = db.query(DcIntentReview).filter(DcIntentReview.intent_id == i.id).all()
        for link in links:
            if link.applied:
                continue
            m = db.query(MRBReview).filter(MRBReview.id == link.mrb_id).first()
            if m is None or m.status not in FINAL_MRB:
                continue
            ok, rej, scrap = DcLinkService._mrb_split(m)
            i.reviewed_ok = (i.reviewed_ok or 0) + ok
            i.reviewed_reject = (i.reviewed_reject or 0) + rej
            i.reviewed_scrap = (i.reviewed_scrap or 0) + scrap
            link.applied = True
        db.flush()
        all_done = bool(links) and all(l.applied for l in links)
        if (i.attributed_qty or 0) >= (i.received_qty or 0) > 0 and all_done:
            DcLinkService._finish_review(db, i, applicable=True)
        else:
            db.commit()

    @staticmethod
    def _finish_review(db: Session, i: VendorDispatchIntent, applicable: bool) -> None:
        """Every received piece has its answer: tell DC Software (Quality fills itself) and wait for SCM's approval."""
        good, rej, scrap = i.reviewed_ok or 0, i.reviewed_reject or 0, i.reviewed_scrap or 0
        if applicable:
            diff = (i.received_qty or 0) - (good + rej + scrap)        # DC needs good + rejected + scrap = Store count
            if diff > 0:
                scrap += diff
            elif diff < 0:
                good = max(good + diff, 0)
        i.status = "MRB_DONE"
        i.mrb_done_at = _now()
        DcLinkService._enqueue(db, i, "mrb-result", "/api/integrations/oms/mrb-result", {
            "intent_id": str(i.id), "dc_number": i.dc_number, "applicable": bool(applicable),
            "good_qty": good if applicable else 0, "rejected_qty": rej if applicable else 0,
            "scrap_qty": scrap if applicable else 0, "reviewed_at": _iso(i.mrb_done_at)})
        db.commit()
        DcLinkService.retry_outbound(db, i.id)

    @staticmethod
    def process_mrb_changes(db: Session, mrb_ids) -> None:
        """Called after MRB tickets were created or decided: re-check the dispatches waiting on those gates."""
        rows = db.query(MRBReview.work_order_id, MRBReview.stage).filter(MRBReview.id.in_(list(mrb_ids))).all()
        for wo_id, stage in set(rows):
            for i in db.query(VendorDispatchIntent).filter(
                    VendorDispatchIntent.work_order_id == wo_id, VendorDispatchIntent.target_return_stage == stage,
                    VendorDispatchIntent.status == "RECEIVED").order_by(VendorDispatchIntent.received_at.asc()).all():
                DcLinkService.refresh_reviews(db, i)


# ------------------------------------------------------------------------------------------- MRB listener
# Notice MRB tickets being created or decided without touching the MRB / production code: collect the ticket ids while
# the session flushes, and look at them only after the commit, on a session of their own. Nothing here can break or delay
# the MRB decision, and a missed run is repaired by the next refresh.
@event.listens_for(Session, "after_flush")
def _dc_collect_mrb(session, flush_context):
    try:
        if not settings.DC_INTEGRATION_ENABLED or session.info.get("dc_link_skip"):
            return
        ids = session.info.setdefault("dc_mrb_ids", set())
        for obj in list(session.new) + list(session.dirty):
            if isinstance(obj, MRBReview) and obj.id is not None:
                ids.add(obj.id)
    except Exception:
        pass


@event.listens_for(Session, "after_rollback")
def _dc_forget_mrb(session):
    session.info.pop("dc_mrb_ids", None)


@event.listens_for(Session, "after_commit")
def _dc_after_commit(session):
    ids = session.info.pop("dc_mrb_ids", None)
    if not ids or session.info.get("dc_link_skip"):
        return
    try:
        with Session(bind=session.get_bind()) as s2:
            s2.info["dc_link_skip"] = True
            DcLinkService.process_mrb_changes(s2, ids)
    except Exception:
        pass
