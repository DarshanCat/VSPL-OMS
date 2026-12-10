"""Part Tracker (GET /api/v1/tracking/part): where each open order of a part is, read-only."""
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_current_user
from app.core.database import Base, get_db
from app.main import app
from app.models.dispatch import Dispatch
from app.models.order import Customer, Order, OrderStatus, Part
from app.models.packing import PackingRecord
from app.models.production_movement import StageWIP
from app.models.user import User, UserRole
from app.models.vendor import VendorDispatch
from app.models.work_order import WORoute, WorkOrder
from app.services.part_tracker_service import search_part

ROUTE = ["F1", "F2", "F3", "SP", "FI", "PACKING", "BSR", "DISPATCH"]
TODAY = date(2026, 6, 1)


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    s = sessionmaker(bind=engine, autoflush=False)()
    yield s
    s.close()


def mk_wo(db, order, no, qty, stage="F2", wips=None, **kw):
    wo = WorkOrder(wo_number=no, order_id=order.id, physical_wo_qty=qty, current_stage=stage, **kw)
    db.add(wo)
    db.flush()
    for i, st in enumerate(ROUTE, 1):
        db.add(WORoute(work_order_id=wo.id, stage=st, sequence=i, stage_target_qty=qty))
    for st, (inproc, onhand) in (wips or {}).items():
        db.add(StageWIP(work_order_id=wo.id, stage=st, inproc_qty=inproc, onhand_qty=onhand,
                        available_wip=inproc + onhand))
    db.flush()
    return wo


@pytest.fixture()
def data(db):
    cust = Customer(name="Acme Pumps", customer_code="ACM")
    part = Part(part_number="ACM7")
    other = Part(part_number="ACM8")
    db.add_all([cust, part, other])
    db.flush()

    def order(po, qty, p=part, **kw):
        o = Order(customer_id=cust.id, part_id=p.id, customer_po=po, po_qty=qty, status=OrderStatus.ACCEPT,
                  oar_number=f"OAR-{po}", **kw)
        db.add(o)
        db.flush()
        return o
    d = {"cust": cust, "part": part}
    # 1: overdue, 100 pcs: 40 at F2 (of which 15 at a vendor), 20 awaiting pack, 10 ready, 5 shipped
    o1 = order("PO1", 100, customer_part_number="CP-77", commitment_date=TODAY - timedelta(days=3),
               delivery_date=TODAY + timedelta(days=30))
    d["wo1"] = mk_wo(db, o1, "WO-T1", 100, stage="F2", wips={"F2": (10, 30), "F1": (0, 0)})
    db.add(VendorDispatch(work_order_id=d["wo1"].id, dispatch_stage="F2", vendor_name="Vend X", dc_number="DC1",
                          dispatched_qty=20, received_qty=5, status="PARTIALLY_RECEIVED"))
    db.add(PackingRecord(work_order_id=d["wo1"].id, pending_qty=20, ready_for_dispatch_qty=10, packed_qty=15))
    db.add(Dispatch(work_order_id=d["wo1"].id, dispatched_qty=5))
    # 2: revised commitment overrides commitment, 4 days left
    o2 = order("PO2", 50, commitment_date=TODAY - timedelta(days=10), revised_commitment_date=TODAY + timedelta(days=4))
    d["wo2"] = mk_wo(db, o2, "WO-T2", 50, stage="F1", wips={"F1": (50, 0)})
    # 3: fully dispatched -> hidden unless include_closed
    o3 = order("PO3", 10, commitment_date=TODAY + timedelta(days=60))
    d["wo3"] = mk_wo(db, o3, "WO-T3", 10, stage="DISPATCH")
    db.add(Dispatch(work_order_id=d["wo3"].id, dispatched_qty=10))
    # 4: open OAR with no WO yet, no date
    d["o4"] = order("PO4", 25)
    # a different part must never leak in
    order("PO9", 5, p=other)
    db.commit()
    return d


def test_row_per_wo_and_oar_with_locations(db, data):
    res = search_part(db, "ACM7", today=TODAY)
    rows = {r["wo_number"]: r for r in res["rows"]}
    assert set(rows) == {"WO-T1", "WO-T2"}  # no-WO OAR, dispatched WO3 and the other part are excluded
    r1 = rows["WO-T1"]
    where = {(w["stage"], w["kind"]): w["qty"] for w in r1["where"]}
    # F2 holds 10+30=40, of which 15 (20 sent - 5 back) are out at the vendor
    assert where[("F2", "IN_HOUSE")] == 25 and where[("F2", "VENDOR")] == 15
    assert where[("PACKING", "AWAITING_PACKING")] == 20
    assert where[("BSR", "READY_TO_DISPATCH")] == 10 and where[("DISPATCH", "DISPATCHED")] == 5
    assert r1["dispatched_qty"] == 5 and r1["remaining_qty"] == 95
    assert r1["primary_location"]["stage"] == "F2"
    assert r1["customer_part_number"] == "CP-77" and r1["customer_po"] == "PO1" and r1["order_qty"] == 100


def test_dates_and_health(db, data):
    rows = {r["wo_number"]: r for r in search_part(db, "ACM7", today=TODAY)["rows"]}
    assert rows["WO-T1"]["health"] == "OVERDUE" and rows["WO-T1"]["days_left"] == -3
    assert rows["WO-T1"]["effective_date_source"] == "commitment"
    assert rows["WO-T2"]["effective_date_source"] == "revised_commitment" and rows["WO-T2"]["days_left"] == 4
    assert rows["WO-T2"]["health"] == "DUE_SOON"
    # most urgent first
    assert [r["health"] for r in search_part(db, "ACM7", today=TODAY)["rows"]][0] == "OVERDUE"


def test_include_closed_and_internal_only_search(db, data):
    res = search_part(db, "ACM7", include_closed=True, today=TODAY)
    assert {r["wo_number"] for r in res["rows"] if r["wo_number"]} == {"WO-T1", "WO-T2", "WO-T3"}
    assert [r for r in res["rows"] if r["wo_number"] == "WO-T3"][0]["health"] == "DONE"
    assert search_part(db, "cp-77", today=TODAY)["rows"] == []  # customer part numbers are not searched
    assert [p["part_number"] for p in search_part(db, "acm7", today=TODAY)["parts"]] == ["ACM7"]  # case-insensitive
    assert search_part(db, "NOPE", today=TODAY)["rows"] == []


def test_read_only_and_summary(db, data):
    before = db.query(StageWIP).count(), db.query(VendorDispatch).count()
    s = search_part(db, "ACM7", today=TODAY)["summary"]
    assert (s["overdue"], s["due_soon"], s["no_date"]) == (1, 1, 0) and s["at_vendor_qty"] == 15
    assert (db.query(StageWIP).count(), db.query(VendorDispatch).count()) == before


def _client(db, role):
    user = User(full_name="u", email=f"{role.value}@t.test", hashed_password="x", role=role)
    db.add(user)
    db.commit()
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: user
    return TestClient(app)


def test_endpoint_roles_and_permissions(db, data):
    try:
        ok = _client(db, UserRole.PLANNER).get("/api/v1/tracking/part", params={"q": "ACM7"})
        assert ok.status_code == 200 and len(ok.json()["rows"]) == 2
        perms = ok.json()["permissions"]
        assert perms["edit_wo"] is True and perms["dispatch"] is False and "generate_wo" not in perms
        assert _client(db, UserRole.F1_SUPERVISOR).get("/api/v1/tracking/part", params={"q": "ACM7"}).status_code == 403
        assert _client(db, UserRole.ACCOUNTS).get("/api/v1/tracking/part", params={"q": "ACM7"}).status_code == 403
        assert _client(db, UserRole.DISPATCH_MANAGER).get("/api/v1/tracking/part", params={"q": "ACM7"}).json()["permissions"]["dispatch"] is True
    finally:
        app.dependency_overrides.clear()


def test_fi_pieces_already_in_packing_are_not_double_counted(db, data):
    o = db.query(Order).filter(Order.customer_po == "PO2").one()
    wo = mk_wo(db, o, "WO-T5", 50, stage="FI", wips={"FI": (50, 0)})
    db.add(PackingRecord(work_order_id=wo.id, pending_qty=50, ready_for_dispatch_qty=0, packed_qty=0))
    db.commit()
    r = [x for x in search_part(db, "ACM7", today=TODAY)["rows"] if x["wo_number"] == "WO-T5"][0]
    assert [(w["stage"], w["qty"]) for w in r["where"]] == [("PACKING", 50)]


@pytest.mark.parametrize("role", [
    UserRole.PLANNER, UserRole.SALES, UserRole.PRODUCTION_MANAGER, UserRole.ADMIN, UserRole.CEO,
    UserRole.F1_MANAGER, UserRole.F2_MANAGER, UserRole.F3_MANAGER, UserRole.SP_MANAGER, UserRole.FI_MANAGER,
    UserRole.PACKING_MANAGER, UserRole.DISPATCH_MANAGER,
])
def test_planner_sales_and_managers_can_view(db, data, role):
    try:
        assert _client(db, role).get("/api/v1/tracking/part", params={"q": "ACM7"}).status_code == 200
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize("role", [
    UserRole.SCM, UserRole.DISPATCH, UserRole.ENGINEERING, UserRole.DATA_ANALYST, UserRole.STORE, UserRole.QA,
    UserRole.ACCOUNTS, UserRole.F1_SUPERVISOR, UserRole.PACKING_SUPERVISOR, UserRole.DISPATCH_SUPERVISOR, UserRole.OPERATOR,
])
def test_everyone_else_is_blocked(db, data, role):
    try:
        assert _client(db, role).get("/api/v1/tracking/part", params={"q": "ACM7"}).status_code == 403
    finally:
        app.dependency_overrides.clear()


def test_a_short_name_finds_every_part_that_contains_it(db):
    """Typing just "wdb" must list every WDB part and its work orders, not only the first few parts."""
    cust = Customer(name="WDB Customer", customer_code="WDB")
    db.add(cust)
    db.flush()
    for n in range(1, 41):
        p = Part(part_number=f"WDB{n}")
        db.add(p)
        db.flush()
        o = Order(customer_id=cust.id, part_id=p.id, customer_po=f"PO{n}", po_qty=10, status=OrderStatus.ACCEPT, oar_number=f"OAR-W{n}")
        db.add(o)
        db.flush()
        mk_wo(db, o, f"WO-W{n}", 10, stage="F1", wips={"F1": (10, 0)})
    db.commit()
    res = search_part(db, "wdb", today=TODAY)
    assert len(res["parts"]) == 40
    assert len({r["wo_number"] for r in res["rows"]}) == 40
