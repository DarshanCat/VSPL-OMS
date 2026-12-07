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
