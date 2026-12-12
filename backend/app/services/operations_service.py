import json
import math
import uuid
from datetime import datetime, date
from typing import List, Optional, Any, Dict
from fastapi import HTTPException, status
from sqlalchemy import or_, func
from sqlalchemy.orm import Session
from app.models.order import Order, Customer, Part, OrderStatus
from app.models.master_data import POLine, ScheduleMaster, ScheduleStatus, POStatus, POMaster
from app.models.work_order import WorkOrder, WORoute, WOStatus, WorkOrderOARAllocation
from app.models.production_movement import StageWIP
from app.models.conversion import Conversion
from app.models.nc import NCRecord, next_nc_number
from app.models.audit import AuditLog
from app.models.user import User
from app.schemas.operations import (
    OrderIntakeCreate, OrderIntakeResponse,
    WOReleaseCreate, WOReleaseResponse,
    WOEditRequest, WOEditResponse,
    ConversionCreate, ConversionResponse,
    NCRecordCreate, NCRecordUpdate, NCRecordOut,
    EngineeringReleaseResponse, ManufacturingReleaseResponse,
    ReleaseEvidenceCreate,
    WorkOrderCreatePayload, MergedWorkOrderCreatePayload, WorkOrderCreateResponse,
    NextSequencesResponse, MovableWorkOrderItem,
    OARUpdate
)
from app.schemas.work_order import OARListItem
from app.services.oms_integration_service import (
    OMSIntegrationService,
    calculate_stage_targets,
    parse_route,
    match_route_stage,
    DEFAULT_YIELDS,
    next_oar_sequence,
    next_wo_sequence,
    extract_wo_number,
    _normalize_oar_code,
    _normalize_wo_code
)
from app.services.conversion_mapping_service import ConversionMappingService
from app.services.stage_plan_service import compute_stage_plan
from app.services.stage_plan_service import apply_stage_plan
from app.services.setup_planning_service import SetupPlanningService

def validate_document_url(url: Optional[str]) -> Optional[str]:
    if not url:
        return None
    cleaned = url.strip()
    if not cleaned:
        return None
    if not cleaned.lower().startswith("https://"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Document URL must be a valid secure HTTPS URL starting with 'https://'."
        )
    return cleaned


def _production_started_reason(db: Session, wo: WorkOrder) -> Optional[str]:
    """Why this WO counts as 'in production' (so it must not be re-released), or None.

    Any recorded shop-floor fact counts: a production entry, a stage movement, an NC
    raised against it, packing, or a dispatch -- or a terminal status. Same "has
    production started" facts update_work_order uses, plus NC/packing/dispatch."""
    from app.models.production import ProductionUpdate
    from app.models.production_movement import ProductionMovement
    from app.models.packing import PackingTransaction
    from app.models.dispatch import Dispatch

    status_value = getattr(wo.status, "value", wo.status)
    if status_value in (WOStatus.DISPATCHED.value, WOStatus.CLOSED.value):
        return f"it is already {status_value}"
    checks = (
        (ProductionUpdate, "production has been recorded"),
        (ProductionMovement, "material has been moved between stages"),
        (NCRecord, "rejections have been recorded"),
        (PackingTransaction, "it has been packed"),
        (Dispatch, "it has been dispatched"),
    )
    for model, reason in checks:
        if db.query(model.id).filter(model.work_order_id == wo.id).first() is not None:
            return reason
    return None

class OperationsService:
    @staticmethod
    def edit_work_order(db: Session, wo_number: str, req: WOEditRequest, current_user: Optional[User] = None) -> WOEditResponse:
        """PPC edit of a Work Order, limited by how far it has progressed so the plant
        balance (released = WIP + dispatched + scrap) can never be broken:

        - Dispatched / closed: nothing can change.
        - No shop-floor activity yet: quantity and route may change (the WO is rebuilt
          exactly like a release), and stage plan dates may change.
        - Production started: quantity is locked. The route may only change AFTER the
          furthest stage material has reached (add/remove/reorder pending stages); stage
          plan dates may change.
        Every edit is audit-logged with the reason."""
        wo = db.query(WorkOrder).filter(WorkOrder.wo_number == wo_number.strip()).with_for_update().first()
        if not wo:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Work Order '{wo_number}' not found.")

        status_value = getattr(wo.status, "value", wo.status)
        if status_value in (WOStatus.DISPATCHED.value, WOStatus.CLOSED.value):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Work Order '{wo.wo_number}' is {status_value} and can no longer be edited.",
            )

        if req.physical_wo_qty is None and req.route_stages is None and not req.stage_plan:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Nothing to change.")

        started_reason = _production_started_reason(db, wo)
        changes: List[str] = []

        routes = db.query(WORoute).filter(WORoute.work_order_id == wo.id).order_by(WORoute.sequence).all()
        current_route = [r.stage for r in routes]
        new_route = None
        if req.route_stages is not None:
            new_route = [s.strip().upper() for s in req.route_stages if s and s.strip()]
            new_route = [s for s in new_route if s != "DISPATCH"] + ["DISPATCH"]
            if len(set(new_route)) != len(new_route):
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="A stage cannot appear twice in the route.")
            if new_route == [s.upper() for s in current_route]:
                new_route = None

        qty_changed = req.physical_wo_qty is not None and req.physical_wo_qty != wo.physical_wo_qty

        if (qty_changed or new_route is not None) and not started_reason:
            # Nothing has happened on the floor yet: rebuild exactly like a release.
            before = f"Qty {wo.physical_wo_qty}, Route {' -> '.join(current_route) or '-'}"
            OperationsService.release_work_order(
                db,
                WOReleaseCreate(
                    wo_number=wo.wo_number,
                    physical_wo_qty=req.physical_wo_qty or wo.physical_wo_qty,
                    route_stages=new_route or current_route or ["F1", "DISPATCH"],
                    remarks=f"WO edit: {req.reason}",
                ),
                current_user=current_user,
            )
            wo = db.query(WorkOrder).filter(WorkOrder.id == wo.id).with_for_update().first()
            routes = db.query(WORoute).filter(WORoute.work_order_id == wo.id).order_by(WORoute.sequence).all()
            changes.append(f"{before} -> Qty {wo.physical_wo_qty}, Route {' -> '.join(r.stage for r in routes)}")
        else:
            if qty_changed:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Quantity is locked: {started_reason}. Use a conversion or NC disposition to adjust quantities.",
                )
            if new_route is not None:
                reached = -1
                wip_stages = {
                    (w.stage or "").strip().upper()
                    for w in db.query(StageWIP).filter(StageWIP.work_order_id == wo.id).all()
                    if (w.ent_qty or 0) > 0 or (w.available_wip or 0) > 0
                }
                for idx, r in enumerate(routes):
                    if (r.cumulative_ent_qty or 0) > 0 or (r.stage or "").strip().upper() in wip_stages:
                        reached = idx
                locked = [r.stage.upper() for r in routes[: reached + 1]]
                if new_route[: len(locked)] != locked:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=(
                            f"Stages already reached cannot change. The route must start with "
                            f"{' -> '.join(locked)}; only the stages after it can be edited."
                        ),
                    )
                tail = new_route[len(locked):]
                if not tail:
                    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="The route must end with DISPATCH.")
                for r in routes[reached + 1:]:
                    db.delete(r)
                db.flush()
                targets = calculate_stage_targets(wo.physical_wo_qty, route=new_route)
                plan = compute_stage_plan(
                    new_route,
                    delivery_date=wo.order.delivery_date if wo.order else None,
                    start_date=date.today(),
                )
                for offset, stg in enumerate(tail, start=len(locked) + 1):
                    db.add(WORoute(
                        work_order_id=wo.id,
                        stage=stg,
                        sequence=offset,
                        stage_target_qty=targets.get(stg, wo.physical_wo_qty),
                        cumulative_ent_qty=0,
                        cumulative_inproc_qty=0,
                        stage_status="Pending",
                        planned_start=plan[stg][0],
                        planned_end=plan[stg][1],
                        plan_source="RELEASE",
                        plan_updated_at=datetime.now(),
                    ))
                wo.plan_version = (wo.plan_version or 0) + 1   # the plan changed: an older Excel plan is stale
                db.flush()
                changes.append(f"Route {' -> '.join(current_route)} -> {' -> '.join(new_route)}")
                OMSIntegrationService.recompute_work_order(db, wo)
                routes = db.query(WORoute).filter(WORoute.work_order_id == wo.id).order_by(WORoute.sequence).all()

        if req.stage_plan:
            by_stage = {r.stage.strip().upper(): r for r in routes}
            for item in req.stage_plan:
                row = by_stage.get(item.stage.strip().upper())
                if row is None:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"Stage '{item.stage}' is not on this Work Order's route.",
                    )
                start = item.planned_start if item.planned_start is not None else row.planned_start
                end = item.planned_end if item.planned_end is not None else row.planned_end
                if start and end and start > end:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"Stage '{row.stage}': planned start cannot be after planned end.",
                    )
                if (start, end) != (row.planned_start, row.planned_end):
                    changes.append(f"{row.stage} plan {row.planned_start}..{row.planned_end} -> {start}..{end}")
                    row.planned_start, row.planned_end = start, end
                    row.plan_source = "MANUAL"
                    row.plan_updated_at = datetime.now()
                    wo.plan_version = (wo.plan_version or 0) + 1   # an older Excel plan is now stale

        if changes:
            db.add(AuditLog(
                user_id=current_user.id if current_user else None,
                user_name=current_user.full_name if current_user else "Planner",
                action="WO_EDITED",
                entity="WorkOrder",
                entity_id=wo.wo_number,
                new_value="; ".join(changes)[:2000],
                details=req.reason,
            ))
        db.commit()
        db.refresh(wo)
        routes = db.query(WORoute).filter(WORoute.work_order_id == wo.id).order_by(WORoute.sequence).all()
        return WOEditResponse(
            wo_number=wo.wo_number,
            physical_wo_qty=wo.physical_wo_qty,
            route_stages=[r.stage for r in routes],
            stage_plans={
                r.stage: {
                    "planned_start": r.planned_start.isoformat() if r.planned_start else None,
                    "planned_end": r.planned_end.isoformat() if r.planned_end else None,
                }
                for r in routes
            },
            changes=changes,
            message=f"Work Order '{wo.wo_number}' updated." if changes else "No changes were needed.",
        )

    @staticmethod
    def create_order_intake(db: Session, req: OrderIntakeCreate, current_user: Optional[User] = None) -> OrderIntakeResponse:
        # 0. Validate an explicit WO quantity split up front (fail fast, before any
        # Customer/Part/Order row is created) -- reject under-allocation,
        # over-allocation, and zero/negative per-WO quantities. Never silently drop or
        # adjust quantity.
        if req.wo_quantities is not None:
            if len(req.wo_quantities) == 0:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="wo_quantities was provided but is empty. Provide at least one WO quantity, or omit the field entirely to use automatic batch-size splitting."
                )
            if any(q <= 0 for q in req.wo_quantities):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Every WO quantity must be greater than zero."
                )
            allocated = sum(req.wo_quantities)
            if allocated != req.po_quantity:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        f"WO quantity allocation ({allocated}) does not match the OAR quantity "
                        f"({req.po_quantity}). Allocated must exactly equal the order quantity -- "
                        f"{'reduce' if allocated > req.po_quantity else 'increase'} the allocation by "
                        f"{abs(allocated - req.po_quantity)}."
                    )
                )

        # 1. Customer
        customer = db.query(Customer).filter(Customer.customer_code == req.customer_code.strip().upper()).first()
        if not customer:
            customer = Customer(
                customer_code=req.customer_code.strip().upper(),
                name=req.customer_name.strip()
            )
            db.add(customer)
            db.flush()

        # 2. Part
        part = db.query(Part).filter(Part.part_number == req.part_number.strip().upper()).first()
        if not part:
            part = Part(
                part_number=req.part_number.strip().upper(),
                grade=req.grade or "Standard",
                description=req.part_description or f"Bronze Cast Component {req.part_number}"
            )
            db.add(part)
            db.flush()

        # 2b. Demand-source linkage (PO Master line / Schedule Master) -- optional;
        # every existing caller omits these and gets exactly the prior behavior.
        source_type = (req.source_type or "po").strip().lower()
        po_line = None
        schedule = None
        oar_po_status = None

        if req.po_line_id:
            po_line = db.query(POLine).filter(POLine.id == req.po_line_id).with_for_update().first()
            if not po_line:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"PO line '{req.po_line_id}' not found.")
            if po_line.po.status in (POStatus.CLOSED, POStatus.CANCELLED):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Cannot raise OAR against PO '{po_line.po.po_number}' because it is in '{po_line.po.status.value}' status.",
                )
            allocated = sum(o.po_qty for o in po_line.orders)
            available = max(po_line.po_qty - allocated, 0)
            if po_line.po_qty == 0 and allocated == 0:
                # Open/placeholder PO line with 0 qty: adopt the OAR quantity
                po_line.po_qty = req.po_quantity
                po_line.line_total = round(req.po_quantity * (po_line.unit_price or 0.0), 2)
                available = req.po_quantity
            elif req.po_quantity > available:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"OAR quantity ({req.po_quantity}) exceeds the available unallocated PO quantity ({available}) on this PO line.",
                )
        elif source_type == "po" and req.customer_po:
            # Auto-resolve matching open PO line for this customer, PO number, and part
            matching_lines = (
                db.query(POLine)
                .join(POMaster, POLine.po_id == POMaster.id)
                .filter(
                    POMaster.customer_id == customer.id,
                    func.lower(POMaster.po_number) == func.lower(req.customer_po.strip()),
                    POLine.part_id == part.id,
                    POMaster.status.notin_([POStatus.CLOSED, POStatus.CANCELLED]),
                )
                .with_for_update()
                .all()
            )
            for cand_line in matching_lines:
                allocated = sum(o.po_qty for o in cand_line.orders)
                available = max(cand_line.po_qty - allocated, 0)
                if cand_line.po_qty == 0 and allocated == 0:
                    cand_line.po_qty = req.po_quantity
                    cand_line.line_total = round(req.po_quantity * (cand_line.unit_price or 0.0), 2)
                    po_line = cand_line
                    break
                elif available >= req.po_quantity:
                    po_line = cand_line
                    break

        if source_type == "schedule":
            if not req.schedule_id:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="schedule_id is required when source_type is 'schedule'.")
            schedule = db.query(ScheduleMaster).filter(ScheduleMaster.id == req.schedule_id).with_for_update().first()
            if not schedule:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Schedule '{req.schedule_id}' not found.")

            allocated = sum(o.po_qty for o in schedule.orders if getattr(o, "status", None) != OrderStatus.REJECT)
            available = max(schedule.scheduled_qty - allocated, 0)
            if schedule.scheduled_qty == 0 and allocated == 0:
                schedule.scheduled_qty = req.po_quantity
                schedule.total_value = round(req.po_quantity * (schedule.unit_price or 0.0), 2)
                available = req.po_quantity
            elif req.po_quantity > available:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Requested OAR quantity ({req.po_quantity}) exceeds remaining available schedule quantity ({available}) on {schedule.schedule_number}."
                )

            if schedule.po_status == ScheduleStatus.MATCHED:
                oar_po_status = "po_matched"
            else:
                oar_po_status = "awaiting_po"
                schedule.po_status = ScheduleStatus.AWAITING_PO

        # 3. Order (OAR) - user manual number or collision-free sequential generation
        # Each part line item receives a distinct, unique OAR number to prevent repeating
        # OAR numbers and ensure independent planning, work order generation, and tracking.
        if req.oar_number and req.oar_number.strip():
            candidate_oar = _normalize_oar_code(req.oar_number.strip())
            existing = db.query(Order).filter(
                or_(
                    Order.oar_number == candidate_oar,
                    Order.oar_number == req.oar_number.strip()
                )
            ).first()
            if existing:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"OAR Number '{candidate_oar}' already exists in the system."
                )
            oar_num = candidate_oar
        else:
            oar_num = next_oar_sequence(db)

        effective_batch_size = (
            req.max_batch_size
            if (req.max_batch_size and req.max_batch_size > 0)
            else req.po_quantity
        )

        cust_pn = req.customer_part_number.strip() if req.customer_part_number else (
            po_line.customer_part_number if po_line and getattr(po_line, "customer_part_number", None) else None
        )
        if not cust_pn and customer and part:
            from app.models.customer_part_mapping import CustomerPartMapping
            cpm = db.query(CustomerPartMapping).filter(
                CustomerPartMapping.customer_id == customer.id,
                CustomerPartMapping.part_id == part.id
            ).first()
            if cpm and cpm.customer_part_number:
                cust_pn = cpm.customer_part_number
        if req.customer_part_number and customer and part:
            from app.models.customer_part_mapping import CustomerPartMapping
            cpm_existing = db.query(CustomerPartMapping).filter(
                CustomerPartMapping.customer_id == customer.id,
                CustomerPartMapping.part_id == part.id
            ).first()
            if not cpm_existing:
                db.add(CustomerPartMapping(
                    customer_id=customer.id,
                    part_id=part.id,
                    customer_part_number=req.customer_part_number.strip(),
                    status="Active"
                ))

        order = Order(
            oar_number=oar_num,
            customer_id=customer.id,
            part_id=part.id,
            customer_po=req.customer_po.strip(),
            po_qty=req.po_quantity,
            max_batch_size=effective_batch_size,
            delivery_date=req.delivery_date,
            commitment_date=req.commitment_date,
            order_type=req.order_type if req.order_type in ("Production", "NPD") else "Production",
            customer_part_number=cust_pn,
            status=req.status,
            source_type=source_type,
            po_line_id=po_line.id if po_line else None,
            schedule_id=schedule.id if schedule else None,
            oar_po_status=oar_po_status,
        )
        db.add(order)
        db.flush()

        created_wos = []
        created_wo_qtys: List[int] = []
        # In the 3-step workflow, Sales creates OAR only (create_wos=False by default).
        # Planning Department generates Work Orders separately.
        if req.create_wos and req.status == OrderStatus.ACCEPT:
            # Determine the exact per-WO quantities to create.
            if req.wo_quantities:
                wo_qty_list = list(req.wo_quantities)
            else:
                num_wos = math.ceil(req.po_quantity / effective_batch_size)
                rem_qty = req.po_quantity
                wo_qty_list = []
                for _ in range(num_wos):
                    take = min(effective_batch_size, rem_qty)
                    rem_qty -= take
                    wo_qty_list.append(take)

            default_route = ["F1", "F2", "F3", "SP", "FI", "PACKING", "BSR", "DISPATCH"]
            allocated_wos = set()

            for wo_qty in wo_qty_list:
                wo_num = next_wo_sequence(db, reserved_set=allocated_wos)
                
                wo = WorkOrder(
                    wo_number=wo_num,
                    order_id=order.id,
                    physical_wo_qty=wo_qty,
                    current_stage="F1",
                    projected_final_good=wo_qty,
                    shortfall="No",
                    status=WOStatus.IN_PRODUCTION,
                    classification=order.order_type or "Production"
                )
                db.add(wo)
                db.flush()
                
                targets = calculate_stage_targets(wo_qty, route=default_route)
                for seq, stg in enumerate(default_route, start=1):
                    r = WORoute(
                        work_order_id=wo.id,
                        stage=stg,
                        sequence=seq,
                        stage_target_qty=targets.get(stg, wo_qty),
                        cumulative_ent_qty=wo_qty if seq == 1 else 0,
                        cumulative_inproc_qty=wo_qty if seq == 1 else 0,
                        stage_status="In-Progress" if seq == 1 else "Pending"
                    )
                    db.add(r)
                
                # Initial stage WIP at F1
                initial_wip = StageWIP(
                    work_order_id=wo.id,
                    stage="F1",
                    ent_qty=wo_qty,
                    ok_qty=0,
                    inproc_qty=wo_qty,
                    onhand_qty=0,
                    rejected_qty=0,
                    received_qty=wo_qty,
                    available_wip=wo_qty,
                    moved_out_qty=0
                )
                db.add(initial_wip)
                created_wos.append(wo_num)
                created_wo_qtys.append(wo_qty)

        # Audit Log
        audit = AuditLog(
            user_id=current_user.id if current_user else None,
            user_name=current_user.full_name if current_user else "Sales / Planner",
            action="ORDER_INTAKE",
            entity="Order",
            entity_id=oar_num,
            new_value=f"PO: {req.customer_po}, Qty: {req.po_quantity}, WOs: {', '.join(created_wos) if created_wos else 'Pending Planning'}",
            details=f"Customer: {customer.name}, Part: {part.part_number}, Batch Size: {req.max_batch_size}"
        )
        db.add(audit)

        db.commit()

        if created_wos:
            msg = f"Order '{oar_num}' created with {len(created_wos)} Work Order(s)."
        elif source_type == "schedule":
            msg = f"Order '{oar_num}' created from Schedule '{schedule.schedule_number}' -- awaiting PO. Schedule-based demand — PO not yet released."
        else:
            msg = f"OAR '{oar_num}' created successfully. Ready for Planning to generate Work Orders."

        return OrderIntakeResponse(
            success=True,
            oar_number=oar_num,
            order_id=str(order.id),
            wos_created=created_wos,
            wo_quantities=created_wo_qtys,
            total_qty=req.po_quantity,
            source_type=source_type,
            oar_po_status=oar_po_status,
            order_type=order.order_type or "Production",
            message=msg
        )

    @staticmethod
    def update_oar(
        db: Session,
        oar_number: str,
        payload: OARUpdate,
        current_user: Optional[User] = None
    ) -> OARListItem:
        """Update an existing OAR's Commitment Date, Delivery Date, Status, or Remarks."""
        from app.services.work_order_service import WorkOrderService

        clean_oar = oar_number.strip()
        orders = db.query(Order).filter(Order.oar_number == clean_oar).all()
        if not orders:
            order_by_id = db.query(Order).filter(Order.id == clean_oar).first()
            if order_by_id:
                clean_oar = order_by_id.oar_number or clean_oar
                orders = [order_by_id]
            else:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"OAR '{clean_oar}' not found."
                )

        changes = []
        old_commit = orders[0].commitment_date

        for order in orders:
            if payload.oar_qty is not None and payload.oar_qty > 0:
                allocated_qty = sum(
                    wo.physical_wo_qty for wo in order.work_orders
                    if getattr(wo, "status", None) != WOStatus.CANCELLED
                )
                if payload.oar_qty < allocated_qty:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=(
                            f"Cannot reduce OAR quantity to {payload.oar_qty} pcs because {allocated_qty} pcs "
                            f"are already allocated across active Work Orders. Please delete or reduce existing Work Orders first."
                        )
                    )
                old_qty = order.po_qty
                if old_qty != payload.oar_qty:
                    order.po_qty = payload.oar_qty
                    changes.append(f"OAR Quantity: {old_qty} -> {payload.oar_qty}")

                    # Sync to linked Customer PO Line (POLine) and POMaster
                    po_line = None
                    if order.po_line_id:
                        po_line = db.query(POLine).filter(POLine.id == order.po_line_id).first()
                    elif order.customer_po:
                        po = db.query(POMaster).filter(POMaster.po_number == order.customer_po.strip()).first()
                        if po:
                            po_line = db.query(POLine).filter(
                                POLine.po_id == po.id,
                                POLine.part_id == order.part_id
                            ).first()

                    if po_line:
                        old_po_line_qty = po_line.po_qty
                        po_line.po_qty = payload.oar_qty
                        po_line.line_total = round((po_line.unit_price or 0.0) * payload.oar_qty, 2)
                        po_num_str = po_line.po.po_number if po_line.po else order.customer_po
                        changes.append(f"PO Line (PO #{po_num_str}) Quantity: {old_po_line_qty} -> {payload.oar_qty}")

                        if po_line.po:
                            parent_po = po_line.po
                            parent_po.total_value = round(
                                sum((l.line_total or 0.0) for l in parent_po.lines), 2
                            )
                            changes.append(f"PO Total Value -> ₹{parent_po.total_value:,.2f}")

            if payload.revised_commitment_date is not None:
                order.revised_commitment_date = payload.revised_commitment_date
                if not order.commitment_date:
                    order.commitment_date = old_commit or order.delivery_date or payload.revised_commitment_date
                order.commitment_date_revision_count = (order.commitment_date_revision_count or 0) + 1
                order.commitment_date_last_revised_at = datetime.now()
                if payload.revision_reason:
                    order.commitment_date_revision_reason = payload.revision_reason.strip()
            elif payload.commitment_date is not None:
                if order.commitment_date is not None and order.commitment_date != payload.commitment_date:
                    order.revised_commitment_date = payload.commitment_date
                    order.commitment_date_revision_count = (order.commitment_date_revision_count or 0) + 1
                    order.commitment_date_last_revised_at = datetime.now()
                    if payload.revision_reason:
                        order.commitment_date_revision_reason = payload.revision_reason.strip()
                else:
                    order.commitment_date = payload.commitment_date
            if payload.delivery_date is not None:
                order.delivery_date = payload.delivery_date
            if payload.status is not None:
                new_st = payload.status.strip().lower()
                try:
                    order.status = OrderStatus(new_st)
                except ValueError:
                    valid_st = ", ".join([s.value for s in OrderStatus])
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"Invalid OAR status '{payload.status}'. Valid statuses: {valid_st}."
                    )
            if payload.order_type is not None:
                new_type = payload.order_type.strip()
                if new_type in ("Production", "NPD"):
                    order.order_type = new_type
                    for wo in order.work_orders:
                        wo.classification = new_type
            if payload.customer_part_number is not None:
                new_cpn = payload.customer_part_number.strip()
                order.customer_part_number = new_cpn
                if order.customer_id and order.part_id:
                    from app.models.customer_part_mapping import CustomerPartMapping
                    cpm = db.query(CustomerPartMapping).filter(
                        CustomerPartMapping.customer_id == order.customer_id,
                        CustomerPartMapping.part_id == order.part_id
                    ).first()
                    if cpm:
                        cpm.customer_part_number = new_cpn
                    else:
                        db.add(CustomerPartMapping(
                            customer_id=order.customer_id,
                            part_id=order.part_id,
                            customer_part_number=new_cpn,
                            status="Active"
                        ))

        if payload.revised_commitment_date is not None or (payload.commitment_date is not None and old_commit and payload.commitment_date != old_commit):
            eff_rev = payload.revised_commitment_date or payload.commitment_date
            changes.append(f"Revised Commitment Date: {old_commit} -> {eff_rev} (Revision #{orders[0].commitment_date_revision_count}, Reason: {payload.revision_reason or payload.remarks or 'None'})")
        elif payload.commitment_date is not None:
            changes.append(f"Commitment Date: {old_commit} -> {payload.commitment_date}")
        if payload.delivery_date is not None:
            changes.append(f"Delivery Date -> {payload.delivery_date}")
        if payload.customer_part_number is not None:
            changes.append(f"Customer Part Number -> {payload.customer_part_number.strip()}")
        if payload.status is not None:
            changes.append(f"Status -> {payload.status}")
        if payload.order_type is not None:
            changes.append(f"Classification -> {payload.order_type}")

        audit = AuditLog(
            user_id=current_user.id if current_user else None,
            user_name=(getattr(current_user, "full_name", None) or getattr(current_user, "email", None) or "System"),
            action="OAR_UPDATE",
            entity="Order",
            entity_id=str(orders[0].id),
            old_value=str(old_commit),
            new_value=f"Commitment Date: {payload.commitment_date or old_commit}, Status: {orders[0].status.value}",
            details=f"OAR {clean_oar} updated. Changes: {', '.join(changes) if changes else 'No date/status changes'}. Remarks: {payload.remarks or 'N/A'}"
        )
        db.add(audit)
        db.commit()

        return WorkOrderService.build_oar_summary(db, orders[0])

    @staticmethod
    def delete_oar(
        db: Session,
        oar_number: str,
        current_user: Optional[User] = None
    ) -> dict:
        """Safely delete an unstarted OAR if no active or released Work Orders have shop floor activity."""
        clean_oar = oar_number.strip()
        orders = db.query(Order).filter(Order.oar_number == clean_oar).all()
        if not orders:
            try:
                u = uuid.UUID(clean_oar)
                order_by_id = db.query(Order).filter(Order.id == u).first()
                if order_by_id:
                    orders = [order_by_id]
            except Exception:
                pass

        if not orders:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"OAR '{clean_oar}' not found."
            )

        from app.models.work_order import WorkOrder, WORoute
        from app.models.production import ProductionUpdate
        from app.models.production_movement import ProductionMovement, StageWIP
        from app.models.dispatch import Dispatch
        from app.models.nc import NCRecord

        for order in orders:
            wos = db.query(WorkOrder).filter(WorkOrder.order_id == order.id).all()
            for wo in wos:
                has_prod = db.query(ProductionUpdate).filter(ProductionUpdate.work_order_id == wo.id).first() is not None
                has_mov = db.query(ProductionMovement).filter(ProductionMovement.work_order_id == wo.id).first() is not None
                has_disp = db.query(Dispatch).filter(Dispatch.work_order_id == wo.id).first() is not None
                has_nc = db.query(NCRecord).filter(NCRecord.work_order_id == wo.id).first() is not None

                if wo.released_by or has_prod or has_mov or has_disp or has_nc:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=(
                            f"Cannot delete OAR '{order.oar_number}' because Work Order '{wo.wo_number}' "
                            f"is already released to the shop floor or has recorded activity."
                        )
                    )
                db.query(WORoute).filter(WORoute.work_order_id == wo.id).delete(synchronize_session=False)
                db.query(StageWIP).filter(StageWIP.work_order_id == wo.id).delete(synchronize_session=False)
                db.delete(wo)

            oar_num = order.oar_number
            cust_po = order.customer_po
            qty = order.po_qty

            order.po_line_id = None
            db.delete(order)

            audit = AuditLog(
                user_id=current_user.id if current_user else None,
                user_name=(getattr(current_user, "full_name", None) or getattr(current_user, "email", None) or "System"),
                action="OAR_DELETE",
                entity="Order",
                entity_id=str(order.id),
                details=f"Deleted unstarted OAR {oar_num} (Qty: {qty}, PO: {cust_po})"
            )
            db.add(audit)

        db.commit()
        return {
            "success": True,
            "message": f"OAR '{clean_oar}' deleted successfully."
        }

    @staticmethod
    def delete_work_order(
        db: Session,
        wo_identifier: str,
        current_user: Optional[User] = None,
        force_unstarted_release: bool = False,
        purge_history: bool = False,
    ) -> dict:
        """Safely delete an unreleased Work Order (or ADMIN-forced unstarted released WO) with zero shop-floor/child activity.
        With purge_history (ADMIN only, checked by the caller) a work order that has shop-floor history (production entries,
        stage movements, MRB reviews, NC records, packing records) is deleted together with that history, whose rows are kept in
        the audit log. Dispatches, invoices, DC/vendor records, conversions, returns, BSR stock and MMS reservations still block."""
        clean_id = (wo_identifier or "").strip()
        if not clean_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Work Order identifier is required."
            )

        wo = None
        try:
            u = uuid.UUID(clean_id)
            wo = db.query(WorkOrder).filter(WorkOrder.id == u).first()
        except Exception:
            pass

        if not wo:
            wo = db.query(WorkOrder).filter(WorkOrder.wo_number == clean_id).first()
        if not wo:
            wo = db.query(WorkOrder).filter(func.upper(WorkOrder.wo_number) == clean_id.upper()).first()

        if not wo:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Work Order '{clean_id}' not found."
            )

        if not force_unstarted_release and not purge_history and (wo.released_by or wo.release_date or wo.manufacturing_released_at):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Cannot delete Work Order '{wo.wo_number}' because it has already been released."
            )

        from app.models.production import ProductionUpdate
        from app.models.production_movement import ProductionMovement
        from app.models.dispatch import Dispatch
        from app.models.mrb import MRBReview
        from app.models.packing import PackingRecord, PackingTransaction
        from app.models.vendor import VendorDispatch
        from app.models.continuous_casting import ContinuousCastingRouting, ContinuousCastingCutRecord
        from app.models.conversion import Conversion
        from app.models.customer_return import CustomerReturn
        from app.models.bsr_stock import BSRStock

        _HISTORY = {"production updates", "stage movements", "NC records", "MRB reviews", "packing records", "packing transactions"}
        blockers = []
        if db.query(ProductionUpdate).filter(ProductionUpdate.work_order_id == wo.id).first() is not None:
            blockers.append("production updates")
        if db.query(ProductionMovement).filter(ProductionMovement.work_order_id == wo.id).first() is not None:
            blockers.append("stage movements")
        if db.query(VendorDispatch).filter(VendorDispatch.work_order_id == wo.id).first() is not None:
            blockers.append("vendor dispatches")
        if db.query(NCRecord).filter(NCRecord.work_order_id == wo.id).first() is not None:
            blockers.append("NC records")
        if db.query(MRBReview).filter(MRBReview.work_order_id == wo.id).first() is not None:
            blockers.append("MRB reviews")
        if db.query(PackingRecord).filter(PackingRecord.work_order_id == wo.id).first() is not None:
            blockers.append("packing records")
        if db.query(PackingTransaction).filter(PackingTransaction.work_order_id == wo.id).first() is not None:
            blockers.append("packing transactions")
        if db.query(Dispatch).filter(Dispatch.work_order_id == wo.id).first() is not None:
            blockers.append("dispatches")
        if db.query(ContinuousCastingRouting).filter(ContinuousCastingRouting.work_order_id == wo.id).first() is not None:
            blockers.append("CC routings")
        if db.query(ContinuousCastingCutRecord).filter(ContinuousCastingCutRecord.work_order_id == wo.id).first() is not None:
            blockers.append("CC cut records")
        if db.query(Conversion).filter(or_(Conversion.source_wo_id == wo.id, Conversion.conversion_wo_id == wo.id)).first() is not None:
            blockers.append("conversions")
        if db.query(CustomerReturn).filter(or_(CustomerReturn.original_wo_id == wo.id, CustomerReturn.conversion_wo_id == wo.id)).first() is not None:
            blockers.append("customer returns")
        if db.query(BSRStock).filter(BSRStock.source_wo_id == wo.id).first() is not None:
            blockers.append("BSR stock")
        if db.query(WorkOrder).filter(WorkOrder.source_wo_id == wo.id).first() is not None:
            blockers.append("replacement work orders")
        from app.models.dc_intent import VendorDispatchIntent
        from app.models.mms_conversion import MmsConversionReservation
        if db.query(VendorDispatchIntent).filter(VendorDispatchIntent.work_order_id == wo.id).first() is not None:
            blockers.append("DC dispatch requests")
        if db.query(MmsConversionReservation).filter(MmsConversionReservation.work_order_id == wo.id).first() is not None:
            blockers.append("MMS material reservations")
        try:
            from app.models.sales_invoice import SalesInvoiceLine
            if db.query(SalesInvoiceLine).filter(SalesInvoiceLine.work_order_id == wo.id).first() is not None:
                blockers.append("tax invoice lines")
        except ImportError:
            pass

        history = [b for b in blockers if b in _HISTORY]
        if purge_history:
            blockers = [b for b in blockers if b not in _HISTORY]
        if blockers:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Cannot delete Work Order '{wo.wo_number}' because it has recorded {', '.join(blockers)}."
                       + (" These are linked to other departments' records and must be reversed first." if purge_history else "")
            )
        purged_snapshot = None
        if purge_history and history:
            purged_snapshot = OperationsService._purge_wo_history(db, wo)

        wo_id_str = str(wo.id)
        wo_num = wo.wo_number
        qty = wo.physical_wo_qty or 0
        allocs = db.query(WorkOrderOARAllocation).filter(WorkOrderOARAllocation.work_order_id == wo.id).all()
        if allocs:
            oar_nums = [a.order.oar_number for a in allocs if a.order]
            oar_num = " + ".join(oar_nums) if oar_nums else None
        else:
            order = db.query(Order).filter(Order.id == wo.order_id).first()
            oar_num = order.oar_number if order else None

        db.query(WorkOrderOARAllocation).filter(WorkOrderOARAllocation.work_order_id == wo.id).delete(synchronize_session=False)
        # Setup-planning rows (heat mapping and setup split) belong to the work order itself: they go with it.
        from app.models.setup_planning import WOHeat, WOSetupSplit
        db.query(WOHeat).filter(WOHeat.work_order_id == wo.id).delete(synchronize_session=False)
        db.query(WOSetupSplit).filter(WOSetupSplit.work_order_id == wo.id).delete(synchronize_session=False)
        db.query(WORoute).filter(WORoute.work_order_id == wo.id).delete(synchronize_session=False)
        db.query(StageWIP).filter(StageWIP.work_order_id == wo.id).delete(synchronize_session=False)
        db.delete(wo)

        audit = AuditLog(
            user_id=current_user.id if current_user else None,
            user_name=(getattr(current_user, "full_name", None) or getattr(current_user, "email", None) or "System"),
            action="WO_DELETED",
            entity="WorkOrder",
            entity_id=wo_id_str,
            details=f"Deleted unreleased Work Order {wo_num} (Qty: {qty}, OAR: {oar_num or 'N/A'})"
        )
        if purged_snapshot is not None:
            audit.action = "WO_DELETED_WITH_HISTORY"
            audit.details = (f"Deleted Work Order {wo_num} (Qty: {qty}, OAR: {oar_num or 'N/A'}) together with its history: "
                             + ", ".join(f"{k} {len(v)}" for k, v in purged_snapshot.items() if v)
                             + ". Rows removed (backup): " + json.dumps(purged_snapshot, default=str))
            notes_msg = " Its shop-floor history was removed and kept in the audit log."
        else:
            notes_msg = ""
        db.add(audit)
        db.commit()

        return {
            "success": True,
            "wo_number": wo_num,
            "oar_number": oar_num,
            "freed_qty": qty,
            "message": f"Work Order '{wo_num}' deleted successfully and {qty} pcs freed back to {oar_num or 'parent OAR'}." + notes_msg
        }

    @staticmethod
    def _purge_wo_history(db: Session, wo: WorkOrder) -> Dict[str, list]:
        """Delete a work order's shop-floor history and return the removed rows (by table) for the audit log. Rows in other tables
        that point at a removed row are cleared (nullable link) or removed with it (mandatory link), whatever those tables are."""
        from app.core.database import Base
        from app.models.production import ProductionUpdate
        from app.models.production_movement import ProductionMovement
        from app.models.mrb import MRBReview
        from app.models.packing import PackingRecord, PackingTransaction
        removed: Dict[str, list] = {}

        def row_dict(table, row) -> dict:
            return {c.name: (None if row[c.name] is None else str(row[c.name])) for c in table.columns}

        def purge(table, where_sql, depth: int = 0) -> None:
            if depth > 6:
                raise HTTPException(status.HTTP_409_CONFLICT, "History is linked too deeply to delete safely.")
            rows = [dict(r) for r in db.execute(table.select().where(where_sql)).mappings().all()]
            if not rows:
                return
            removed.setdefault(table.name, []).extend(row_dict(table, r) for r in rows)
            pk = list(table.primary_key.columns)[0]
            ids = [r[pk.name] for r in rows]
            for other in Base.metadata.sorted_tables:
                for fk in other.foreign_keys:
                    if fk.column.table is not table or fk.parent.table is table:
                        continue
                    refs = other.c[fk.parent.name]
                    if fk.column is not pk:
                        continue
                    if fk.parent.nullable:
                        db.execute(other.update().where(refs.in_(ids)).values({fk.parent.name: None}))
                    else:
                        purge(other, refs.in_(ids), depth + 1)
            db.execute(table.delete().where(pk.in_(ids)))

        for model in (MRBReview, NCRecord, PackingTransaction, PackingRecord, ProductionMovement, ProductionUpdate):
            t = model.__table__
            purge(t, t.c.work_order_id == wo.id)
        db.flush()
        return removed

    @staticmethod
    def create_work_order(
        db: Session,
        req: WorkOrderCreatePayload,
        current_user: Optional[User] = None
    ) -> WorkOrderCreateResponse:
        """Step 2 of the workflow: Planning Department generates Work Order(s)
        from a created OAR with custom date, quantity, and route."""
        raw_oar = req.oar_number.strip()
        norm_oar = _normalize_oar_code(raw_oar)

        order = db.query(Order).filter(
            or_(
                Order.oar_number == raw_oar,
                Order.oar_number == norm_oar
            )
        ).first()

        if not order:
            try:
                u = uuid.UUID(raw_oar)
                order = db.query(Order).filter(Order.id == u).first()
            except (ValueError, AttributeError):
                pass

        if not order:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"OAR '{req.oar_number}' not found."
            )

        # Determine quantities to create: single WO or divided / split quantities
        if req.wo_quantities is not None and len(req.wo_quantities) > 0:
            if any(q <= 0 for q in req.wo_quantities):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Every split Work Order quantity must be greater than zero."
                )
            quantities = req.wo_quantities
        else:
            quantities = [req.physical_wo_qty]

        total_requested = sum(quantities)

        # Validate unallocated balance
        from app.services.work_order_service import get_order_allocated_wo_qty
        allocated_qty = get_order_allocated_wo_qty(db, order)
        available_qty = max(order.po_qty - allocated_qty, 0)

        # Rule: Same OAR should NOT repeat Work Order generation once fully planned
        if available_qty <= 0 and not req.allow_overrun:
            existing_wo_nums = [wo.wo_number for wo in order.work_orders]
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"OAR '{order.oar_number}' has already been fully planned ({allocated_qty}/{order.po_qty} pcs) "
                    f"with Work Order(s): {', '.join(existing_wo_nums)}. "
                    f"The same OAR cannot repeat Work Order generation. "
                    f"Check 'Allow Overrun / Additional Batch' only if creating an authorized overrun/rework batch."
                )
            )

        if total_requested > available_qty and not req.allow_overrun:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Requested WO quantity ({total_requested}) exceeds the available unallocated "
                    f"OAR quantity ({available_qty}) on OAR {order.oar_number}. "
                    f"Enable 'Allow Overrun / Additional Batch' if you wish to generate additional quantity."
                )
            )

        # Route determination
        if req.route_stages and len(req.route_stages) > 0:
            route_stages = [s.strip().upper() for s in req.route_stages if s.strip()]
        elif req.casting_process == "CONTINUOUS":
            route_stages = ["F2", "F3", "SP", "FI", "PACKING", "DISPATCH"]
        else:
            route_stages = ["F1", "F2", "F3", "SP", "FI", "PACKING", "DISPATCH"]

        wo_created_dt = (
            datetime.combine(req.wo_date, datetime.min.time())
            if req.wo_date
            else datetime.now()
        )

        created_wos: List[str] = []
        created_qtys: List[int] = []

        start_manual_num = None
        if req.wo_number and req.wo_number.strip():
            candidate = _normalize_wo_code(req.wo_number.strip())
            raw_wo = req.wo_number.strip()
            num = extract_wo_number(candidate)
            query_conds = [WorkOrder.wo_number == candidate, WorkOrder.wo_number == raw_wo]
            if num is not None:
                query_conds.extend([
                    WorkOrder.wo_number == f"WO-{num}",
                    WorkOrder.wo_number == f"WO {num}",
                    WorkOrder.wo_number == str(num),
                ])
            exists = db.query(WorkOrder).filter(or_(*query_conds)).first()
            if exists:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Work Order ID '{candidate}' already exists in the system (WO: {exists.wo_number}). The same WO ID cannot be repeated."
                )
            start_manual_num = candidate

        import re
        for idx, q in enumerate(quantities):
            if idx == 0:
                if start_manual_num:
                    wo_num = start_manual_num
                else:
                    wo_num = next_wo_sequence(db)
            else:
                prev_wo = created_wos[-1]
                m = re.match(r"^(WO[- ]?)(\d+)$", prev_wo, re.IGNORECASE)
                if m:
                    pref, num_str = m.group(1), m.group(2)
                    wo_num = f"{pref}{int(num_str) + 1}"
                else:
                    wo_num = f"{prev_wo}-{idx+1}"

            while (
                db.query(WorkOrder).filter(
                    or_(
                        WorkOrder.wo_number == wo_num,
                        WorkOrder.wo_number == wo_num.replace("-", " "),
                        WorkOrder.wo_number == wo_num.replace("WO-", ""),
                    )
                ).first()
                or wo_num in created_wos
            ):
                m = re.match(r"^(WO[- ]?)(\d+)$", wo_num, re.IGNORECASE)
                if m:
                    pref, num_str = m.group(1), m.group(2)
                    wo_num = f"{pref}{int(num_str) + 1}"
                else:
                    wo_num = f"{wo_num}-dup"

            wo = WorkOrder(
                wo_number=wo_num,
                order_id=order.id,
                physical_wo_qty=q,
                current_stage=route_stages[0],
                projected_final_good=q,
                shortfall="No",
                status=WOStatus.PLANNED,
                casting_process=req.casting_process or "CENTRIFUGAL",
                heat_number=req.heat_number,
                classification=req.classification or order.order_type or "Production",
                created_at=wo_created_dt
            )
            db.add(wo)
            db.flush()

            targets = calculate_stage_targets(q, route=route_stages)
            for seq, stg in enumerate(route_stages, start=1):
                r = WORoute(
                    work_order_id=wo.id,
                    stage=stg,
                    sequence=seq,
                    stage_target_qty=targets.get(stg, q),
                    cumulative_ent_qty=q if seq == 1 else 0,
                    cumulative_inproc_qty=q if seq == 1 else 0,
                    stage_status="In-Progress" if seq == 1 else "Pending"
                )
                db.add(r)

            first_stg = route_stages[0]
            initial_wip = StageWIP(
                work_order_id=wo.id,
                stage=first_stg,
                ent_qty=q,
                ok_qty=0,
                inproc_qty=q,
                onhand_qty=0,
                rejected_qty=0,
                received_qty=q,
                available_wip=q,
                moved_out_qty=0
            )
            db.add(initial_wip)

            audit = AuditLog(
                user_id=current_user.id if current_user else None,
                user_name=current_user.full_name if current_user else "Planner",
                action="WO_CREATED",
                entity="WorkOrder",
                entity_id=wo_num,
                new_value=f"OAR: {order.oar_number}, Qty: {q}, Date: {req.wo_date or 'today'}",
                details=f"Customer: {order.customer.customer_code}, Part: {order.part.part_number}"
            )
            db.add(audit)
            created_wos.append(wo_num)
            created_qtys.append(q)

        db.commit()

        return WorkOrderCreateResponse(
            success=True,
            wo_number=created_wos[0],
            wos_created=created_wos,
            wo_quantities=created_qtys,
            order_id=str(order.id),
            oar_number=order.oar_number,
            customer_code=order.customer.customer_code,
            part_number=order.part.part_number,
            physical_wo_qty=total_requested,
            current_stage=route_stages[0],
            status=WOStatus.PLANNED.value,
            release_status="AWAITING_ENG_RELEASE",
            created_at=wo_created_dt,
            message=f"{len(created_wos)} Work Order(s) generated successfully: {', '.join(created_wos)} for OAR {order.oar_number}."
        )

    @staticmethod
    def create_merged_work_order(
        db: Session,
        req: MergedWorkOrderCreatePayload,
        current_user: Optional[User] = None
    ) -> WorkOrderCreateResponse:
        """Merge 2+ OARs (same Customer & same Part Number) into 1 single Work Order ID."""
        if not req.oar_allocations or len(req.oar_allocations) < 2:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Select at least 2 OARs to create a merged Work Order."
            )

        from app.services.work_order_service import get_order_allocated_wo_qty

        resolved_items: List[tuple[Order, int]] = []
        seen_order_ids = set()

        for item in req.oar_allocations:
            raw_oar = item.oar_number.strip()
            norm_oar = _normalize_oar_code(raw_oar)
            order = db.query(Order).filter(
                or_(Order.oar_number == raw_oar, Order.oar_number == norm_oar)
            ).first()
            if not order:
                try:
                    u = uuid.UUID(raw_oar)
                    order = db.query(Order).filter(Order.id == u).first()
                except (ValueError, AttributeError):
                    pass
            if not order:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"OAR '{item.oar_number}' not found."
                )
            if order.id in seen_order_ids:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Duplicate OAR '{order.oar_number}' in merge selection."
                )
            seen_order_ids.add(order.id)

            if getattr(order, "status", None) == OrderStatus.REJECT:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Cannot merge rejected OAR '{order.oar_number}'."
                )

            allocated_qty = get_order_allocated_wo_qty(db, order)
            available_qty = max(order.po_qty - allocated_qty, 0)
            if not req.allow_overrun and item.qty > available_qty:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        f"Requested qty ({item.qty}) for OAR '{order.oar_number}' exceeds its "
                        f"available unallocated balance ({available_qty} pcs)."
                    )
                )
            resolved_items.append((order, item.qty))

        first_cust_id = resolved_items[0][0].customer_id
        first_part_id = resolved_items[0][0].part_id
        for order, _ in resolved_items[1:]:
            if order.customer_id != first_cust_id:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="All merged OARs must belong to the same Customer."
                )
            if order.part_id != first_part_id:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="All merged OARs must be for the same Part Number."
                )

        # Primary order = earliest delivery date (then created_at)
        sorted_items = sorted(
            resolved_items,
            key=lambda pair: (
                pair[0].delivery_date or date.max,
                pair[0].created_at or datetime.min,
                str(pair[0].id),
            ),
        )
        primary_order = sorted_items[0][0]
        total_qty = sum(q for _, q in sorted_items)

        if req.route_stages and len(req.route_stages) > 0:
            route_stages = [s.strip().upper() for s in req.route_stages if s.strip()]
        elif req.casting_process == "CONTINUOUS":
            route_stages = ["F2", "F3", "SP", "FI", "PACKING", "DISPATCH"]
        else:
            route_stages = ["F1", "F2", "F3", "SP", "FI", "PACKING", "DISPATCH"]

        wo_created_dt = (
            datetime.combine(req.wo_date, datetime.min.time())
            if req.wo_date
            else datetime.now()
        )

        if req.wo_number and req.wo_number.strip():
            candidate = _normalize_wo_code(req.wo_number.strip())
            raw_wo = req.wo_number.strip()
            num = extract_wo_number(candidate)
            query_conds = [WorkOrder.wo_number == candidate, WorkOrder.wo_number == raw_wo]
            if num is not None:
                query_conds.extend([
                    WorkOrder.wo_number == f"WO-{num}",
                    WorkOrder.wo_number == f"WO {num}",
                    WorkOrder.wo_number == str(num),
                ])
            exists = db.query(WorkOrder).filter(or_(*query_conds)).first()
            if exists:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Work Order ID '{candidate}' already exists in the system (WO: {exists.wo_number})."
                )
            wo_num = candidate
        else:
            wo_num = next_wo_sequence(db)

        wo = WorkOrder(
            wo_number=wo_num,
            order_id=primary_order.id,
            physical_wo_qty=total_qty,
            current_stage=route_stages[0],
            projected_final_good=total_qty,
            shortfall="No",
            status=WOStatus.PLANNED,
            casting_process=req.casting_process or "CENTRIFUGAL",
            heat_number=req.heat_number,
            classification=req.classification or primary_order.order_type or "Production",
            created_at=wo_created_dt,
        )
        db.add(wo)
        db.flush()

        for ord_obj, item_qty in sorted_items:
            db.add(
                WorkOrderOARAllocation(
                    work_order_id=wo.id,
                    order_id=ord_obj.id,
                    allocated_qty=item_qty,
                )
            )

        targets = calculate_stage_targets(total_qty, route=route_stages)
        for seq, stg in enumerate(route_stages, start=1):
            db.add(
                WORoute(
                    work_order_id=wo.id,
                    stage=stg,
                    sequence=seq,
                    stage_target_qty=targets.get(stg, total_qty),
                    cumulative_ent_qty=total_qty if seq == 1 else 0,
                    cumulative_inproc_qty=total_qty if seq == 1 else 0,
                    stage_status="In-Progress" if seq == 1 else "Pending",
                )
            )

        db.add(
            StageWIP(
                work_order_id=wo.id,
                stage=route_stages[0],
                ent_qty=total_qty,
                ok_qty=0,
                inproc_qty=total_qty,
                onhand_qty=0,
                rejected_qty=0,
                received_qty=total_qty,
                available_wip=total_qty,
                moved_out_qty=0,
            )
        )

        merged_summary = [
            {"oar_number": o.oar_number, "customer_po": o.customer_po, "qty": q}
            for o, q in sorted_items
        ]
        oar_desc = ", ".join(f"{o.oar_number} ({q} pcs)" for o, q in sorted_items)
        db.add(
            AuditLog(
                user_id=current_user.id if current_user else None,
                user_name=current_user.full_name if current_user else "Planner",
                action="WO_MERGED_CREATED",
                entity="WorkOrder",
                entity_id=wo_num,
                new_value=f"Merged OARs: {oar_desc}, Total Qty: {total_qty}",
                details=f"Merged {len(sorted_items)} OARs into {wo_num}. Route: {'->'.join(route_stages)}. Notes: {req.remarks or ''}",
            )
        )
        db.commit()

        joined_oars = " + ".join(o.oar_number for o, _ in sorted_items)
        return WorkOrderCreateResponse(
            success=True,
            wo_number=wo_num,
            wos_created=[wo_num],
            wo_quantities=[total_qty],
            order_id=str(primary_order.id),
            oar_number=joined_oars,
            customer_code=primary_order.customer.customer_code,
            part_number=primary_order.part.part_number,
            physical_wo_qty=total_qty,
            current_stage=route_stages[0],
            status=WOStatus.PLANNED.value,
            release_status="AWAITING_ENG_RELEASE",
            created_at=wo_created_dt,
            message=f"Merged Work Order {wo_num} ({total_qty} pcs) created for {oar_desc}.",
            merged_oars=merged_summary,
        )

    @staticmethod
    def update_work_order(
        db: Session,
        wo_identifier: str,
        req: Any,
        current_user: Optional[User] = None
    ) -> Any:
        ident = wo_identifier.strip()
        try:
            uuid_obj = uuid.UUID(ident)
            wo = db.query(WorkOrder).filter(or_(WorkOrder.wo_number == ident, WorkOrder.id == uuid_obj)).with_for_update().first()
        except (ValueError, AttributeError):
            wo = db.query(WorkOrder).filter(WorkOrder.wo_number == ident).with_for_update().first()

        if not wo:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Work Order '{wo_identifier}' not found.")

        # Check if WO has started physical production
        from app.models.production import ProductionUpdate
        from app.models.production_movement import ProductionMovement

        has_movements = db.query(ProductionMovement).filter(ProductionMovement.work_order_id == wo.id).first() is not None
        has_updates = db.query(ProductionUpdate).filter(ProductionUpdate.work_order_id == wo.id).first() is not None
        has_started_production = has_movements or has_updates

        changes = []

        # 1. Update WO Number / ID
        if getattr(req, "wo_number", None) and req.wo_number.strip():
            clean_new = _normalize_wo_code(req.wo_number.strip())
            if clean_new != wo.wo_number:
                if has_started_production:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"Cannot change WO ID on '{wo.wo_number}' because floor production activity has already started.",
                    )
                # Check uniqueness across all work orders
                conflict = db.query(WorkOrder).filter(
                    func.upper(WorkOrder.wo_number) == clean_new.upper(),
                    WorkOrder.id != wo.id
                ).first()
                if conflict:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"Work Order ID '{clean_new}' already exists in the system.",
                    )
                changes.append(f"wo_number: {wo.wo_number} -> {clean_new}")
                wo.wo_number = clean_new

        # 2. Update Quantity
        if getattr(req, "physical_wo_qty", None) is not None and req.physical_wo_qty != wo.physical_wo_qty:
            if has_started_production and not getattr(req, "allow_overrun", False):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Cannot change quantity on '{wo.wo_number}' because floor production activity has already started. Enable 'Allow Overrun' to adjust quantity.",
                )
            if has_started_production and req.physical_wo_qty < wo.physical_wo_qty:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Cannot reduce planned quantity on active Work Order '{wo.wo_number}'. Quantity can only be expanded via Overrun.",
                )
            # Check parent OAR available quantity
            order = wo.order
            other_allocated = sum(w.physical_wo_qty for w in order.work_orders if w.id != wo.id)
            available_for_wo = order.po_qty - other_allocated
            if req.physical_wo_qty > available_for_wo and not getattr(req, "allow_overrun", False):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        f"Requested quantity ({req.physical_wo_qty}) exceeds available remaining OAR balance "
                        f"({max(available_for_wo, 0)}) on OAR '{order.oar_number}'."
                    ),
                )
            old_qty = wo.physical_wo_qty
            changes.append(f"physical_wo_qty: {wo.physical_wo_qty} -> {req.physical_wo_qty}")
            wo.physical_wo_qty = req.physical_wo_qty
            wo.projected_final_good = req.physical_wo_qty

            # If shortfall was recorded and quantity was increased, adjust shortfall
            if getattr(wo, "shortfall", None) == "YES" and req.physical_wo_qty > old_qty:
                diff = req.physical_wo_qty - old_qty
                wo.shortfall_qty = max(0, (wo.shortfall_qty or 0) - diff)
                if wo.shortfall_qty == 0:
                    wo.shortfall = "No"
                    wo.shortfall_reason = None

            # Update route targets
            routes = db.query(WORoute).filter(WORoute.work_order_id == wo.id).order_by(WORoute.sequence).all()
            if routes:
                stg_names = [r.stage for r in routes]
                targets = calculate_stage_targets(req.physical_wo_qty, route=stg_names)
                for r in routes:
                    r.stage_target_qty = targets.get(r.stage, req.physical_wo_qty)
                    if not has_started_production and r.sequence == 1:
                        r.cumulative_ent_qty = req.physical_wo_qty
                        r.cumulative_inproc_qty = req.physical_wo_qty

                # Update initial StageWIP
                first_stg = routes[0].stage
                first_wip = db.query(StageWIP).filter(
                    StageWIP.work_order_id == wo.id,
                    StageWIP.stage == first_stg
                ).first()
                if first_wip:
                    if has_started_production:
                        diff = req.physical_wo_qty - old_qty
                        first_wip.ent_qty = (first_wip.ent_qty or 0) + diff
                        first_wip.received_qty = (first_wip.received_qty or 0) + diff
                        first_wip.inproc_qty = max(0, (first_wip.ent_qty or 0) - (first_wip.ok_qty or 0) - (first_wip.rejected_qty or 0))
                    else:
                        first_wip.ent_qty = req.physical_wo_qty
                        first_wip.inproc_qty = req.physical_wo_qty
                        first_wip.received_qty = req.physical_wo_qty
                        first_wip.available_wip = req.physical_wo_qty

                # Recompute deterministic state
                try:
                    from app.services.oms_integration_service import OMSIntegrationService
                    OMSIntegrationService.recompute_work_order(db, wo)
                except Exception:
                    pass

        # 3. Update Route Stages
        if getattr(req, "route_stages", None) is not None and len(req.route_stages) > 0:
            if has_started_production:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Cannot modify routing stages on '{wo.wo_number}' because floor production activity has already started.",
                )
            existing_stages = [r.stage for r in db.query(WORoute).filter(WORoute.work_order_id == wo.id).order_by(WORoute.sequence).all()]
            if existing_stages != req.route_stages:
                db.query(WORoute).filter(WORoute.work_order_id == wo.id).delete()
                db.query(StageWIP).filter(StageWIP.work_order_id == wo.id).delete()
                db.flush()

                wo.current_stage = req.route_stages[0]
                targets = calculate_stage_targets(wo.physical_wo_qty, route=req.route_stages)
                for seq, stg in enumerate(req.route_stages, start=1):
                    r = WORoute(
                        work_order_id=wo.id,
                        stage=stg,
                        sequence=seq,
                        stage_target_qty=targets.get(stg, wo.physical_wo_qty),
                        cumulative_ent_qty=wo.physical_wo_qty if seq == 1 else 0,
                        cumulative_inproc_qty=wo.physical_wo_qty if seq == 1 else 0,
                        stage_status="In-Progress" if seq == 1 else "Pending"
                    )
                    db.add(r)
                initial_wip = StageWIP(
                    work_order_id=wo.id,
                    stage=req.route_stages[0],
                    ent_qty=wo.physical_wo_qty,
                    ok_qty=0,
                    inproc_qty=wo.physical_wo_qty,
                    onhand_qty=0,
                    rejected_qty=0,
                    received_qty=wo.physical_wo_qty,
                    available_wip=wo.physical_wo_qty,
                    moved_out_qty=0
                )
                db.add(initial_wip)
                changes.append(f"route_stages: {' -> '.join(existing_stages)} -> {' -> '.join(req.route_stages)}")

        # 4. Metadata updates
        if getattr(req, "casting_process", None) is not None:
            clean_cp = req.casting_process.strip().upper()
            if clean_cp != wo.casting_process:
                changes.append(f"casting_process: {wo.casting_process} -> {clean_cp}")
                wo.casting_process = clean_cp

        if getattr(req, "heat_number", None) is not None:
            clean_hn = req.heat_number.strip() if req.heat_number.strip() else None
            if clean_hn != wo.heat_number:
                changes.append(f"heat_number: {wo.heat_number} -> {clean_hn}")
                wo.heat_number = clean_hn

        if getattr(req, "wo_date", None) is not None:
            wo.created_at = datetime.combine(req.wo_date, datetime.min.time())
            changes.append(f"wo_date: {req.wo_date}")

        if getattr(req, "target_date", None) is not None:
            changes.append(f"target_date: {req.target_date}")
            if wo.order and not wo.order.delivery_date:
                wo.order.delivery_date = req.target_date

        if changes:
            audit = AuditLog(
                user_id=current_user.id if current_user else None,
                user_name=current_user.full_name if current_user else "Planner",
                action="WO_UPDATED",
                entity="WorkOrder",
                entity_id=wo.wo_number,
                new_value="; ".join(changes),
                details=getattr(req, "remarks", None) or "Work Order updated by planner"
            )
            db.add(audit)

        db.commit()
        db.refresh(wo)

        from app.services.work_order_service import WorkOrderService
        items = WorkOrderService.list_work_orders(db, search=wo.wo_number, limit=1)
        if items:
            return items[0]
        from app.schemas.work_order import WorkOrderListItem
        return WorkOrderListItem.model_validate(wo)

    @staticmethod
    def get_next_sequences(db: Session) -> NextSequencesResponse:
        return NextSequencesResponse(
            next_oar_number=next_oar_sequence(db),
            next_wo_number=next_wo_sequence(db)
        )

    @staticmethod
    def engineering_release(
        db: Session,
        wo_number: str,
        payload: Optional[ReleaseEvidenceCreate] = None,
        current_user: Optional[User] = None
    ) -> EngineeringReleaseResponse:
        wo = db.query(WorkOrder).filter(WorkOrder.wo_number == wo_number.strip()).with_for_update().first()
        if not wo:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"Work Order '{wo_number}' not found.")
        if wo.engineering_released_at is not None:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                f"Work Order '{wo.wo_number}' already has Engineering Release "
                f"(by {wo.engineering_released_by} at {wo.engineering_released_at})."
            )

        doc_name = None
        doc_url = None
        doc_rev = None
        doc_rem = None
        if payload:
            doc_name = payload.document_name.strip() if payload.document_name else None
            doc_url = validate_document_url(payload.document_url)
            doc_rev = payload.document_revision.strip() if payload.document_revision else None
            doc_rem = payload.remarks.strip() if payload.remarks else None

        actor = current_user.full_name if current_user else "Engineering"
        wo.engineering_released_by = actor
        wo.engineering_released_at = datetime.now()
        wo.engineering_document_name = doc_name
        wo.engineering_document_url = doc_url
        wo.engineering_document_revision = doc_rev
        wo.engineering_remarks = doc_rem

        db.add(AuditLog(
            user_id=current_user.id if current_user else None, user_name=actor,
            action="ENGINEERING_RELEASE", entity="WorkOrder", entity_id=wo.wo_number,
            new_value=f"Engineering released by {actor} at {wo.engineering_released_at.isoformat()}"
        ))
        db.commit()
        db.refresh(wo)

        return EngineeringReleaseResponse(
            success=True, wo_number=wo.wo_number,
            engineering_released_by=wo.engineering_released_by,
            engineering_released_at=wo.engineering_released_at,
            engineering_document_name=wo.engineering_document_name,
            engineering_document_url=wo.engineering_document_url,
            engineering_document_revision=wo.engineering_document_revision,
            engineering_remarks=wo.engineering_remarks,
            message=f"Engineering Release recorded for '{wo.wo_number}'."
        )

    @staticmethod
    def manufacturing_release(
        db: Session,
        wo_number: str,
        payload: Optional[ReleaseEvidenceCreate] = None,
        current_user: Optional[User] = None
    ) -> ManufacturingReleaseResponse:
        wo = db.query(WorkOrder).filter(WorkOrder.wo_number == wo_number.strip()).with_for_update().first()
        if not wo:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"Work Order '{wo_number}' not found.")
        if wo.engineering_released_at is None:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                f"Work Order '{wo.wo_number}' cannot receive Manufacturing Release before Engineering Release."
            )
        if wo.manufacturing_released_at is not None:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                f"Work Order '{wo.wo_number}' already has Manufacturing Release "
                f"(by {wo.manufacturing_released_by} at {wo.manufacturing_released_at})."
            )

        doc_name = None
        doc_url = None
        doc_rev = None
        doc_rem = None
        if payload:
            doc_name = payload.document_name.strip() if payload.document_name else None
            doc_url = validate_document_url(payload.document_url)
            doc_rev = payload.document_revision.strip() if payload.document_revision else None
            doc_rem = payload.remarks.strip() if payload.remarks else None

        actor = current_user.full_name if current_user else "Manufacturing"
        wo.manufacturing_released_by = actor
        wo.manufacturing_released_at = datetime.now()
        wo.manufacturing_document_name = doc_name
        wo.manufacturing_document_url = doc_url
        wo.manufacturing_document_revision = doc_rev
        wo.manufacturing_remarks = doc_rem

        db.add(AuditLog(
            user_id=current_user.id if current_user else None, user_name=actor,
            action="MANUFACTURING_RELEASE", entity="WorkOrder", entity_id=wo.wo_number,
            new_value=f"Manufacturing released by {actor} at {wo.manufacturing_released_at.isoformat()}"
        ))
        db.commit()
        db.refresh(wo)

        return ManufacturingReleaseResponse(
            success=True, wo_number=wo.wo_number,
            manufacturing_released_by=wo.manufacturing_released_by,
            manufacturing_released_at=wo.manufacturing_released_at,
            manufacturing_document_name=wo.manufacturing_document_name,
            manufacturing_document_url=wo.manufacturing_document_url,
            manufacturing_document_revision=wo.manufacturing_document_revision,
            manufacturing_remarks=wo.manufacturing_remarks,
            message=f"Manufacturing Release recorded for '{wo.wo_number}'."
        )

    @staticmethod
    def release_work_order(db: Session, req: WOReleaseCreate, current_user: Optional[User] = None) -> WOReleaseResponse:
        wo = db.query(WorkOrder).filter(WorkOrder.wo_number == req.wo_number.strip()).with_for_update().first()
        if not wo:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Work Order '{req.wo_number}' not found."
            )

        # Releasing rebuilds the WO's route and stage WIP from scratch (see the deletes
        # below). Once any shop-floor activity has been recorded against this WO, that
        # would silently erase production history and break the plant balance
        # (released = WIP + dispatched + scrap), so a re-release is refused from then on.
        started_reason = _production_started_reason(db, wo)
        if started_reason:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Work Order '{wo.wo_number}' cannot be re-released: {started_reason}. "
                    "Re-releasing would erase its recorded stage history."
                ),
            )

        # WO Released is the last step of the release chain (Engineering Release ->
        # Manufacturing Release -> WO Released). Backward-compatible activation for
        # ORDINARY WOs: this only applies once a WO has actually entered the new
        # release-gated flow (Engineering Release recorded) -- a WO that never uses it
        # (the existing intake-and-release flow) is completely unaffected. Replacement
        # WOs are the one exception: they ALWAYS require the full chain (see
        # RejectionService.create_replacement, which never sets these fields itself).
        if (wo.is_replacement or wo.engineering_released_at is not None) and (
            wo.engineering_released_at is None or wo.manufacturing_released_at is None
        ):
            missing = "Engineering Release" if wo.engineering_released_at is None else "Manufacturing Release"
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Work Order '{wo.wo_number}' cannot be released until {missing} is complete."
            )

        stages = [s.strip().upper() for s in req.route_stages if s.strip()]
        if not stages:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Route cannot be empty. At least one stage is required."
            )

        if "DISPATCH" not in stages:
            stages.append("DISPATCH")

        # Validate Casting Process:
        # If F1 is in the route and casting_process is omitted / None / blank:
        # default to CENTRIFUGAL for backward-compatible standard foundry execution.
        # If casting_process is explicitly provided, validate that it is CENTRIFUGAL or CONTINUOUS.
        casting_proc = req.casting_process.strip().upper() if req.casting_process and req.casting_process.strip() else None
        if "F1" in stages:
            if not casting_proc:
                casting_proc = "CENTRIFUGAL"
            elif casting_proc not in ("CENTRIFUGAL", "CONTINUOUS"):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Invalid casting process '{req.casting_process}'. Must be 'CENTRIFUGAL' (Centrifugal Casting / Melt) or 'CONTINUOUS' (Continuous Casting)."
                )
            wo.casting_process = casting_proc
        else:
            if casting_proc and casting_proc not in ("CENTRIFUGAL", "CONTINUOUS"):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Invalid casting process '{req.casting_process}'. Must be 'CENTRIFUGAL' (Centrifugal Casting / Melt) or 'CONTINUOUS' (Continuous Casting)."
                )
            if casting_proc:
                wo.casting_process = casting_proc
            # else: no process was specified for this non-F1 release -- preserve whatever
            # casting_process the WO already had (None, CENTRIFUGAL, or CONTINUOUS) rather
            # than silently clearing it as a side effect of an unrelated route/qty correction.


        # Continuous Casting bypasses F1; it enters production at the first downstream stage (normally F2).
        if wo.casting_process == "CONTINUOUS":
            stages = [s for s in stages if s != "F1"]
            if not stages or stages == ["DISPATCH"]:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Continuous Casting Work Orders bypass F1 and require at least one downstream manufacturing stage (e.g. F2)."
                )

        # Setup planning: when switched on, a setup number (and heat numbers for F1 routes) is mandatory.
        # Checked before anything on the work order changes; a refusal leaves the work order untouched.
        release_setup = SetupPlanningService.bind_release(
            db, wo, req.setup_number, req.new_setup_date, req.heat_numbers, req.heat_number, stages, current_user)

        wo.physical_wo_qty = req.physical_wo_qty
        wo.released_by = current_user.full_name if current_user else "Planner"
        wo.release_date = datetime.now()
        wo.status = WOStatus.RELEASED
        wo.current_stage = stages[0]
        if req.heat_number and req.heat_number.strip():
            wo.heat_number = req.heat_number.strip()

        # Clear old routes and recalculate stage targets over the released route only
        db.query(WORoute).filter(WORoute.work_order_id == wo.id).delete()
        targets = calculate_stage_targets(req.physical_wo_qty, route=stages)
        
        for seq, stg in enumerate(stages, start=1):
            r = WORoute(
                work_order_id=wo.id,
                stage=stg,
                sequence=seq,
                stage_target_qty=req.physical_wo_qty,
                cumulative_ent_qty=req.physical_wo_qty if seq == 1 else 0,
                cumulative_inproc_qty=req.physical_wo_qty if seq == 1 else 0,
                stage_status="In-Progress" if seq == 1 else "Pending"
            )
            db.add(r)

        # Update initial stage WIP
        db.query(StageWIP).filter(StageWIP.work_order_id == wo.id).delete()
        first_wip = StageWIP(
            work_order_id=wo.id,
            stage=stages[0],
            ent_qty=req.physical_wo_qty,
            ok_qty=0,
            inproc_qty=req.physical_wo_qty,
            onhand_qty=0,
            rejected_qty=0,
            received_qty=req.physical_wo_qty,
            available_wip=req.physical_wo_qty,
            moved_out_qty=0
        )
        db.add(first_wip)

        # Recompute OMS state
        OMSIntegrationService.recompute_work_order(db, wo)

        # Audit Log
        audit = AuditLog(
            user_id=current_user.id if current_user else None,
            user_name=current_user.full_name if current_user else "Planner",
            action="WO_RELEASE",
            entity="WorkOrder",
            entity_id=wo.wo_number,
            new_value=f"Qty: {req.physical_wo_qty}, Route: {' -> '.join(stages)}, Casting Process: {wo.casting_process or 'N/A'}, Heat No: {wo.heat_number or 'N/A'}",
            details=req.remarks or "Work Order released to production"
        )
        db.add(audit)

        # Stage plan dates for the work queue -- planning only, filled last so they
        # can't influence the release/recompute above.
        apply_stage_plan(db, wo)
        db.commit()
        db.refresh(wo)

        return WOReleaseResponse(
            success=True,
            wo_number=wo.wo_number,
            released_qty=req.physical_wo_qty,
            route=" -> ".join(stages),
            casting_process=wo.casting_process,
            heat_number=wo.heat_number,
            setup_number=release_setup.setup_number if release_setup else None,
            stage_targets=targets,
            message=f"Work Order '{wo.wo_number}' successfully released with {req.physical_wo_qty} pieces."
        )

    @staticmethod
    def create_conversion(db: Session, req: ConversionCreate, current_user: Optional[User] = None) -> ConversionResponse:
        cwo_num = req.conversion_wo_number.strip()
        existing_wo = db.query(WorkOrder).filter(WorkOrder.wo_number == cwo_num).first()
        if existing_wo:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Conversion WO ID '{cwo_num}' already exists. Planner must supply a unique Conversion WO name."
            )

        src_wo = db.query(WorkOrder).filter(WorkOrder.wo_number == req.source_wo_number.strip()).with_for_update().first()
        if not src_wo:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Source Work Order '{req.source_wo_number}' not found."
            )

        dest_order = db.query(Order).filter(Order.oar_number == req.destination_oar_number.strip()).first()
        if not dest_order:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Destination OAR '{req.destination_oar_number}' not found."
            )

        # Backend-authoritative destination-part validation (never rely on the frontend
        # having already filtered this) -- the same ConversionPartMapping master used by
        # the Rejection Tracking disposition flow governs every conversion path.
        src_part = src_wo.order.part if src_wo.order else None
        dst_part = dest_order.part
        if src_part and dst_part and not ConversionMappingService.is_conversion_allowed(db, src_part.id, dst_part.id, "PART_TO_PART"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Destination part '{dst_part.part_number}' is not an approved conversion for source part '{src_part.part_number}'."
            )

        entry_stage = req.entry_stage.strip().upper()
        
        # Authoritative OMS Debit Stage Lookup:
        # The debit stage is the stage immediately preceding the entry stage on the source WO's route.
        src_routes = db.query(WORoute).filter(WORoute.work_order_id == src_wo.id).order_by(WORoute.sequence).all()
        src_stage_names = [r.stage.upper() for r in src_routes]
        
        if entry_stage in src_stage_names:
            e_idx = src_stage_names.index(entry_stage)
            debit_stage = src_routes[e_idx - 1].stage if e_idx > 0 else src_routes[0].stage
        else:
            # Fallback: last production stage or entry_stage
            debit_stage = entry_stage

        src_wip = db.query(StageWIP).filter(
            StageWIP.work_order_id == src_wo.id,
            StageWIP.stage == debit_stage
        ).with_for_update().first()

        if not src_wip or src_wip.available_wip < req.quantity:
            avail = src_wip.available_wip if src_wip else 0
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Source WO '{src_wo.wo_number}' only has {avail} pieces at debit stage '{debit_stage}', but {req.quantity} pieces requested for conversion."
            )

        # Debit source WO
        src_wip.available_wip -= req.quantity
        src_wip.moved_out_qty += req.quantity
        if src_wip.inproc_qty >= req.quantity:
            src_wip.inproc_qty -= req.quantity
        else:
            src_wip.onhand_qty = max(src_wip.onhand_qty - (req.quantity - src_wip.inproc_qty), 0)
            src_wip.inproc_qty = 0

        # Adjust source WO commitment target
        src_wo.physical_wo_qty = max(0, src_wo.physical_wo_qty - req.quantity)
        OMSIntegrationService.recompute_work_order(db, src_wo)

        # Create Conversion WO
        conv_wo = WorkOrder(
            wo_number=cwo_num,
            order_id=dest_order.id,
            physical_wo_qty=req.quantity,
            current_stage=entry_stage,
            projected_final_good=req.quantity,
            shortfall="No",
            status=WOStatus.IN_PRODUCTION,
            released_by=current_user.full_name if current_user else "Planner",
            release_date=datetime.now()
        )
        db.add(conv_wo)
        db.flush()

        # Build route from entry stage onward through full sequence
        all_stages = ["F1", "F2", "F3", "SP", "FI", "PACKING", "BSR", "DISPATCH"]
        entry_idx = all_stages.index(entry_stage) if entry_stage in all_stages else 0
        conv_route = all_stages[entry_idx:]

        conv_targets = calculate_stage_targets(req.quantity, route=conv_route)
        for seq, stg in enumerate(conv_route, start=1):
            r = WORoute(
                work_order_id=conv_wo.id,
                stage=stg,
                sequence=seq,
                stage_target_qty=conv_targets.get(stg, req.quantity),
                cumulative_ent_qty=req.quantity if seq == 1 else 0,
                cumulative_inproc_qty=req.quantity if seq == 1 else 0,
                stage_status="In-Progress" if seq == 1 else "Pending"
            )
            db.add(r)

        # Credit initial WIP to conversion WO at entry_stage
        conv_wip = StageWIP(
            work_order_id=conv_wo.id,
            stage=entry_stage,
            ent_qty=req.quantity,
            ok_qty=0,
            inproc_qty=req.quantity,
            onhand_qty=0,
            rejected_qty=0,
            received_qty=req.quantity,
            available_wip=req.quantity,
            moved_out_qty=0
        )
        db.add(conv_wip)
        OMSIntegrationService.recompute_work_order(db, conv_wo)

        # Log Conversion Record
        conv_record = Conversion(
            conversion_wo_number=cwo_num,
            source_wo_id=src_wo.id,
            destination_order_id=dest_order.id,
            conversion_wo_id=conv_wo.id,
            entry_stage=entry_stage,
            quantity=req.quantity,
            reason=req.reason,
            planner=current_user.full_name if current_user else "Planner"
        )
        db.add(conv_record)

        # Audit Log
        audit = AuditLog(
            user_id=current_user.id if current_user else None,
            user_name=current_user.full_name if current_user else "Planner",
            action="CONVERSION",
            entity="Conversion",
            entity_id=cwo_num,
            old_value=f"From WO: {src_wo.wo_number}, Debited: {req.quantity} at {debit_stage}",
            new_value=f"To WO: {cwo_num}, OAR: {dest_order.oar_number}",
            details=req.reason
        )
        db.add(audit)

        db.commit()

        return ConversionResponse(
            success=True,
            conversion_wo_number=cwo_num,
            source_wo_number=src_wo.wo_number,
            quantity=req.quantity,
            entry_stage=entry_stage,
            message=f"Successfully converted {req.quantity} pieces from {src_wo.wo_number} to {cwo_num} at stage {entry_stage}."
        )

    @staticmethod
    def get_nc_records(db: Session, limit: int = 500, offset: int = 0) -> List[NCRecordOut]:
        records = (
            db.query(NCRecord).order_by(NCRecord.date_raised.desc())
            .offset(offset).limit(limit).all()
        )
        results = []
        today = date.today()
        for r in records:
            wo = r.work_order
            part_no = wo.order.part.part_number if (wo and wo.order and wo.order.part) else "N/A"
            raised_dt = r.date_raised.date() if r.date_raised else today
            closed_dt = r.date_closed.date() if r.date_closed else None
            days_open = (closed_dt - raised_dt).days if closed_dt else (today - raised_dt).days
            
            results.append(NCRecordOut(
                id=str(r.id),
                nc_number=r.nc_number,
                wo_number=wo.wo_number if wo else "N/A",
                part_number=part_no,
                stage=r.stage or "F1",
                defect_code=r.defect_code or "DEF-POROSITY",
                qty=r.qty,
                root_cause=r.root_cause,
                disposition=r.disposition,
                responsibility=r.responsibility,
                status=r.status or "Open",
                days_open=days_open,
                date_raised=r.date_raised or datetime.now(),
                date_closed=r.date_closed,
                remarks=r.remarks
            ))
        return results

    @staticmethod
    def create_nc(db: Session, req: NCRecordCreate, current_user: Optional[User] = None) -> NCRecordOut:
        wo = db.query(WorkOrder).filter(WorkOrder.wo_number == req.wo_number.strip()).first()
        if not wo:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Work Order '{req.wo_number}' not found."
            )

        now = datetime.now()
        nc_num = next_nc_number(db)

        nc = NCRecord(
            nc_number=nc_num,
            work_order_id=wo.id,
            stage=req.stage.strip().upper(),
            defect_code=req.defect_code.strip(),
            qty=req.qty,
            root_cause=req.root_cause,
            disposition=req.disposition or "Scrap",
            responsibility=req.responsibility or "Production",
            status="Open",
            # QA-initiated via the /nc endpoint, not an automatic production-rejection
            # event -- distinguishes it in Rejection Tracking's source_type filter.
            source_type="MANUAL",
            date_raised=now,
            remarks=req.remarks
        )
        db.add(nc)

        audit = AuditLog(
            user_id=current_user.id if current_user else None,
            user_name=current_user.full_name if current_user else "QA Officer",
            action="NC_CREATE",
            entity="NCRecord",
            entity_id=nc_num,
            new_value=f"WO: {wo.wo_number}, Qty: {req.qty}, Defect: {req.defect_code}",
            details=req.root_cause or "Non-Conformance raised"
        )
        db.add(audit)

        db.commit()
        db.refresh(nc)

        part_no = wo.order.part.part_number if (wo.order and wo.order.part) else "N/A"
        return NCRecordOut(
            id=str(nc.id),
            nc_number=nc.nc_number,
            wo_number=wo.wo_number,
            part_number=part_no,
            stage=nc.stage,
            defect_code=nc.defect_code,
            qty=nc.qty,
            root_cause=nc.root_cause,
            disposition=nc.disposition,
            responsibility=nc.responsibility,
            status=nc.status,
            days_open=0,
            date_raised=now,
            date_closed=None,
            remarks=nc.remarks
        )

    @staticmethod
    def update_nc(db: Session, req: NCRecordUpdate, current_user: Optional[User] = None) -> NCRecordOut:
        nc = db.query(NCRecord).filter(NCRecord.nc_number == req.nc_number.strip()).first()
        if not nc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"NC Record '{req.nc_number}' not found."
            )

        if req.status.upper() == "CLOSED":
            nc.status = "Closed"
            nc.date_closed = datetime.now()
        elif req.status.upper() == "OPEN":
            nc.status = "Open"
            nc.date_closed = None

        if req.root_cause is not None:
            nc.root_cause = req.root_cause
        if req.disposition is not None:
            nc.disposition = req.disposition
        if req.remarks is not None:
            nc.remarks = req.remarks

        # Audit Log
        audit = AuditLog(
            user_id=current_user.id if current_user else None,
            user_name=current_user.full_name if current_user else "QA Officer",
            action="NC_UPDATE",
            entity="NCRecord",
            entity_id=nc.nc_number,
            new_value=f"Status: {nc.status}, Root Cause: {nc.root_cause}, Disp: {nc.disposition}",
            details=req.remarks or "NC Record updated"
        )
        db.add(audit)

        db.commit()
        db.refresh(nc)

        wo = nc.work_order
        part_no = wo.order.part.part_number if (wo and wo.order and wo.order.part) else "N/A"
        today = date.today()
        raised_dt = nc.date_raised.date() if nc.date_raised else today
        closed_dt = nc.date_closed.date() if nc.date_closed else None
        days_open = (closed_dt - raised_dt).days if closed_dt else (today - raised_dt).days

        return NCRecordOut(
            id=str(nc.id),
            nc_number=nc.nc_number,
            wo_number=wo.wo_number if wo else "N/A",
            part_number=part_no,
            stage=nc.stage,
            defect_code=nc.defect_code,
            qty=nc.qty,
            root_cause=nc.root_cause,
            disposition=nc.disposition,
            responsibility=nc.responsibility,
            status=nc.status,
            days_open=days_open,
            date_raised=nc.date_raised or datetime.now(),
            date_closed=nc.date_closed,
            remarks=nc.remarks
        )
