"""Super admin work order control: change quantity, move forward / backward, atomically and consistently."""
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.models.data_correction import DataCorrection
from app.models.dispatch import Dispatch
from app.models.order import Customer, Order, OrderStatus, Part
from app.models.packing import PackingRecord
from app.models.production_movement import StageWIP
from app.models.user import User, UserRole
from app.models.vendor import VendorDispatch
from app.models.work_order import WORoute, WorkOrder, WOStatus
from app.services import superadmin_wo_service as svc

ROUTE = ["F1", "F2", "FI", "PACKING", "DISPATCH"]


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    s = sessionmaker(bind=engine, autoflush=False)()
    s.add(User(full_name="Boss", email="boss@x.com", hashed_password="x", role=UserRole.ADMIN, is_super_admin=True))
    cust = Customer(name="Acme", customer_code="AC"); part = Part(part_number="P-1", description="Bracket")
    s.add_all([cust, part]); s.flush()
    order = Order(customer_id=cust.id, part_id=part.id, customer_po="PO-1", po_qty=100, status=OrderStatus.ACCEPT)
    s.add(order); s.flush()
    wo = WorkOrder(wo_number="WO-1", order_id=order.id, physical_wo_qty=100, current_stage="F1", status=WOStatus.RELEASED)
    s.add(wo); s.flush()
    for i, st in enumerate(ROUTE):
        s.add(WORoute(work_order_id=wo.id, stage=st, sequence=i + 1, stage_target_qty=100))
        s.add(StageWIP(work_order_id=wo.id, stage=st, ent_qty=100 if i == 0 else 0, ok_qty=0, inproc_qty=100 if i == 0 else 0,
                       onhand_qty=0, rejected_qty=0, available_wip=100 if i == 0 else 0, received_qty=0))
    s.commit()
    yield s
    s.close()


def _do(db, action, dry=False, **kw):
    st = svc.state(db, "WO-1")
    return svc.apply(db, "WO-1", action, "test correction", kw.pop("version", st["version"]), db.query(User).first(), dry_run=dry, **kw)


def _stage(db, name):
    return {s["stage"]: s for s in svc.state(db, "WO-1")["stages"]}[name]


def test_move_forward_to_fi_marks_earlier_stages_complete(db):
    _do(db, "place", target="FI")
    st = svc.state(db, "WO-1")
    assert st["current_stage"] == "FI" and st["status"] == "in_production"
    assert (_stage(db, "F1")["ok"], _stage(db, "F2")["ok"]) == (100, 100)
    assert (_stage(db, "FI")["ent"], _stage(db, "FI")["inproc"]) == (100, 100)
    assert _stage(db, "PACKING")["ent"] == 0
    assert db.query(DataCorrection).count() == 1


def test_bsr_ready_then_back_to_f2(db):
    _do(db, "place", target="BSR_READY")
    st = svc.state(db, "WO-1")
    assert st["status"] == "ready" and st["packing"]["ready"] == 100 and st["packing"]["status"] == "Ready-for-Dispatch"
    _do(db, "place", target="F2")
    st = svc.state(db, "WO-1")
    assert st["packing"] is None and st["current_stage"] == "F2"
    assert _stage(db, "F2")["inproc"] == 100 and _stage(db, "FI")["ent"] == 0 and _stage(db, "PACKING")["ent"] == 0
    assert db.query(PackingRecord).count() == 0


def test_recorded_rejections_are_kept_and_counts_stay_exact(db):
    f1 = db.query(StageWIP).filter(StageWIP.stage == "F1").first()
    f1.ok_qty, f1.rejected_qty, f1.inproc_qty = 0, 5, 95
    db.commit()
    _do(db, "place", target="FI")
    f1, f2, fi = _stage(db, "F1"), _stage(db, "F2"), _stage(db, "FI")
    assert (f1["ent"], f1["ok"], f1["rejected"]) == (100, 95, 5)
    assert (f2["ent"], f2["ok"]) == (95, 95) and fi["ent"] == 95 and fi["inproc"] == 95


def test_change_quantity_and_floor(db):
    _do(db, "set_quantity", new_qty=120)
    st = svc.state(db, "WO-1")
    assert st["quantity"] == 120 and _stage(db, "F1")["ent"] == 120 and all(s["target"] == 120 for s in st["stages"])
    _do(db, "place", target="FI")
    with pytest.raises(HTTPException) as e:
        _do(db, "set_quantity", new_qty=50)
    assert e.value.status_code == 422 and svc.state(db, "WO-1")["quantity"] == 120


def test_preview_changes_nothing_and_stale_version_refused(db):
    r = _do(db, "place", dry=True, target="FI")
    assert r["applied"] is False and r["changes"]
    assert svc.state(db, "WO-1")["current_stage"] == "F1" and db.query(DataCorrection).count() == 0
    with pytest.raises(HTTPException) as e:
        _do(db, "place", target="FI", version="stale")
    assert e.value.status_code == 409


def test_refusals(db):
    wo = db.query(WorkOrder).first()
    db.add(VendorDispatch(work_order_id=wo.id, dispatch_stage="F1", vendor_name="V", dc_number="DC-1", dispatched_qty=10,
                          received_qty=0, scrap_qty=0, status="AT_VENDOR"))
    db.commit()
    with pytest.raises(HTTPException) as e:
        _do(db, "place", target="FI")
    assert "vendor" in e.value.detail
    assert svc.state(db, "WO-1")["current_stage"] == "F1"
    with pytest.raises(HTTPException):
        _do(db, "place", target="NOPE")
    with pytest.raises(HTTPException):
        _do(db, "place", target="DISPATCH")


def test_moving_back_after_dispatch_reverses_the_dispatch_and_updates_accounts(db):
    from app.models.accounts import CustomerInvoice
    _do(db, "place", target="BSR_READY")
    wo = db.query(WorkOrder).first()
    db.add(Dispatch(work_order_id=wo.id, invoice_number="I-1", dispatched_qty=100, unit_price=1.0, total_invoice_value=100.0))
    db.add(CustomerInvoice(invoice_number="I-1", amount=100))
    pr = db.query(PackingRecord).first(); pr.dispatched_qty, pr.ready_for_dispatch_qty = 100, 0
    wo.status = WOStatus.DISPATCHED
    db.commit()
    r = _do(db, "place", target="FI")
    st = svc.state(db, "WO-1")
    assert st["current_stage"] == "FI" and st["packing"] is None and st["dispatches"] == [] and st["status"] == "in_production"
    assert db.query(Dispatch).count() == 0 and db.query(CustomerInvoice).count() == 0
    assert any("reversed" in n for n in r["notes"])


def test_moving_back_is_refused_only_when_a_payment_exists(db):
    from app.models.accounts import InvoicePayment
    from datetime import date
    _do(db, "place", target="BSR_READY")
    wo = db.query(WorkOrder).first()
    db.add(Dispatch(work_order_id=wo.id, invoice_number="I-2", dispatched_qty=100, unit_price=1.0, total_invoice_value=100.0))
    db.add(InvoicePayment(invoice_number="I-2", amount=50, received_date=date(2026, 12, 1)))
    pr = db.query(PackingRecord).first(); pr.dispatched_qty, pr.ready_for_dispatch_qty = 100, 0
    db.commit()
    with pytest.raises(HTTPException) as e:
        _do(db, "place", target="F2")
    assert e.value.status_code == 422 and "payment" in e.value.detail
    assert db.query(Dispatch).count() == 1 and svc.state(db, "WO-1")["packing"]["dispatched"] == 100
