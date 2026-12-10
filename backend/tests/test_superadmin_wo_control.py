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


def test_change_quantity_up_and_below_what_was_produced(db):
    _do(db, "set_quantity", new_qty=120)
    st = svc.state(db, "WO-1")
    assert st["quantity"] == 120 and _stage(db, "F1")["ent"] == 120 and all(s["target"] == 120 for s in st["stages"])
    _do(db, "place", target="FI")
    _do(db, "set_quantity", new_qty=110)            # demand dropped below what is already at FI: counts are trimmed, not refused
    st = svc.state(db, "WO-1")
    assert st["quantity"] == 110 and _stage(db, "F1")["ent"] == 110 and _stage(db, "FI")["ent"] == 110
    assert _stage(db, "FI")["inproc"] == 110 and _stage(db, "F2")["ok"] == 110


def test_merged_work_order_quantity_follows_the_oars(db):
    from app.models.work_order import WorkOrderOARAllocation
    wo = db.query(WorkOrder).first(); o1 = db.query(Order).first()
    cust = db.query(Customer).first(); part = db.query(Part).first()
    o2 = Order(customer_id=cust.id, part_id=part.id, customer_po="PO-2", po_qty=40, status=OrderStatus.ACCEPT, oar_number="OAR-2")
    db.add(o2); db.flush()
    db.add_all([WorkOrderOARAllocation(work_order_id=wo.id, order_id=o1.id, allocated_qty=60),
                WorkOrderOARAllocation(work_order_id=wo.id, order_id=o2.id, allocated_qty=40)])
    db.commit()
    assert svc.state(db, "WO-1")["merged"] is True
    _do(db, "set_quantity", new_qty=95)             # the last OAR gives up the 5
    got = {a["oar"] or a["order_id"]: a["qty"] for a in svc.state(db, "WO-1")["allocations"]}
    assert sorted(got.values()) == [35, 60]
    # explicit split
    st = svc.state(db, "WO-1")
    _do(db, "set_quantity", new_qty=90, allocations={st["allocations"][0]["order_id"]: 50, st["allocations"][1]["order_id"]: 40})
    assert sorted(a["qty"] for a in svc.state(db, "WO-1")["allocations"]) == [40, 50]
    with pytest.raises(HTTPException):
        _do(db, "set_quantity", new_qty=80, allocations={st["allocations"][0]["order_id"]: 50, st["allocations"][1]["order_id"]: 40})
    _do(db, "place", target="FI")                   # merged work orders can be moved too
    assert svc.state(db, "WO-1")["current_stage"] == "FI"


def _trip_wo(db):
    wo = db.query(WorkOrder).first()
    f1 = db.query(StageWIP).filter(StageWIP.stage == "F1").first()
    f1.ok_qty, f1.inproc_qty = 100, 0
    f2 = db.query(StageWIP).filter(StageWIP.stage == "F2").first()
    f2.ent_qty, f2.inproc_qty = 100, 100
    db.add(VendorDispatch(work_order_id=wo.id, dispatch_stage="F2", source_state="UNPROCESSED", vendor_name="V", dc_number="DC-9",
                          dispatched_qty=100, received_qty=40, scrap_qty=0, status="PARTIALLY_RECEIVED"))
    db.commit()


def test_placing_beyond_the_vendor_gate_receives_the_pieces_in_oms(db):
    _trip_wo(db)
    _do(db, "place", target="FI")                   # FI is after F2: the 60 still at the vendor are received in OMS
    f2, fi = _stage(db, "F2"), _stage(db, "FI")
    assert fi["inproc"] == 100 and fi["ent"] == 100
    assert (f2["ent"], f2["ok"], f2["inproc"], f2["onhand"]) == (100, 100, 0, 0)
    trip = svc.state(db, "WO-1")["vendor_trips"][0]
    assert trip["status"] == "RECEIVED" and trip["at_vendor"] == 0 and trip["received"] == 100


def test_pieces_stay_at_the_vendor_when_placed_at_the_vendor_gate(db):
    _trip_wo(db)
    _do(db, "place", target="F2")                   # same gate the trip left from: the pieces are still out
    assert svc.state(db, "WO-1")["vendor_trips"][0]["at_vendor"] == 60
    assert _stage(db, "F2")["ent"] == 100


def test_quantity_and_stage_can_be_changed_together(db):
    _do(db, "set_quantity", new_qty=120, target="FI")
    st = svc.state(db, "WO-1")
    assert st["quantity"] == 120 and st["current_stage"] == "FI" and _stage(db, "FI")["inproc"] == 120
    _do(db, "place", target="F2", new_qty=90)       # same thing from the other side
    st = svc.state(db, "WO-1")
    assert st["quantity"] == 90 and st["current_stage"] == "F2" and _stage(db, "F2")["inproc"] == 90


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


def test_payment_blocks_moving_back_unless_removal_is_chosen(db):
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
    assert e.value.status_code == 409 and "payments" in e.value.detail
    assert db.query(Dispatch).count() == 1
    r = _do(db, "place", target="F2", force_payments=True)
    assert db.query(Dispatch).count() == 0 and db.query(InvoicePayment).count() == 0
    assert any("removed together" in n for n in r["notes"])


def test_changing_quantity_keeps_the_work_order_at_its_stage(db):
    _do(db, "place", target="FI")
    _do(db, "set_quantity", new_qty=120)            # up: the extra pieces stay at FI, not back at F1
    st = svc.state(db, "WO-1")
    assert st["quantity"] == 120 and st["current_stage"] == "FI"
    assert (_stage(db, "FI")["ent"], _stage(db, "FI")["inproc"]) == (120, 120)
    assert (_stage(db, "F1")["ent"], _stage(db, "F1")["ok"], _stage(db, "F1")["inproc"]) == (120, 120, 0)
    assert _stage(db, "F2")["ok"] == 120
    _do(db, "set_quantity", new_qty=95)             # down: still all at FI
    st = svc.state(db, "WO-1")
    assert st["current_stage"] == "FI" and _stage(db, "FI")["inproc"] == 95 and _stage(db, "F1")["inproc"] == 0


def test_changing_quantity_keeps_a_bsr_work_order_in_bsr(db):
    _do(db, "place", target="BSR_READY")
    _do(db, "set_quantity", new_qty=130)
    st = svc.state(db, "WO-1")
    assert st["status"] == "ready" and st["packing"]["ready"] == 130 and st["packing"]["dispatched"] == 0
    assert _stage(db, "F1")["inproc"] == 0


def test_a_work_order_still_at_f1_behaves_as_before(db):
    _do(db, "set_quantity", new_qty=120)
    st = svc.state(db, "WO-1")
    assert st["current_stage"] == "F1" and _stage(db, "F1")["inproc"] == 120
