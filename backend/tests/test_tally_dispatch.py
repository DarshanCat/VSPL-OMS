"""Tally dispatch script: planning rules, shortfall handling, no-WO matching, idempotent apply."""
import datetime as dt
import importlib.util
import os
import uuid

import openpyxl
import pytest

import app.models  # noqa: F401
from app.core.database import Base, SessionLocal, engine
from app.models.dispatch import Dispatch
from app.models.order import Customer, Order, OrderStatus, Part
from app.models.packing import PackingRecord
from app.models.work_order import WORoute, WOStatus, WorkOrder
from app.services.dispatch_service import DispatchService

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "..", "scripts", "tally_dispatch.py")
spec = importlib.util.spec_from_file_location("tally_dispatch", SCRIPT)
td = importlib.util.module_from_spec(spec)
spec.loader.exec_module(td)


@pytest.fixture(autouse=True)
def _db():
    # This test dispatches stock, so it must not run against a database you care about. Point DATABASE_URL at a
    # throw-away SQLite file:  DATABASE_URL=sqlite:///tmp_tally.db python -m pytest tests/test_tally_dispatch.py
    if not os.environ.get("DATABASE_URL"):
        pytest.skip("set DATABASE_URL to a throw-away database to run this test")
    Base.metadata.create_all(bind=engine)


def _wo(db, tag, cust_name, part_no, cust_part, ready, po="PO1"):
    cust = db.query(Customer).filter(Customer.name == cust_name).first() or Customer(name=cust_name, customer_code=f"C{uuid.uuid4().hex[:6]}")
    part = db.query(Part).filter(Part.part_number == part_no).first() or Part(part_number=part_no, description=cust_part)
    db.add_all([x for x in (cust, part) if x.id is None])
    db.flush()
    o = Order(oar_number=f"OAR-{tag}", customer_id=cust.id, part_id=part.id, customer_po=po, po_qty=ready,
              status=OrderStatus.ACCEPT, customer_part_number=cust_part)
    db.add(o)
    db.flush()
    wo = WorkOrder(wo_number=f"WO-{tag}", order_id=o.id, physical_wo_qty=ready, current_stage="PACKING",
                   status=WOStatus.IN_PRODUCTION)
    db.add(wo)
    db.flush()
    db.add(WORoute(work_order_id=wo.id, stage="PACKING", sequence=1, stage_target_qty=ready))
    db.add(PackingRecord(work_order_id=wo.id, packed_qty=ready, ready_for_dispatch_qty=ready, status="Ready-for-Dispatch"))
    db.commit()


def _xlsx(path, rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Sales Register"])
    ws.append(["Date", "Particulars", "Voucher Type", "Voucher No.", "Narration", "Order No. & Date", "Terms of Payment",
               "Other References", "Terms of Delivery", "Quantity", "Value"])
    for r in rows:
        ws.append(r)
    ws.append([None, "Grand Total", "", "", "", "", "", "", "", None, 1])
    wb.save(path)


def test_plan_and_apply(tmp_path):
    n = str(uuid.uuid4().int)[:5]
    db = SessionLocal()
    _wo(db, f"{n}1", "Ace Designers Ltd.-Machining Center Division", f"P-{n}1", "35000377 CCC37-600126", 10)
    _wo(db, f"{n}2", "PMC Hydraulics Pvt Ltd", f"P-{n}2", "1235013", 20)
    _wo(db, f"{n}3", "PMC Hydraulics Pvt Ltd", f"P-{n}2", "1235013", 20)
    db.close()

    d = dt.datetime(2026, 11, 5)
    f = str(tmp_path / "s.xlsx")
    _xlsx(f, [
        # WO in narration, Tally shows 12 but only 10 ready -> dispatch 10, shortfall 2
        [d, "ACE Designers Limited, Bangalore", "GST SALES", f"T{n}A", f"WO-{n}1-12", "", "", "", "", 12, 1200],
        [None, "35000377 CCC37-600126", "", "", "", "", "", "", "", 12, 1200],
        # no WO: customer + part, 35 pcs across two WOs of the same part (oldest first)
        [d, "PMC HYDRAULICS Pvt Ltd.,", "GST SALES", f"T{n}B", "", "", "", "", "", 35, 3500],
        [None, "1235013 (50.8X38.1X25.4)+0.5", "", "", "", "", "", "", "", 35, 3500],
        # WO named without a quantity: the line gives the quantity
        [d, "PMC HYDRAULICS Pvt Ltd.,", "GST SALES", f"T{n}D", f"WO-{n}3", "", "", "", "", 5, 500],
        [None, "1235013 (50.8X38.1X25.4)+0.5", "", "", "", "", "", "", "", 5, 500],
        # no WO, unknown part -> reported, not guessed
        [d, "PMC HYDRAULICS Pvt Ltd.,", "GST SALES", f"T{n}C", "", "", "", "", "", 5, 50],
        [None, "9999999 (ZZZ)", "", "", "", "", "", "", "", 5, 50],
    ])
    vouchers = td.parse_register(f)
    assert [v["voucher"] for v in vouchers] == [f"T{n}A", f"T{n}B", f"T{n}D", f"T{n}C"]

    db = SessionLocal()
    plan, issues = td.build_plan(vouchers, DispatchService.get_dispatch_queue(db))
    mine = [p for p in plan if p["voucher"].startswith(f"T{n}")]
    a = next(p for p in mine if p["voucher"] == f"T{n}A")
    assert (a["tally_qty"], a["dispatch_qty"], a["shortfall"], a["unit_price"]) == (12, 10, 2, 100.0)
    b = [p for p in mine if p["voucher"] == f"T{n}B"]
    assert [(p["wo"], p["dispatch_qty"]) for p in b] == [(f"WO-{n}2", 20), (f"WO-{n}3", 15)]
    dd = [p for p in mine if p["voucher"] == f"T{n}D"]
    assert [(p["wo"], p["dispatch_qty"], p["matched_by"]) for p in dd] == [(f"WO-{n}3", 5, "WO in narration, qty from line")]
    assert any(i["voucher"] == f"T{n}C" and "no work order" in i["why"] for i in issues)
    assert db.query(Dispatch).filter(Dispatch.invoice_number.like(f"T{n}%")).count() == 0  # dry run wrote nothing

    td.apply_plan(db, plan)
    done = {(p["voucher"], p["wo"]): p for p in plan if p["voucher"].startswith(f"T{n}")}
    assert done[(f"T{n}A", f"WO-{n}1")]["status"] == "DISPATCHED"
    pr = db.query(PackingRecord).join(WorkOrder).filter(WorkOrder.wo_number == f"WO-{n}1").one()
    assert (pr.ready_for_dispatch_qty, pr.dispatched_qty) == (0, 10)
    d1 = db.query(Dispatch).filter(Dispatch.invoice_number == f"T{n}A").one()
    assert d1.dispatch_date.date() == dt.date(2026, 11, 5) and d1.unit_price == 100.0

    # second run of the same file: nothing is dispatched twice
    posted = {r[0] for r in db.query(Dispatch.invoice_number).filter(Dispatch.client_request_id.like("TALLY-%")).all()}
    plan2, _ = td.build_plan(vouchers, DispatchService.get_dispatch_queue(db), posted)
    assert {p["status"] for p in plan2 if p["voucher"].startswith(f"T{n}")} == {"ALREADY POSTED"}
    td.apply_plan(db, plan2)
    assert db.query(Dispatch).filter(Dispatch.invoice_number.like(f"T{n}%")).count() == 4
    db.close()


def test_pack_then_dispatch(tmp_path):
    n = str(uuid.uuid4().int)[:5]
    db = SessionLocal()
    _wo(db, f"{n}7", "Ace Designers Ltd.-Machining Center Division", f"P-{n}7", "35000377 CCC37-600126", 10)
    pr = db.query(PackingRecord).join(WorkOrder).filter(WorkOrder.wo_number == f"WO-{n}7").one()
    pr.ready_for_dispatch_qty, pr.pending_qty, pr.packed_qty = 0, 10, 0  # sent to Packing, not packed yet
    pr.fi_approved_qty = pr.available_for_packing = pr.received_qty = 10
    pr.status = "In-Packing"
    db.commit()
    db.close()

    f = str(tmp_path / "p.xlsx")
    _xlsx(f, [[dt.datetime(2026, 11, 9), "ACE Designers Limited, Bangalore", "GST SALES", f"T{n}P", f"WO-{n}7-10", "", "", "", "", 10, 1000],
              [None, "35000377 CCC37-600126", "", "", "", "", "", "", "", 10, 1000]])
    vouchers = td.parse_register(f)
    db = SessionLocal()
    # without --pack nothing is ready, so nothing can be dispatched
    plan0, _ = td.build_plan(vouchers, DispatchService.get_dispatch_queue(db), frozenset())
    assert plan0[0]["dispatch_qty"] == 0
    plan, _ = td.build_plan(vouchers, td.packable_queue(db), frozenset())
    assert plan[0]["dispatch_qty"] == 10
    td.apply_plan(db, plan, pack=True)
    assert plan[0]["status"] == "PACKED + DISPATCHED", plan[0]["status"]
    pr = db.query(PackingRecord).join(WorkOrder).filter(WorkOrder.wo_number == f"WO-{n}7").one()
    assert (pr.pending_qty, pr.ready_for_dispatch_qty, pr.dispatched_qty) == (0, 0, 10)
    db.close()


def test_no_wo_line_matches_on_po_and_part(tmp_path):
    n = str(uuid.uuid4().int)[:5]
    db = SessionLocal()
    _wo(db, f"{n}8", "Some Other Company Name", f"P-{n}8", "7777777 ZZ-TOOL", 12, po="4500123456")
    _wo(db, f"{n}9", "Some Other Company Name", f"P-{n}9", "7777777 ZZ-TOOL", 12, po="4599999999")
    db.close()
    f = str(tmp_path / "q.xlsx")
    _xlsx(f, [[dt.datetime(2026, 11, 10), "ABC Industries Ltd, Bangalore", "GST SALES", f"T{n}Q", "", "4500123456 dt.5-Nov-26", "", "", "", 7, 700],
              [None, "7777777 ZZ-TOOL", "", "", "", "", "", "", "", 7, 700]])
    db = SessionLocal()
    plan, issues = td.build_plan(td.parse_register(f), DispatchService.get_dispatch_queue(db), frozenset())
    assert [(p["wo"], p["dispatch_qty"], p["matched_by"]) for p in plan] == [(f"WO-{n}8", 7, "PO + part")], (plan, issues)
    db.close()


def test_generic_first_word_does_not_match_two_parts():
    from types import SimpleNamespace as NS
    a = NS(customer_part_number="BARREL P1M054 03E-98036-0", part_number="SMX4", part_name="BARREL P1M054 03E-98036-0")
    b = NS(customer_part_number="BARREL P1M045 03E-98035-0", part_number="SMX3", part_name="BARREL P1M045 03E-98035-0")
    assert td.part_matches("BARREL P1M054 03E-98036-0", a) and not td.part_matches("BARREL P1M054 03E-98036-0", b)
