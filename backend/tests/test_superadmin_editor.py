"""Super admin Data Editor: atomic, consistent, isolated edits; linked values adapt automatically."""
from datetime import date

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import require_super_admin
from app.core.database import Base
from app.models.accounts import CustomerInvoice, InvoicePayment
from app.models.data_correction import DataCorrection
from app.models.dispatch import Dispatch
from app.models.order import Customer, Order, OrderStatus, Part
from app.models.packing import PackingRecord
try:
    from app.models.sales_invoice import SalesInvoice
except ImportError:      # build without the tax-invoice generator
    SalesInvoice = None
from app.models.user import User, UserRole
from app.models.work_order import WORoute, WorkOrder
from app.services import superadmin_edit_service as svc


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
    wo = WorkOrder(wo_number="WO-1", order_id=order.id, physical_wo_qty=100, current_stage="PACKING")
    s.add(wo); s.flush()
    s.add(WORoute(work_order_id=wo.id, stage="PACKING", sequence=1, stage_target_qty=100))
    s.add(PackingRecord(work_order_id=wo.id, fi_approved_qty=100, available_for_packing=100, received_qty=100, packed_qty=100,
                        pending_qty=0, ready_for_dispatch_qty=60, dispatched_qty=40, status="Partially-Dispatched"))
    s.add(Dispatch(work_order_id=wo.id, invoice_number="INV-1", dispatched_qty=40, unit_price=10.0, total_invoice_value=400.0,
                   payment_status="UNPAID", paid_amount=0.0))
    s.add(CustomerInvoice(invoice_number="INV-1", amount=400))
    s.add(InvoicePayment(invoice_number="INV-1", amount=100, received_date=date(2026, 12, 1)))
    s.commit()
    yield s
    s.close()


def _edit(db, entity, rid, changes, dry=False, version=None):
    rec = svc.get_record(db, entity, rid)
    actor = db.query(User).first()
    return svc.apply_change(db, entity, rid, changes, "test correction", version or rec["version"], actor, dry_run=dry)


def _dispatch_id(db):
    return str(db.query(Dispatch).first().id)


def test_invoice_number_renames_everywhere(db):
    _edit(db, "dispatches", _dispatch_id(db), {"invoice_number": "INV-9"})
    assert db.query(Dispatch).first().invoice_number == "INV-9"
    assert db.query(CustomerInvoice).first().invoice_number == "INV-9"
    assert db.query(InvoicePayment).first().invoice_number == "INV-9"
    assert db.query(DataCorrection).count() == 1


def test_quantity_change_adapts_packing_value_and_accounts(db):
    r = _edit(db, "dispatches", _dispatch_id(db), {"dispatched_qty": 50})
    d, pr = db.query(Dispatch).first(), db.query(PackingRecord).first()
    assert d.dispatched_qty == 50 and d.total_invoice_value == 500.0
    assert pr.dispatched_qty == 50 and pr.ready_for_dispatch_qty == 50
    assert float(db.query(CustomerInvoice).first().amount) == 500.0
    assert any("recalculated" in c for c in r["cascades"])


def test_too_large_quantity_is_refused_and_nothing_changes(db):
    with pytest.raises(HTTPException) as e:
        _edit(db, "dispatches", _dispatch_id(db), {"dispatched_qty": 500})
    assert e.value.status_code == 422
    assert db.query(Dispatch).first().dispatched_qty == 40
    assert db.query(PackingRecord).first().ready_for_dispatch_qty == 60
    assert db.query(DataCorrection).count() == 0


def test_stale_version_is_refused(db):
    with pytest.raises(HTTPException) as e:
        _edit(db, "dispatches", _dispatch_id(db), {"remarks": "x"}, version="stale")
    assert e.value.status_code == 409


def test_dry_run_changes_nothing(db):
    r = _edit(db, "dispatches", _dispatch_id(db), {"dispatched_qty": 45}, dry=True)
    assert r["applied"] is False and r["changes"]["dispatched_qty"]["to"] == 45
    assert db.query(Dispatch).first().dispatched_qty == 40
    assert db.query(DataCorrection).count() == 0


def test_payment_status_follows_amount_paid(db):
    _edit(db, "dispatches", _dispatch_id(db), {"paid_amount": 400})
    assert db.query(Dispatch).first().payment_status == "PAID"


@pytest.mark.skipif(SalesInvoice is None, reason="tax-invoice generator not in this build")
def test_unique_clash_is_refused_atomically(db):
    cust = db.query(Customer).first()
    a = SalesInvoice(invoice_number="T-1", status="ISSUED", customer_id=cust.id)
    b = SalesInvoice(invoice_number="T-2", status="ISSUED", customer_id=cust.id)
    db.add_all([a, b]); db.commit()
    with pytest.raises(HTTPException) as e:
        _edit(db, "sales_invoices", str(b.id), {"invoice_number": "T-1"})
    assert e.value.status_code == 409
    assert db.get(SalesInvoice, b.id).invoice_number == "T-2"


def test_type_and_reference_checks(db):
    with pytest.raises(HTTPException):
        _edit(db, "dispatches", _dispatch_id(db), {"dispatched_qty": "abc"})
    with pytest.raises(HTTPException):
        _edit(db, "dispatches", _dispatch_id(db), {"work_order_id": "11111111-1111-1111-1111-111111111111"})
    with pytest.raises(HTTPException):
        _edit(db, "dispatches", _dispatch_id(db), {"id": "x"})


def test_ledgers_and_secrets_cannot_be_edited(db):
    with pytest.raises(HTTPException):
        svc.describe_entity("audit_logs")
    with pytest.raises(HTTPException):
        _edit(db, "users", str(db.query(User).first().id), {"hashed_password": "x"})
    with pytest.raises(HTTPException):
        _edit(db, "users", str(db.query(User).first().id), {"is_super_admin": False})


def test_only_super_admin_passes_the_guard():
    plain = User(full_name="A", email="a@x.com", hashed_password="x", role=UserRole.ADMIN, is_super_admin=False)
    ceo = User(full_name="C", email="c@x.com", hashed_password="x", role=UserRole.CEO, is_super_admin=True)
    boss = User(full_name="B", email="b@x.com", hashed_password="x", role=UserRole.ADMIN, is_super_admin=True)
    for u in (plain, ceo):
        with pytest.raises(HTTPException) as e:
            require_super_admin(u)
        assert e.value.status_code == 403
    assert require_super_admin(boss) is boss


def test_moving_one_shipment_keeps_the_other_on_the_old_invoice(db):
    wo = db.query(WorkOrder).first()
    db.add(Dispatch(work_order_id=wo.id, invoice_number="INV-1", dispatched_qty=10, unit_price=10.0, total_invoice_value=100.0))
    pr = db.query(PackingRecord).first(); pr.dispatched_qty = 50; pr.ready_for_dispatch_qty = 50
    db.query(CustomerInvoice).first().amount = 500
    db.commit()
    first = db.query(Dispatch).filter(Dispatch.dispatched_qty == 40).first()
    _edit(db, "dispatches", str(first.id), {"invoice_number": "INV-2"})
    nums = sorted(d.invoice_number for d in db.query(Dispatch).all())
    assert nums == ["INV-1", "INV-2"]
    inv = {c.invoice_number: float(c.amount) for c in db.query(CustomerInvoice).all()}
    assert inv == {"INV-1": 100.0, "INV-2": 400.0}
    assert db.query(InvoicePayment).first().invoice_number == "INV-1"   # payment stays with the old invoice


def test_search_everything_finds_records_across_tables(db):
    res = svc.search_all(db, "INV-1")
    tables = {r["entity"] for r in res}
    assert {"dispatches", "customer_invoices", "invoice_payments"} <= tables
    with pytest.raises(HTTPException):
        svc.search_all(db, "x")
