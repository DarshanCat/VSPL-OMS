import pytest
import uuid
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.core.database import SessionLocal, auto_migrate_schema
from app.models.order import Customer, Part, Order
from app.models.work_order import WorkOrder, WOStatus
from app.models.production_movement import StageWIP, ProductionMovement
from app.models.mrb import MRBReview
from app.models.user import User
from app.services.production_service import ProductionService
from app.services.mrb_service import MRBService
from app.services.oms_integration_service import OMSIntegrationService
from app.schemas.production import RecordStageProductionRequest, MovePartsRequest
from app.schemas.mrb import MRBReviewDecisionRequest


@pytest.fixture(scope="module", autouse=True)
def setup_db():
    auto_migrate_schema()
    yield


@pytest.fixture
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def _setup_test_wo(db: Session, qty: int = 100):

    unique = uuid.uuid4().hex[:6]
    cust = Customer(customer_code=f"CUST-{unique}", name=f"Test Customer {unique}", is_active=True)
    part = Part(part_number=f"PART-{unique}", description=f"Test Part {unique}")
    db.add_all([cust, part])

    db.flush()

    order = Order(
        customer_id=cust.id,
        part_id=part.id,
        oar_number=f"OAR-{unique}",
        customer_po=f"PO-{unique}",
        po_qty=qty,
        status="ACCEPT"
    )
    db.add(order)

    db.flush()

    wo = WorkOrder(
        order_id=order.id,
        wo_number=f"WO-MRB-{unique}",
        physical_wo_qty=qty,
        status=WOStatus.RELEASED,
        current_stage="F1"
    )
    db.add(wo)
    db.flush()

    # Route: F1 -> F2 -> F3 -> FI -> PACKING -> DISPATCH
    OMSIntegrationService.initialize_wo_stages(db, wo, "F1 -> F2 -> F3 -> FI -> PACKING -> DISPATCH")
    db.commit()
    return wo


def test_mrb_quality_gate_blocks_movement_until_approval(db):
    """Option 2: Material cannot move to the next gate until Quality/Planner approves in MRB."""
    wo = _setup_test_wo(db, qty=100)

    # 1. Floor operator records production: 50 OK, 0 Rejected at F1
    prod_res = ProductionService.record_stage_production(
        db,
        RecordStageProductionRequest(
            wo_number=wo.wo_number,
            stage="F1",
            good_qty=50,
            rejected_quantity=0,
            operator_name="Operator Suresh"
        )
    )
    assert prod_res.success is True

    # 2. Verify that an MRB review ticket was created with status PENDING
    mrb_ticket = db.query(MRBReview).filter(
        MRBReview.work_order_id == wo.id,
        MRBReview.stage == "F1"
    ).first()
    assert mrb_ticket is not None
    assert mrb_ticket.status == "PENDING"
    assert mrb_ticket.reported_ok_qty == 50

    # 3. Check stage state: movement must report LOCKED
    state = OMSIntegrationService.get_current_stage_state(db, wo, "F1")
    assert state["mrb_lock_status"] == "LOCKED"
    assert state["mrb_approved_movable_qty"] == 0
    assert state["mrb_pending_qty"] == 50
    assert mrb_ticket.mrb_number in state["pending_mrb_tickets"]

    # 4. Attempting to move parts without MRB approval MUST be blocked with HTTP 400
    with pytest.raises(HTTPException) as exc_info:
        ProductionService.move_parts(
            db,
            MovePartsRequest(
                wo_number=wo.wo_number,
                from_stage="F1",
                to_stage="F2",
                quantity_moved=50
            )
        )
    assert exc_info.value.status_code == 400
    assert "Movement locked" in exc_info.value.detail
    assert "Material Review Board" in exc_info.value.detail

    # 5. Quality / Planner reviews and APPROVES the MRB ticket
    quality_user = User(
        id=uuid.uuid4(),
        email=f"quality-{uuid.uuid4().hex[:6]}@vspl.com",
        full_name="Quality Inspector Vikram",
        hashed_password="mockhashedpassword",
        role="QA",
        is_active=True
    )

    db.add(quality_user)
    db.commit()

    decision_res = MRBService.process_review_decision(
        db=db,
        review_id=str(mrb_ticket.id),
        req=MRBReviewDecisionRequest(
            action="APPROVE",
            verified_ok_qty=50,
            verified_reject_qty=0,
            disposition="VERIFIED_OK",
            review_notes="Quality visual check passed 100%."
        ),
        current_user=quality_user
    )
    assert decision_res.success is True
    assert decision_res.item.status == "APPROVED"


    # 6. Verify stage state is now UNLOCKED
    state_after = OMSIntegrationService.get_current_stage_state(db, wo, "F1")
    assert state_after["mrb_lock_status"] == "UNLOCKED"
    assert state_after["mrb_approved_movable_qty"] == 50
    assert state_after["mrb_pending_qty"] == 0

    # 7. Movement now SUCCEEDS!
    move_res = ProductionService.move_parts(
        db,
        MovePartsRequest(
            wo_number=wo.wo_number,
            from_stage="F1",
            to_stage="F2",
            quantity_moved=50
        )
    )
    assert move_res.success is True
    assert move_res.quantity_moved == 50

    # 8. After movement, available approved movable is 0
    state_moved = OMSIntegrationService.get_current_stage_state(db, wo, "F1")
    assert state_moved["on_hand_qty"] == 0
    assert state_moved["mrb_approved_movable_qty"] == 0


def test_mrb_quality_gate_quantity_adjustment(db):
    """If Quality adjusts OK quantity down during MRB, operator can only move the verified quantity."""
    wo = _setup_test_wo(db, qty=100)

    # Operator reports 40 Good, 0 Rej
    ProductionService.record_stage_production(
        db,
        RecordStageProductionRequest(
            wo_number=wo.wo_number,
            stage="F1",
            good_qty=40,
            rejected_quantity=0
        )
    )

    mrb_ticket = db.query(MRBReview).filter(
        MRBReview.work_order_id == wo.id,
        MRBReview.stage == "F1"
    ).first()

    planner_user = User(
        id=uuid.uuid4(),
        email=f"planner-{uuid.uuid4().hex[:6]}@vspl.com",
        full_name="Planner Anjali",
        hashed_password="mockhashedpassword",
        role="PLANNER",
        is_active=True
    )


    db.add(planner_user)
    db.commit()

    # Planner adjusts: 35 OK, 5 Rejected
    decision_res = MRBService.process_review_decision(
        db=db,
        review_id=str(mrb_ticket.id),
        req=MRBReviewDecisionRequest(
            action="ADJUST",
            verified_ok_qty=35,
            verified_reject_qty=5,
            disposition="SCRAP",
            review_notes="5 pieces had shrinkage porosity on flange."
        ),
        current_user=planner_user
    )
    assert decision_res.success is True
    assert decision_res.item.status == "ADJUSTED"


    # Attempting to move 40 pieces must fail
    with pytest.raises(HTTPException) as exc_info:
        ProductionService.move_parts(
            db,
            MovePartsRequest(
                wo_number=wo.wo_number,
                from_stage="F1",
                to_stage="F2",
                quantity_moved=40
            )
        )
    assert exc_info.value.status_code == 400

    # Moving verified 35 pieces succeeds
    move_res = ProductionService.move_parts(
        db,
        MovePartsRequest(
            wo_number=wo.wo_number,
            from_stage="F1",
            to_stage="F2",
            quantity_moved=35
        )
    )
    assert move_res.success is True
    assert move_res.quantity_moved == 35


def test_mrb_batch_stage_approval(db):
    """Quality or Planning can batch-approve all pending tickets for a WO/stage to unlock movement."""
    wo = _setup_test_wo(db, qty=100)

    # 2 production entries at F1 in different shifts
    ProductionService.record_stage_production(
        db, RecordStageProductionRequest(wo_number=wo.wo_number, stage="F1", good_qty=20, rejected_quantity=0)
    )
    ProductionService.record_stage_production(
        db, RecordStageProductionRequest(wo_number=wo.wo_number, stage="F1", good_qty=30, rejected_quantity=0)
    )

    state = OMSIntegrationService.get_current_stage_state(db, wo, "F1")
    assert state["mrb_lock_status"] == "LOCKED"
    assert len(state["pending_mrb_tickets"]) == 2

    quality_user = User(
        id=uuid.uuid4(),
        email=f"qa-{uuid.uuid4().hex[:6]}@vspl.com",
        full_name="Quality Lead",
        hashed_password="mockhashedpassword",
        role="QA",
        is_active=True
    )
    db.add(quality_user)
    db.commit()

    approved_count = MRBService.approve_stage_reviews(
        db=db,
        wo_number=wo.wo_number,
        stage="F1",
        current_user=quality_user,
        notes="Batch shift approval"
    )
    assert approved_count == 2

    # Movement of all 50 pieces is now unlocked
    move_res = ProductionService.move_parts(
        db,
        MovePartsRequest(
            wo_number=wo.wo_number,
            from_stage="F1",
            to_stage="F2",
            quantity_moved=50
        )
    )
    assert move_res.success is True
    assert move_res.quantity_moved == 50


def test_fi_stage_exempt_from_mrb_lock(db):
    """Final Inspection (FI) production entry is authoritative and final.
    Good pieces recorded at FI must pass directly to PACKING without requiring MRB approval."""
    wo = _setup_test_wo(db, qty=50)

    # Move material through to FI
    # F1 production & approval
    ProductionService.record_stage_production(
        db, RecordStageProductionRequest(wo_number=wo.wo_number, stage="F1", good_qty=50, rejected_quantity=0)
    )
    admin_user = User(
        id=uuid.uuid4(),
        email=f"admin-{uuid.uuid4().hex[:6]}@vspl.com",
        full_name="Admin Approver",
        hashed_password="mock",
        role="ADMIN",
        is_active=True
    )
    db.add(admin_user)
    db.commit()
    MRBService.approve_stage_reviews(db, wo.wo_number, "F1", admin_user)

    ProductionService.move_parts(db, MovePartsRequest(wo_number=wo.wo_number, from_stage="F1", to_stage="F2", quantity_moved=50))
    ProductionService.record_stage_production(db, RecordStageProductionRequest(wo_number=wo.wo_number, stage="F2", good_qty=50, rejected_quantity=0))
    MRBService.approve_stage_reviews(db, wo.wo_number, "F2", admin_user)
    ProductionService.move_parts(db, MovePartsRequest(wo_number=wo.wo_number, from_stage="F2", to_stage="F3", quantity_moved=50))
    ProductionService.record_stage_production(db, RecordStageProductionRequest(wo_number=wo.wo_number, stage="F3", good_qty=50, rejected_quantity=0))
    MRBService.approve_stage_reviews(db, wo.wo_number, "F3", admin_user)
    ProductionService.move_parts(db, MovePartsRequest(wo_number=wo.wo_number, from_stage="F3", to_stage="FI", quantity_moved=50))

    # Now at FI: Final QA records production entry
    prod_fi = ProductionService.record_stage_production(
        db, RecordStageProductionRequest(wo_number=wo.wo_number, stage="FI", good_qty=50, rejected_quantity=0)
    )
    assert prod_fi.success is True

    # FI stage state must be UNLOCKED immediately (no pending MRB block)
    state = OMSIntegrationService.get_current_stage_state(db, wo, "FI")
    assert state["mrb_lock_status"] == "UNLOCKED"
    assert state["on_hand_qty"] == 50
    assert state["mrb_pending_qty"] == 0

    # Moving to PACKING must succeed without calling MRB approval!
    move_to_pack = ProductionService.move_parts(
        db, MovePartsRequest(wo_number=wo.wo_number, from_stage="FI", to_stage="PACKING", quantity_moved=50)
    )
    assert move_to_pack.success is True
    assert move_to_pack.quantity_moved == 50


def test_f2_partial_in_house_and_vendor_dispatch(db):
    """Operators can produce partial quantity in-house at F2 and dispatch remaining to outside vendor.
    The in-house pieces must be immediately movable to F3 without false 'All pieces dispatched to vendor' error."""
    wo = _setup_test_wo(db, qty=40)

    # Bring 40 pieces to F2
    ProductionService.record_stage_production(db, RecordStageProductionRequest(wo_number=wo.wo_number, stage="F1", good_qty=40, rejected_quantity=0))
    admin_user = User(
        id=uuid.uuid4(),
        email=f"admin-{uuid.uuid4().hex[:6]}@vspl.com",
        full_name="Admin",
        hashed_password="mock",
        role="ADMIN",
        is_active=True
    )
    db.add(admin_user)
    db.commit()
    MRBService.approve_stage_reviews(db, wo.wo_number, "F1", admin_user)
    ProductionService.move_parts(db, MovePartsRequest(wo_number=wo.wo_number, from_stage="F1", to_stage="F2", quantity_moved=40))

    # 1. In-house F2 production of 10 pieces
    p1 = ProductionService.record_stage_production(
        db, RecordStageProductionRequest(wo_number=wo.wo_number, stage="F2", good_qty=10, rejected_quantity=0, production_type="IN_HOUSE")
    )
    assert p1.success is True

    # 2. Outside vendor dispatch of remaining 30 pieces
    p2 = ProductionService.record_stage_production(
        db, RecordStageProductionRequest(
            wo_number=wo.wo_number,
            stage="F2",
            good_qty=30,
            rejected_quantity=0,
            production_type="VENDOR",
            vendor_name="STEEL PROFILES INDIA",
            dc_number="DC-TEST-100",
            target_return_stage="FI"
        )
    )
    assert p2.success is True

    # 3. Check F2 state: on_hand_qty should be 10 (the in-house pieces), not 0
    state_f2 = OMSIntegrationService.get_current_stage_state(db, wo, "F2")
    assert state_f2["on_hand_qty"] == 10

    # Approve MRB for the 10 in-house pieces
    MRBService.approve_stage_reviews(db, wo.wo_number, "F2", admin_user)

    # 4. Moving the 10 in-house pieces to F3 must succeed!
    move_res = ProductionService.move_parts(
        db, MovePartsRequest(wo_number=wo.wo_number, from_stage="F2", to_stage="F3", quantity_moved=10)
    )
    assert move_res.success is True
    assert move_res.quantity_moved == 10





def test_old_approval_does_not_cover_a_new_pending_batch(db):
    """Pieces that came back to a stage (moved back, entered again) sit under a NEW pending ticket. An older APPROVED ticket
    for the same quantity must not let them move on before Quality reviews the new one."""
    wo = _setup_test_wo(db, qty=20)
    ProductionService.record_stage_production(db, RecordStageProductionRequest(
        wo_number=wo.wo_number, stage="F1", good_qty=7, rejected_quantity=0, operator_name="Op"))
    first = db.query(MRBReview).filter(MRBReview.work_order_id == wo.id, MRBReview.stage == "F1").one()
    first.status, first.verified_ok_qty = "APPROVED", 7
    db.commit()
    # 7 more are entered (the pieces were moved back and are entered again): a new ticket, pending
    ProductionService.record_stage_production(db, RecordStageProductionRequest(
        wo_number=wo.wo_number, stage="F1", good_qty=7, rejected_quantity=0, operator_name="Op"))
    pending = db.query(MRBReview).filter(MRBReview.work_order_id == wo.id, MRBReview.stage == "F1", MRBReview.status == "PENDING").count()
    assert pending == 1
    s = MRBService.get_stage_mrb_summary(db, wo.id, "F1", onhand_qty=7, already_moved=0)
    assert s["lock_status"] == "LOCKED" and s["approved_movable_qty"] == 0
    # once the pending ticket is approved the pieces are free to move
    t = db.query(MRBReview).filter(MRBReview.work_order_id == wo.id, MRBReview.status == "PENDING").one()
    t.status, t.verified_ok_qty = "APPROVED", 7
    db.commit()
    s = MRBService.get_stage_mrb_summary(db, wo.id, "F1", onhand_qty=7, already_moved=0)
    assert s["lock_status"] == "UNLOCKED" and s["approved_movable_qty"] == 7


def test_scm_may_work_at_sp_only():
    from fastapi import HTTPException
    from app.core.departments import assert_scm_stage
    from app.models.user import UserRole

    class U:  # noqa: D401
        def __init__(self, role, secondary=None):
            self.role, self.secondary_role = role, secondary
    assert_scm_stage(U(UserRole.SCM, UserRole.SCM), "SP", "record production")
    with pytest.raises(HTTPException) as e:
        assert_scm_stage(U(UserRole.SCM), "F3", "move material")
    assert e.value.status_code == 403
    assert_scm_stage(U(UserRole.SCM, UserRole.ADMIN), "F3", "move material")   # another role lifts the lock
