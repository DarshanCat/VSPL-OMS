"""Customer production schedule: one customer's OARs that have a Work Order, with commitment date and the planned /
actual finish of every stage."""
from datetime import date, datetime, timedelta
from io import BytesIO

from openpyxl import load_workbook

from app.models.order import Customer, Order, OrderStatus, Part
from app.models.production_movement import ProductionMovement
from app.models.work_order import WORoute, WorkOrder, WOStatus
from app.services import customer_schedule_service as svc
from test_setup_planning import ROUTE, T, d, env, mkwo, mksetup  # noqa: F401  (env is the shared fixture)


def _plan(offset):
    return {s: (d(offset + i), d(offset + i)) for i, s in enumerate(ROUTE)}


def test_only_the_customers_own_work_orders_with_their_dates_and_commitment(env):
    other = Customer(name="Other Ltd", customer_code="O1")
    env.db.add(other)
    env.db.commit()
    wo = mkwo(env, "WO-A", planned=_plan(1), commitment=d(30))
    stray = mkwo(env, "WO-B", planned=_plan(1), commitment=d(30))
    stray.order.customer_id = other.id
    env.db.commit()

    names = {c["customer"]: c["work_orders"] for c in svc.customers(env.db)}
    assert names == {"Cust": 1, "Other Ltd": 1}
    rep = svc.build(env.db, "cust")                                   # picker text is not case sensitive
    assert [r["wo_number"] for r in rep["rows"]] == ["WO-A"]
    r = rep["rows"][0]
    assert r["oar_numbers"] == ["OAR-WO-A"] and r["part_number"] == "P-1" and r["commitment_date"] == d(30).isoformat()
    assert [s["key"] for s in r["stages"]] == ROUTE
    assert r["stages"][0]["planned_end"] == d(1).isoformat() and r["completes_on"] == d(1 + len(ROUTE) - 1).isoformat()
    assert r["on_time"] is True


def test_late_when_the_plan_runs_past_the_commitment_and_stage_is_overdue(env):
    mkwo(env, "WO-L", planned=_plan(-10), commitment=d(-8))          # plan ends after the promise, and F1 is long past due
    r = svc.build(env.db, "Cust")["rows"][0]
    assert r["on_time"] is False and r["slip_days"] == (_plan(-10)["DISPATCH"][1] - d(-8)).days
    f1 = r["stages"][0]
    assert f1["done"] is False and f1["late_days"] == 10             # planned 10 days ago, still not complete


def test_actual_date_is_when_pieces_last_left_a_completed_stage(env):
    wo = mkwo(env, "WO-D", planned=_plan(-8), commitment=d(5))
    f1 = env.db.query(WORoute).filter(WORoute.work_order_id == wo.id, WORoute.stage == "F1").one()
    f1.stage_status = "Completed"
    env.db.add(ProductionMovement(movement_id="MOV-T1", work_order_id=wo.id, from_stage="F1", to_stage="F2", quantity_moved=10,
                                  movement_date=d(-5).isoformat(), production_type="IN_HOUSE", source_type="SYSTEM"))
    env.db.commit()
    s = svc.build(env.db, "Cust")["rows"][0]["stages"][0]
    assert s["done"] is True and s["actual_end"] == d(-5).isoformat() and s["late_days"] == 3    # planned -8, finished -5


def test_excel_has_p_and_a_under_each_stage_and_the_commitment_date(env):
    mkwo(env, "WO-X", planned=_plan(1), commitment=d(30))
    ws = load_workbook(BytesIO(svc.export(env.db, "Cust"))).active
    heads = [c.value for c in ws[4]]
    assert "Work order" in heads and "Committed delivery date" in heads and "F1" in heads
    assert heads[0] == "FIFO #" and [c.value for c in ws[5]][8:10] == ["P", "A"]
    row = [c.value for c in ws[6]]
    assert row[0] == 1 and row[2] == "WO-X" and row[8] == d(1).strftime("%d-%m")
    assert d(30).strftime("%d-%m-%Y") in row


def test_closed_work_orders_are_left_out_unless_asked_for(env):
    mkwo(env, "WO-O", planned=_plan(1), commitment=d(30))
    mkwo(env, "WO-C", planned=_plan(1), commitment=d(30), status=WOStatus.CLOSED)
    assert [r["wo_number"] for r in svc.build(env.db, "Cust")["rows"]] == ["WO-O"]
    assert len(svc.build(env.db, "Cust", include_closed=True)["rows"]) == 2


def test_filter_by_part_and_by_free_text(env):
    other = Part(part_number="P-2", description="CC-C37-200230")
    env.db.add(other)
    env.db.commit()
    mkwo(env, "WO-P1", planned=_plan(1), commitment=d(30))
    w2 = mkwo(env, "WO-P2", planned=_plan(1), commitment=d(30))
    w2.order.part_id = other.id
    env.db.commit()
    rep = svc.build(env.db, "Cust")
    assert rep["parts"] == ["P-1", "P-2"] and rep["count"] == 2
    assert [r["wo_number"] for r in svc.build(env.db, "Cust", part="p-2")["rows"]] == ["WO-P2"]
    assert [r["wo_number"] for r in svc.build(env.db, "Cust", q="c37 200230")["rows"]] == ["WO-P2"]      # customer part code
    assert [r["wo_number"] for r in svc.build(env.db, "Cust", q="oar-wo-p1")["rows"]] == ["WO-P1"]
    assert svc.build(env.db, "Cust", part="P-1")["parts"] == ["P-1", "P-2"]                                 # the picker keeps every part


def test_fifo_order_earliest_commitment_first_and_no_date_last(env):
    mkwo(env, "WO-L", planned=_plan(1), commitment=d(60))
    mkwo(env, "WO-N", planned=_plan(1), commitment=None)
    mkwo(env, "WO-E", planned=_plan(1), commitment=d(10))
    mkwo(env, "WO-M", planned=_plan(1), commitment=d(30))
    rows = svc.build(env.db, "Cust")["rows"]
    got = [(r["fifo"], r["wo_number"]) for r in rows]
    assert [w for _, w in got][:3] == ["WO-E", "WO-M", "WO-L"] and got[-1][1] == "WO-N"
    assert [n for n, _ in got] == [1, 2, 3, 4]
    # the rank is the same with a filter on
    only = svc.build(env.db, "Cust", q="wo-l")["rows"]
    assert [(r["fifo"], r["wo_number"]) for r in only] == [(3, "WO-L")]


def test_stage_columns_follow_the_flow_even_when_work_orders_list_them_differently(env):
    mkwo(env, "WO-A", stages=["F1", "F2", "FI", "PACKING", "DISPATCH"], planned=_plan(1), commitment=d(30))
    mkwo(env, "WO-B", stages=["F1", "F2", "F3", "SP", "FI", "PACKING", "DISPATCH"], planned=_plan(1), commitment=d(40))
    assert svc.build(env.db, "Cust")["stage_order"] == ["F1", "F2", "F3", "SP", "FI", "PACKING", "DISPATCH"]
