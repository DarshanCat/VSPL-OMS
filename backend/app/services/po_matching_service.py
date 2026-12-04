from typing import List, Optional
from fastapi import HTTPException, status
from sqlalchemy import func
from sqlalchemy.orm import Session
from app.models.order import Order, Customer, Part, OrderStatus
from app.models.master_data import POLine, POMaster, POScheduleMatch, ScheduleMaster, ScheduleStatus, POStatus
from app.models.audit import AuditLog
from app.models.user import User
from app.schemas.master_data import (
    MatchCandidate, DuplicateCheckResult, MatchConfirmRequest, MatchConfirmResponse, POLineMatchStatus
)


def _audit(db: Session, actor: Optional[User], action: str, entity_id: str, details: str = "") -> None:
    db.add(AuditLog(
        user_id=actor.id if actor else None,
        user_name=actor.full_name if actor else "System",
        action=action,
        entity="Order",
        entity_id=entity_id,
        details=details,
    ))


def _quantity_match(schedule_qty: int, po_qty: int) -> tuple[str, Optional[str]]:
    if schedule_qty == po_qty:
        return "EXACT", None
    if po_qty < schedule_qty:
        diff = schedule_qty - po_qty
        return "PO_BELOW_SCHEDULE", f"Quantity mismatch: PO is {diff} below schedule"
    diff = po_qty - schedule_qty
    return "PO_ABOVE_SCHEDULE", f"Quantity mismatch: PO is {diff} above schedule"


def _awaiting_schedules_for(db: Session, customer_id, part_id) -> List[ScheduleMaster]:
    """Schedule-based demand not yet matched to a PO, for this exact customer+part --
    never a different part or customer, even if quantities happen to coincide."""
    return (
        db.query(ScheduleMaster)
        .filter(
            ScheduleMaster.customer_id == customer_id,
            ScheduleMaster.part_id == part_id,
            ScheduleMaster.po_status.in_([ScheduleStatus.SCHEDULED, ScheduleStatus.AWAITING_PO]),
        )
        .order_by(ScheduleMaster.created_at.asc())
        .all()
    )


def _active_orders(schedule: ScheduleMaster) -> list:
    return [o for o in schedule.orders if getattr(o, "status", None) != OrderStatus.REJECT]


def schedule_remaining_qty(schedule: ScheduleMaster) -> int:
    """Quantity of this schedule still waiting for a PO: the scheduled quantity less
    whatever active OARs have already been linked to a PO line."""
    matched = sum((o.po_qty or 0) for o in _active_orders(schedule) if o.po_line_id is not None)
    return max((schedule.scheduled_qty or 0) - matched, 0)


def po_line_used_by_orders(db: Session, po_line: POLine) -> int:
    """PO line quantity used by active OARs (raised from the line, or linked to it by a match)."""
    return sum(
        (o.po_qty or 0) for o in db.query(Order).filter(Order.po_line_id == po_line.id).all()
        if getattr(o, "status", None) != OrderStatus.REJECT
    )


def po_line_matched_to_schedules(db: Session, po_line: POLine) -> int:
    """PO line quantity matched to schedules that had no OAR to link (cancelled schedules release it)."""
    total = (
        db.query(func.coalesce(func.sum(POScheduleMatch.matched_qty), 0))
        .join(ScheduleMaster, ScheduleMaster.id == POScheduleMatch.schedule_id)
        .filter(POScheduleMatch.po_line_id == po_line.id, ScheduleMaster.po_status != ScheduleStatus.CANCELLED)
        .scalar()
    )
    return int(total or 0)


def po_line_available_qty(db: Session, po_line: POLine) -> int:
    """PO line quantity the MATCHER may still use: what is left after the OARs that use the line and after quantity
    already matched to schedules without an OAR -- so one PO line can never be matched twice. (The PO Master and order
    intake screens keep their own, OAR-only figure: raising the OAR for matched demand must stay possible.)"""
    used = po_line_used_by_orders(db, po_line) + po_line_matched_to_schedules(db, po_line)
    return max((po_line.po_qty or 0) - used, 0)


def _partial_message(match_type: str, remaining: int, available: int) -> Optional[str]:
    if match_type == "EXACT":
        return None
    if match_type == "PO_BELOW_SCHEDULE":
        return (f"Quantity mismatch: PO covers {available} of {remaining} -- {remaining - available} will stay "
                f"awaiting a PO (the OAR is split)")
    return (f"Quantity mismatch: PO has {available - remaining} more than the {remaining} awaiting a PO -- "
            f"the extra stays available on the PO line")


class POMatchingService:
    @staticmethod
    def check_duplicate(db: Session, customer_code: str, part_number: str) -> DuplicateCheckResult:
        """Called before creating a brand-new PO-based OAR: is there already a
        schedule-based OAR for this exact customer+part that should be matched
        instead of creating a second, duplicate OAR?"""
        customer = db.query(Customer).filter(Customer.customer_code == customer_code.strip().upper()).first()
        part = db.query(Part).filter(Part.part_number == part_number.strip().upper()).first()
        if not customer or not part:
            return DuplicateCheckResult(has_candidate=False, candidates=[])

        schedules = _awaiting_schedules_for(db, customer.id, part.id)
        if not schedules:
            return DuplicateCheckResult(has_candidate=False, candidates=[])

        candidates = []
        for s in schedules:
            active_orders = [o for o in s.orders if getattr(o, "status", None) != OrderStatus.REJECT]
            linked = active_orders[0] if active_orders else None
            candidates.append(MatchCandidate(
                schedule_id=str(s.id), schedule_number=s.schedule_number, part_number=part.part_number,
                scheduled_qty=s.scheduled_qty, required_date=s.required_date,
                oar_number=linked.oar_number if linked else None,
                quantity_match="EXACT", mismatch_message=None,  # unknown until a PO qty is compared
            ))
        return DuplicateCheckResult(
            has_candidate=True, candidates=candidates,
            message="Existing schedule-based OAR found. Match this PO instead of creating a new OAR.",
        )

    @staticmethod
    def get_match_candidates(db: Session, po_line_id: str) -> List[MatchCandidate]:
        po_line = db.query(POLine).filter(POLine.id == po_line_id).first()
        if not po_line:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="PO line not found.")
        po = po_line.po

        available = po_line_available_qty(db, po_line)
        if available <= 0 or po.status in (POStatus.CLOSED, POStatus.CANCELLED):
            # A PO line that already has its OAR(s) (or is already matched) must not be offered to a schedule.
            return []
        schedules = _awaiting_schedules_for(db, po.customer_id, po_line.part_id)
        candidates = []
        for s in schedules:
            remaining = schedule_remaining_qty(s)
            if remaining <= 0:
                continue
            match_type, _ = _quantity_match(remaining, available)
            message = _partial_message(match_type, remaining, available)
            linked = next(iter(_active_orders(s)), None)
            candidates.append(MatchCandidate(
                schedule_id=str(s.id), schedule_number=s.schedule_number, part_number=po_line.part.part_number,
                scheduled_qty=s.scheduled_qty, required_date=s.required_date,
                oar_number=linked.oar_number if linked else None,
                quantity_match=match_type, mismatch_message=message,
                remaining_qty=remaining, po_line_available_qty=available,
                match_qty=min(remaining, available),
            ))
        return candidates

    @staticmethod
    def get_line_status(db: Session, po_line_id: str) -> POLineMatchStatus:
        po_line = db.query(POLine).filter(POLine.id == po_line_id).first()
        if not po_line:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="PO line not found.")
        po = po_line.po
        used = po_line_used_by_orders(db, po_line)
        matched = po_line_matched_to_schedules(db, po_line)
        available = max((po_line.po_qty or 0) - used - matched, 0)
        reason = None
        if po.status in (POStatus.CLOSED, POStatus.CANCELLED):
            reason = f"PO '{po.po_number}' is {po.status.value}; it cannot be matched."
        elif available <= 0:
            reason = (f"This PO line is already fully used ({used} pcs by OARs"
                      + (f", {matched} pcs matched to schedules" if matched else "")
                      + "), so it cannot be matched to a schedule. Only unused PO quantity can be matched.")
        return POLineMatchStatus(
            po_line_id=str(po_line.id), po_number=po.po_number, part_number=po_line.part.part_number,
            po_qty=po_line.po_qty or 0, used_by_orders=used, matched_to_schedules=matched,
            available_for_matching=available, can_match=reason is None, reason=reason,
        )

    @staticmethod
    def confirm_match(db: Session, req: MatchConfirmRequest, current_user: Optional[User] = None) -> MatchConfirmResponse:
        po_line = db.query(POLine).filter(POLine.id == req.po_line_id).with_for_update().first()
        if not po_line:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="PO line not found.")
        schedule = db.query(ScheduleMaster).filter(ScheduleMaster.id == req.schedule_id).with_for_update().first()
        if not schedule:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Schedule not found.")

        if schedule.po_status not in (ScheduleStatus.SCHEDULED, ScheduleStatus.AWAITING_PO):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Schedule '{schedule.schedule_number}' is already '{schedule.po_status.value}' and cannot be matched again.")

        po = po_line.po
        if po.status in (POStatus.CLOSED, POStatus.CANCELLED):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Cannot match schedule to PO '{po.po_number}' because it is in '{po.status.value}' status.",
            )
        if po.customer_id != schedule.customer_id:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="PO and schedule belong to different customers -- cannot match.")
        if po_line.part_id != schedule.part_id:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="PO line and schedule are for different parts -- cannot match.")

        remaining = schedule_remaining_qty(schedule)
        available = po_line_available_qty(db, po_line)
        if remaining <= 0:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Schedule '{schedule.schedule_number}' has no quantity left awaiting a PO.")
        if available <= 0:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"PO '{po.po_number}' line has no unused quantity left -- it is already fully used by orders or matched to other schedules.")

        match_type, _ = _quantity_match(remaining, available)
        mismatch_message = _partial_message(match_type, remaining, available)
        if match_type != "EXACT" and not req.acknowledge_mismatch:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=mismatch_message + " -- planner must explicitly acknowledge the mismatch to proceed.",
            )

        match_qty = req.match_qty if req.match_qty is not None else min(remaining, available)
        if match_qty <= 0 or match_qty > min(remaining, available):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Match quantity must be between 1 and {min(remaining, available)} (schedule waiting {remaining}, PO line unused {available}).",
            )

        from app.services.work_order_service import get_order_allocated_wo_qty
        unmatched = sorted(
            (o for o in _active_orders(schedule) if o.po_line_id is None),
            key=lambda o: (o.created_at is None, o.created_at),
        )
        left = match_qty
        linked_orders, remainder_orders = [], []
        for order in unmatched:
            if left <= 0:
                break
            take = min(order.po_qty or 0, left)
            if take <= 0:
                continue
            if take < order.po_qty:
                planned = get_order_allocated_wo_qty(db, order)
                if planned > take:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=(f"Cannot split OAR '{order.oar_number}': {planned} pcs are already planned in Work Orders, "
                                f"more than the {take} pcs this PO covers. Reduce or delete the Work Orders first, or wait for the rest of the PO."),
                    )
                remainder_orders.append(POMatchingService._split_remainder(db, order, order.po_qty - take))
                order.po_qty = take
            order.po_line_id = po_line.id
            order.customer_po = po.po_number
            order.oar_po_status = "po_matched"
            linked_orders.append(order)
            left -= take

        if left > 0:
            # Demand with no OAR yet: nothing to link, so take it off the schedule so it is not matched twice, and
            # earmark the same quantity on the PO line so the PO line cannot be matched to another schedule as well.
            old_qty = schedule.scheduled_qty
            schedule.scheduled_qty = max(old_qty - left, 0)
            if old_qty:
                schedule.total_value = round((schedule.total_value or 0.0) * schedule.scheduled_qty / old_qty, 2)
            db.add(POScheduleMatch(
                po_line_id=po_line.id, schedule_id=schedule.id, matched_qty=left,
                created_by_name=current_user.full_name if current_user else "System",
            ))

        new_remaining = remaining - match_qty
        schedule.po_status = ScheduleStatus.MATCHED if new_remaining <= 0 else ScheduleStatus.AWAITING_PO

        oar_label = ", ".join(o.oar_number for o in linked_orders if o.oar_number) or schedule.schedule_number
        new_oar = ", ".join(o.oar_number for o in remainder_orders if o.oar_number) or None
        first_audit_id = str(linked_orders[0].id) if linked_orders else str(schedule.id)
        _audit(
            db, current_user, "PO_SCHEDULE_MATCHED", first_audit_id,
            details=(f"schedule={schedule.schedule_number}, po={po.po_number}, po_line={po_line.id}, match={match_type}, "
                     f"matched_qty={match_qty}, schedule_remaining_before={remaining}, schedule_remaining_after={new_remaining}, "
                     f"po_line_unused_before={available}, linked_oars={oar_label}, new_remainder_oar={new_oar or '-'}"),
        )
        db.commit()
        for order in linked_orders + remainder_orders:
            db.refresh(order)

        if new_remaining > 0:
            tail = f" {new_remaining} pcs of the schedule are still awaiting a PO" + (f" (new OAR {new_oar})." if new_oar else ".")
        else:
            tail = ""
        return MatchConfirmResponse(
            success=True, oar_number=oar_label, schedule_number=schedule.schedule_number,
            po_number=po.po_number, quantity_match=match_type,
            message=(f"Matched {match_qty} pcs of schedule '{schedule.schedule_number}' to PO '{po.po_number}'." + tail),
            matched_qty=match_qty, remaining_qty=new_remaining, new_oar_number=new_oar,
        )

    @staticmethod
    def _split_remainder(db: Session, order: Order, qty: int) -> Order:
        """New schedule-based OAR for the part of a schedule OAR that the PO does not cover."""
        from app.services.oms_integration_service import next_oar_sequence
        rem = Order(
            oar_number=next_oar_sequence(db),
            customer_id=order.customer_id, part_id=order.part_id,
            customer_po=order.customer_po, po_qty=qty,
            max_batch_size=order.max_batch_size, delivery_date=order.delivery_date,
            commitment_date=order.commitment_date, order_type=order.order_type,
            customer_part_number=order.customer_part_number, fulfilled_from_stock_qty=0,
            status=order.status, source_type="schedule", po_line_id=None,
            schedule_id=order.schedule_id, oar_po_status="awaiting_po",
        )
        db.add(rem)
        db.flush()
        return rem
