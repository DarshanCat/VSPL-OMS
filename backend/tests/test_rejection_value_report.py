"""Daily rejection value report (Accounts): pieces rejected x product price, by IST day. Admin + Accounts only."""
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.core.roles import REJECTION_VALUE_REPORT_ROLES
from app.models.master_data import POLine, POMaster
from app.models.mrb import MRBReview
from app.models.order import Customer, Order, OrderStatus, Part
from app.models.user import UserRole
from app.models.work_order import WorkOrder
from app.services.rejection_value_report_service import RejectionValueReportService as S


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    s = sessionmaker(bind=engine, autoflush=False)()
    cust = Customer(name="Acme", customer_code="AC")
    part = Part(part_number="P-1", description="Bracket")
    s.add_all([cust, part]); s.flush()
    po = POMaster(po_number="PO-1", customer_id=cust.id); s.add(po); s.flush()
    pol = POLine(po_id=po.id, part_id=part.id, po_qty=100, unit_price=50.0); s.add(pol); s.flush()
    order = Order(customer_id=cust.id, part_id=part.id, customer_po="PO-1", po_qty=100,
                  status=OrderStatus.ACCEPT, po_line_id=pol.id)
    s.add(order); s.flush()
    s.add(WorkOrder(wo_number="WO-1", order_id=order.id, physical_wo_qty=100, current_stage="F1"))
    s.commit()
    yield s
    s.close()


def _mrb(db, reviewed_at, **kw):
    wo = db.query(WorkOrder).first()
    base = dict(mrb_number=f"MRB-{db.query(MRBReview).count() + 1:05d}", work_order_id=wo.id, stage="F1",
                reported_ok_qty=8, reported_reject_qty=2, status="APPROVED", disposition="SCRAP",
                verified_reject_qty=2, reviewed_at=reviewed_at, reviewed_by_name="QA")
    base.update(kw)
    m = MRBReview(**base); db.add(m); db.commit()
    return m


D = date(2026, 12, 4)
NOON = datetime(2026, 12, 4, 6, 30, tzinfo=timezone.utc)


def test_value_is_pieces_times_po_line_price(db):
    _mrb(db, NOON, verified_reject_qty=3)
    r = S.build(db, D, D)
    assert r.total_pieces == 3 and r.total_value == 150.0 and r.unpriced_pieces == 0
    assert r.items[0].price_source == "PO_LINE" and r.items[0].unit_price == 50.0


def test_day_is_the_indian_plant_day(db):
    # 20:00 UTC on 3 Dec is 01:30 IST on 4 Dec -> belongs to 4 Dec
    _mrb(db, datetime(2026, 12, 3, 20, 0, tzinfo=timezone.utc))
    assert S.build(db, D, D).total_pieces == 2
    assert S.build(db, date(2026, 12, 3), date(2026, 12, 3)).total_pieces == 0


def test_pending_and_non_scrap_dispositions_are_excluded(db):
    _mrb(db, NOON, status="PENDING")
    _mrb(db, NOON, disposition="REWORK")
    _mrb(db, NOON, disposition="CONCESSION")
    assert S.build(db, D, D).total_pieces == 0


def test_rejected_ticket_counts_all_pieces(db):
    _mrb(db, NOON, status="REJECTED", reported_ok_qty=8, reported_reject_qty=2, verified_reject_qty=None)
    assert S.build(db, D, D).total_pieces == 10


def test_no_price_is_flagged_and_left_out_of_value(db):
    db.query(POLine).update({"unit_price": 0.0}); db.commit()
    _mrb(db, NOON)
    r = S.build(db, D, D)
    assert r.total_value == 0.0 and r.unpriced_pieces == 2 and r.items[0].price_source == "NONE"


def test_falls_back_to_latest_po_line_for_customer_and_part(db):
    o = db.query(Order).first(); o.po_line_id = None; db.commit()
    _mrb(db, NOON)
    r = S.build(db, D, D)
    assert r.items[0].price_source == "PO_MASTER" and r.total_value == 100.0


def test_csv_has_total_row(db):
    _mrb(db, NOON)
    csv_text = S.to_csv(S.build(db, D, D))
    assert "TOTAL" in csv_text and "MRB-00001" in csv_text


def test_only_admin_and_accounts_may_view():
    assert set(REJECTION_VALUE_REPORT_ROLES) == {UserRole.ADMIN, UserRole.ACCOUNTS}


def test_endpoint_is_role_guarded():
    """Router dependency rejects roles outside Admin/Accounts (checked on the dependency itself, no seeded logins needed)."""
    from types import SimpleNamespace
    from fastapi import HTTPException
    from app.api.deps import require_roles
    guard = require_roles(*REJECTION_VALUE_REPORT_ROLES)
    for role in (UserRole.STORE, UserRole.CEO, UserRole.SALES):
        with pytest.raises(HTTPException) as e:
            guard(user=SimpleNamespace(role=role))
        assert e.value.status_code == 403
    for role in (UserRole.ADMIN, UserRole.ACCOUNTS):
        assert guard(user=SimpleNamespace(role=role)).role == role


def test_excel_export_is_styled_workbook(db):
    import io
    from openpyxl import load_workbook
    from app.services.rejection_value_xlsx import build_xlsx
    _mrb(db, NOON, verified_reject_qty=3)
    wb = load_workbook(io.BytesIO(build_xlsx(S.build(db, D, D), generated_by="Accounts Desk")))
    month = f"Report {D.strftime('%b')}-{D.year}"
    assert wb.sheetnames == [month, "Summary", "By Day", "By Defect", "Rejection Details"]
    ws = wb["Rejection Details"]
    assert ws.freeze_panes == "A5" and ws["A4"].fill.fgColor.rgb.endswith("1E4E5C")
    assert ws["M5"].value == 150.0 and ws["J5"].value == 3
    assert wb["Summary"]["B8"].value == 150.0


def test_month_sheet_matches_the_familiar_sales_and_rejection_layout(db):
    import io
    from openpyxl import load_workbook
    from app.models.dispatch import Dispatch
    from app.services.rejection_value_xlsx import build_xlsx
    _mrb(db, NOON, verified_reject_qty=3)                      # 3 pcs x Rs 50 = Rs 150, stage F1
    wo = db.query(WorkOrder).first()
    db.add(Dispatch(work_order_id=wo.id, invoice_number="INV-X", dispatched_qty=10, unit_price=1000.0,
                    total_invoice_value=10000.0, dispatch_date=NOON))
    db.commit()
    rep = S.build(db, D, D)
    wb = load_workbook(io.BytesIO(build_xlsx(rep, monthly=S.monthly_figures(db, rep))))
    ws = wb[f"Report {D.strftime('%b')}-{D.year}"]
    assert ws["A1"].value.startswith("Sales Report") and ws["C1"].value == "Rejection Report"
    assert [ws.cell(row=2, column=c).value for c in (1, 2)] == ["Date", "Daily Sales"]
    heads = [str(ws.cell(row=2, column=c).value) for c in range(1, 10)]
    assert not any("Weekly" in h for h in heads)
    assert ws["C2"].value.startswith("F1") and ws["F2"].value.startswith("FI") and ws["G2"].value.startswith("Total")
    assert abs(ws["B3"].value - 0.1) < 1e-9                     # Rs 10,000 = 0.10 lakh
    assert abs(ws["C3"].value - 0.0015) < 1e-9                  # Rs 150 at F1 = 0.0015 lakh
    assert ws["G3"].value == "=SUM(C3:F3)"
