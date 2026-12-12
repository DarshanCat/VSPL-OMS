"""Deleting an unstarted work order must also remove its setup-planning rows (heat mapping), not fail with a 500."""
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
import app.models  # noqa: F401
from app.models import bsr_stock, continuous_casting, conversion, customer_return, dc_intent, mms_conversion  # noqa: F401
from app.models.order import Customer, Order, OrderStatus, Part
from app.models.setup_planning import WOHeat
from app.models.vendor import VendorDispatch
from app.models.work_order import WORoute, WorkOrder, WOStatus
from app.services.operations_service import OperationsService


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    s = sessionmaker(bind=engine, autoflush=False)()
    cust = Customer(name="Acme", customer_code="AC"); part = Part(part_number="P-1", description="Bracket")
    s.add_all([cust, part]); s.flush()
    order = Order(customer_id=cust.id, part_id=part.id, customer_po="PO-1", po_qty=20, status=OrderStatus.ACCEPT, oar_number="OAR-1")
    s.add(order); s.flush()
    wo = WorkOrder(wo_number="WO-1", order_id=order.id, physical_wo_qty=20, current_stage="F1", status=WOStatus.RELEASED)
    s.add(wo); s.flush()
    s.add(WORoute(work_order_id=wo.id, stage="F1", sequence=1, stage_target_qty=20))
    s.add(WOHeat(work_order_id=wo.id, heat_number="122604"))
    s.commit()
    yield s
    s.close()


def test_delete_removes_heat_mapping_and_the_work_order(db):
    r = OperationsService.delete_work_order(db, "WO-1", force_unstarted_release=True)
    assert r["success"] is True
    assert db.query(WorkOrder).count() == 0 and db.query(WOHeat).count() == 0


def test_delete_with_a_vendor_trip_is_refused_politely(db):
    wo = db.query(WorkOrder).first()
    db.add(VendorDispatch(work_order_id=wo.id, dispatch_stage="F1", vendor_name="V", dc_number="D", dispatched_qty=5,
                          received_qty=0, scrap_qty=0, status="AT_VENDOR"))
    db.commit()
    with pytest.raises(HTTPException) as e:
        OperationsService.delete_work_order(db, "WO-1", force_unstarted_release=True)
    assert e.value.status_code == 400
    assert db.query(WorkOrder).count() == 1 and db.query(WOHeat).count() == 1


def _history(db):
    from app.models.production import ProductionUpdate, ProductionStatus
    from app.models.production_movement import ProductionMovement
    from app.models.mrb import MRBReview
    from app.models.packing import PackingRecord, PackingTransaction
    wo = db.query(WorkOrder).first()
    pu = ProductionUpdate(work_order_id=wo.id, stage="F1", status=ProductionStatus.COMPLETED, good_qty=5)
    db.add(pu); db.flush()
    db.add(MRBReview(mrb_number="MRB-X1", work_order_id=wo.id, stage="F1", production_update_id=pu.id))
    db.add(ProductionMovement(movement_id="MOV-X1", work_order_id=wo.id, from_stage="F1", to_stage="PACKING", quantity_moved=5))
    db.add(PackingRecord(work_order_id=wo.id))
    db.add(PackingTransaction(work_order_id=wo.id, packed_quantity=5))
    db.commit()


def test_history_blocks_a_normal_delete(db):
    _history(db)
    with pytest.raises(HTTPException) as e:
        OperationsService.delete_work_order(db, "WO-1", force_unstarted_release=True)
    assert "stage movements" in e.value.detail and "packing records" in e.value.detail
    assert db.query(WorkOrder).count() == 1


def test_admin_purge_deletes_the_work_order_with_its_history_and_keeps_a_backup(db):
    from app.models.audit import AuditLog
    from app.models.production import ProductionUpdate
    from app.models.production_movement import ProductionMovement
    from app.models.mrb import MRBReview
    from app.models.packing import PackingRecord, PackingTransaction
    _history(db)
    r = OperationsService.delete_work_order(db, "WO-1", force_unstarted_release=True, purge_history=True)
    assert r["success"] is True and "history" in r["message"]
    assert db.query(WorkOrder).count() == 0
    for m in (ProductionUpdate, ProductionMovement, MRBReview, PackingRecord, PackingTransaction):
        assert db.query(m).count() == 0
    a = db.query(AuditLog).filter(AuditLog.action == "WO_DELETED_WITH_HISTORY").one()
    assert "MOV-X1" in a.details and "MRB-X1" in a.details


def test_purge_still_refuses_when_a_vendor_trip_exists_and_keeps_everything(db):
    from app.models.production_movement import ProductionMovement
    _history(db)
    wo = db.query(WorkOrder).first()
    db.add(VendorDispatch(work_order_id=wo.id, dispatch_stage="F1", vendor_name="V", dc_number="D", dispatched_qty=5,
                          received_qty=0, scrap_qty=0, status="AT_VENDOR"))
    db.commit()
    with pytest.raises(HTTPException) as e:
        OperationsService.delete_work_order(db, "WO-1", force_unstarted_release=True, purge_history=True)
    assert "vendor dispatches" in e.value.detail
    assert db.query(WorkOrder).count() == 1 and db.query(ProductionMovement).count() == 1
