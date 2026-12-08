"""Dispatch Center report: shipments, invoices/payments, returns and the ready queue, by day and by month."""
import io
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
import app.models  # noqa: F401
from app.core.roles import DISPATCH_REPORT_ROLES
from app.models.accounts import InvoicePayment
from app.models.dispatch import Dispatch
from app.models.order import Customer, Order, OrderStatus, Part
from app.models.packing import PackingRecord
from app.models.user import UserRole
from app.models.work_order import WorkOrder
from app.services.dispatch_report_service import DispatchReportService as S

NOON = datetime(2026, 12, 4, 6, 30, tzinfo=timezone.utc)


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    s = sessionmaker(bind=engine, autoflush=False)()
    cust = Customer(name="Acme", customer_code="AC"); part = Part(part_number="P-1", description="Bracket")
    s.add_all([cust, part]); s.flush()
    order = Order(customer_id=cust.id, part_id=part.id, customer_po="PO-1", po_qty=100, status=OrderStatus.ACCEPT)
    s.add(order); s.flush()
    wo = WorkOrder(wo_number="WO-1", order_id=order.id, physical_wo_qty=100, current_stage="PACKING")
    s.add(wo); s.flush()
    s.add(PackingRecord(work_order_id=wo.id, fi_approved_qty=100, available_for_packing=100, received_qty=100, packed_qty=100,
                        pending_qty=0, ready_for_dispatch_qty=30, dispatched_qty=70, status="Partially-Dispatched"))
    s.add(Dispatch(work_order_id=wo.id, invoice_number="INV-1", dispatched_qty=40, unit_price=10.0, total_invoice_value=400.0, dispatch_date=NOON))
    s.add(Dispatch(work_order_id=wo.id, invoice_number="INV-2", dispatched_qty=30, unit_price=10.0, total_invoice_value=300.0,
                   dispatch_date=datetime(2026, 11, 20, 6, 0, tzinfo=timezone.utc)))
    s.add(InvoicePayment(invoice_number="INV-1", amount=150, received_date=date(2026, 12, 5)))
    s.commit()
    yield s
    s.close()


def test_totals_daily_monthly_and_collections(db):
    rep = S.build(db, date(2026, 11, 1), date(2026, 12, 31))
    T = rep["totals"]
    assert (T["shipments"], T["pieces"], T["value"]) == (2, 70, 700.0)
    assert [m["month"] for m in rep["monthly"]] == [11, 12] and [d["day"] for d in rep["daily"]] == [date(2026, 11, 20), date(2026, 12, 4)]
    assert (T["billed"], T["collected"], T["outstanding"]) == (700.0, 150.0, 550.0)
    inv = {i["invoice_number"]: i for i in rep["invoices"]}
    assert inv["INV-1"]["status"] == "PARTIAL" and inv["INV-2"]["status"] == "UNPAID"
    assert T["ready_pieces"] == 30


def test_range_is_respected(db):
    rep = S.build(db, date(2026, 12, 4), date(2026, 12, 4))
    assert rep["totals"]["shipments"] == 1 and rep["shipments"][0]["invoice_number"] == "INV-1"
    assert rep["totals"]["payments_count"] == 0       # the payment was on the 5th


def test_excel_has_the_report_sheets(db):
    from openpyxl import load_workbook
    from app.services.dispatch_report_xlsx import build_dispatch_xlsx
    wb = load_workbook(io.BytesIO(build_dispatch_xlsx(S.build(db, date(2026, 11, 1), date(2026, 12, 31)), "Tester")))
    assert wb.sheetnames == ["Summary", "Daily", "Monthly", "Dispatch Details", "Invoices & Payments", "Payments Received", "Customer Returns", "Ready for Dispatch"]
    assert wb["Daily"]["E5"].value in (300.0, 400.0)


def test_who_can_open_it():
    assert {UserRole.ADMIN, UserRole.SALES, UserRole.DISPATCH, UserRole.ACCOUNTS, UserRole.SCM} <= set(DISPATCH_REPORT_ROLES)
    assert UserRole.STORE not in DISPATCH_REPORT_ROLES
