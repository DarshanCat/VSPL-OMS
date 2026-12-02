"""Partial PO matching: a PO that covers only part of a schedule (e.g. 35 of 100)."""
import pytest
from fastapi.testclient import TestClient

from app.core.rate_limit import limiter
from app.main import app
import tests.test_po_schedule_master_data as T


@pytest.fixture
def client():
    limiter.reset()
    with TestClient(app) as c:
        yield c


def _setup(client, qty=100):
    h = T._auth(T._login(client))
    c = T._create_customer(client, h)
    s = T._create_schedule(client, h, c["customer_code"], qty=qty)
    r = T._intake_schedule_oar(client, h, c["customer_code"], c["name"], s)
    assert r.status_code == 200, r.text
    return h, c, s, r.json()["oar_number"]


def _po(client, h, c, s, qty):
    po = T._create_po(client, h, c["customer_code"], [{"part_number": s["part_number"], "po_qty": qty}])
    return po["lines"][0]["id"]


def _match(client, h, line, s, **kw):
    return client.post("/api/v1/po-matching/match", headers=h,
                       json={"po_line_id": line, "schedule_id": s["id"], **kw})


def _orders(schedule_id):
    from app.core.database import SessionLocal
    from app.models.order import Order
    db = SessionLocal()
    try:
        rows = db.query(Order).filter(Order.schedule_id == schedule_id).order_by(Order.oar_number).all()
        return [(o.oar_number, o.po_qty, o.po_line_id is not None, o.customer_po, o.oar_po_status) for o in rows]
    finally:
        db.close()


def _status(client, h, c, s):
    rows = client.get("/api/v1/masters/schedules", headers=h, params={"customer_code": c["customer_code"]}).json()
    return next(x["po_status"] for x in rows if x["id"] == s["id"])


def test_100_schedule_35_po_then_65_po(client):
    h, c, s, oar = _setup(client, 100)
    l1 = _po(client, h, c, s, 35)

    cand = client.get("/api/v1/po-matching/candidates", headers=h, params={"po_line_id": l1}).json()[0]
    assert (cand["remaining_qty"], cand["po_line_available_qty"], cand["match_qty"]) == (100, 35, 35)
    assert cand["quantity_match"] == "PO_BELOW_SCHEDULE"

    assert _match(client, h, l1, s).status_code == 409  # must acknowledge
    r = _match(client, h, l1, s, acknowledge_mismatch=True)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["matched_qty"] == 35 and body["remaining_qty"] == 65 and body["new_oar_number"]
    assert body["oar_number"] == oar  # the original OAR carries the PO
    assert _status(client, h, c, s) == "awaiting_po"  # schedule NOT closed

    rows = _orders(s["id"])
    assert sorted(q for _, q, _, _, _ in rows) == [35, 65]
    assert [r_ for r_ in rows if r_[2]][0][1] == 35  # matched OAR is 35
    assert [r_ for r_ in rows if not r_[2]][0][1] == 65  # remainder still awaiting PO

    # the 35-pc PO line is used up and cannot be matched again
    assert _match(client, h, l1, s, acknowledge_mismatch=True).status_code == 400

    # the 65-pc PO arrives later and matches the remainder exactly
    l2 = _po(client, h, c, s, 65)
    cand2 = client.get("/api/v1/po-matching/candidates", headers=h, params={"po_line_id": l2}).json()
    assert cand2 and cand2[0]["remaining_qty"] == 65 and cand2[0]["quantity_match"] == "EXACT"
    r2 = _match(client, h, l2, s)
    assert r2.status_code == 200, r2.text
    assert r2.json()["remaining_qty"] == 0
    assert _status(client, h, c, s) == "matched"
    assert all(linked for _, _, linked, _, _ in _orders(s["id"]))


def test_po_above_schedule_matches_schedule_and_keeps_extra_on_po(client):
    h, c, s, _ = _setup(client, 100)
    l1 = _po(client, h, c, s, 150)
    assert _match(client, h, l1, s).status_code == 409
    r = _match(client, h, l1, s, acknowledge_mismatch=True)
    assert r.status_code == 200, r.text
    assert r.json()["matched_qty"] == 100 and r.json()["remaining_qty"] == 0
    assert _status(client, h, c, s) == "matched"
    # the extra 50 is still available on the PO line for a second schedule
    s2 = T._create_schedule(client, h, c["customer_code"], qty=50)
    cand = client.get("/api/v1/po-matching/candidates", headers=h, params={"po_line_id": l1}).json()
    assert any(x["schedule_id"] == s2["id"] and x["po_line_available_qty"] == 50 and x["quantity_match"] == "EXACT" for x in cand)


def test_two_schedules_cannot_double_use_one_po_line(client):
    h, c, s, _ = _setup(client, 100)
    s2 = T._create_schedule(client, h, c["customer_code"], qty=100)
    l1 = _po(client, h, c, s, 35)
    assert _match(client, h, l1, s, acknowledge_mismatch=True).status_code == 200
    r = _match(client, h, l1, s2, acknowledge_mismatch=True)
    assert r.status_code == 400 and "no unused quantity" in r.text


def test_schedule_without_oar_partial_match_reduces_schedule(client):
    h = T._auth(T._login(client))
    c = T._create_customer(client, h)
    s = T._create_schedule(client, h, c["customer_code"], qty=100)  # no OAR yet
    l1 = _po(client, h, c, s, 35)
    r = _match(client, h, l1, s, acknowledge_mismatch=True)
    assert r.status_code == 200, r.text
    assert r.json()["remaining_qty"] == 65
    cand = client.get("/api/v1/po-matching/candidates", headers=h,
                      params={"po_line_id": _po(client, h, c, s, 65)}).json()
    assert cand[0]["remaining_qty"] == 65


def test_schedule_oar_cannot_dispatch_until_po_matched(client):
    import uuid
    from app.core.database import SessionLocal
    from app.models.order import Order
    from app.models.work_order import WorkOrder
    from app.models.packing import PackingRecord

    h, c, s, oar = _setup(client, 100)
    db = SessionLocal()
    try:
        order = db.query(Order).filter(Order.schedule_id == s["id"]).first()
        wo_number = f"WO-T{uuid.uuid4().hex[:6].upper()}-1"
        wo = WorkOrder(wo_number=wo_number, order_id=order.id, physical_wo_qty=100)
        db.add(wo)
        db.flush()
        db.add(PackingRecord(work_order_id=wo.id, fi_approved_qty=100, available_for_packing=0, received_qty=100,
                             packed_qty=100, pending_qty=0, ready_for_dispatch_qty=100, dispatched_qty=0, status="ready"))
        db.commit()
    finally:
        db.close()

    body = {"wo_number": wo_number, "invoice_number": f"INV-{uuid.uuid4().hex[:6]}", "dispatched_quantity": 10,
            "unit_price": 1.0, "payment_status": "UNPAID"}
    blocked = client.post("/api/v1/dispatch/ship", headers=h, json=body)
    assert blocked.status_code == 400, blocked.text
    assert "not matched to a customer PO" in blocked.text

    queue = client.get("/api/v1/dispatch/queue", headers=h).json()
    assert next(q for q in queue if q["wo_number"] == wo_number)["po_matched"] is False

    l1 = _po(client, h, c, s, 100)
    assert _match(client, h, l1, s).status_code == 200
    ok = client.post("/api/v1/dispatch/ship", headers=h, json={**body, "invoice_number": f"INV-{uuid.uuid4().hex[:6]}"})
    assert ok.status_code == 200, ok.text
