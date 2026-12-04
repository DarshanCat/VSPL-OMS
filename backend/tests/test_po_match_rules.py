"""PO matching rules (Sales matches a received PO to the schedule agreement for the same customer and same part):

* a PO line that already has its OAR(s) is never offered to / matched with a schedule,
* a PO line can never be matched twice, also when the schedules have no OAR yet,
* the screen is told WHY a PO line cannot be matched,
* the PO Master / order intake availability is NOT changed by a match (raising the OAR for matched demand stays possible).
"""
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


def _ctx(client):
    h = T._auth(T._login(client))
    return h, T._create_customer(client, h)


def _schedule_with_oar(client, h, c, qty):
    s = T._create_schedule(client, h, c["customer_code"], qty=qty)
    r = T._intake_schedule_oar(client, h, c["customer_code"], c["name"], s)
    assert r.status_code == 200, r.text
    return s, r.json()["oar_number"]


def _po_line(client, h, c, part, qty):
    po = T._create_po(client, h, c["customer_code"], [{"part_number": part, "po_qty": qty}])
    return po, po["lines"][0]["id"]


def _po_oar(client, h, c, po, line, part, qty):
    """What Sales does when the PO is NOT for the schedule: raise the OAR straight from the PO line."""
    return client.post("/api/v1/operations/intake", headers=h, json={
        "customer_code": c["customer_code"], "customer_name": c["name"], "customer_po": po["po_number"],
        "part_number": part, "po_quantity": qty, "max_batch_size": qty, "po_line_id": line,
        "commitment_date": "2026-12-31", "delivery_date": "2026-12-31"})


def _cands(client, h, line):
    return client.get("/api/v1/po-matching/candidates", headers=h, params={"po_line_id": line}).json()


def _status(client, h, line):
    return client.get("/api/v1/po-matching/line-status", headers=h, params={"po_line_id": line}).json()


def _match(client, h, line, schedule, **kw):
    return client.post("/api/v1/po-matching/match", headers=h, json={"po_line_id": line, "schedule_id": schedule["id"], **kw})


# ------------------------------------------------------------------ A: a used-up PO line is never offered

def test_po_line_with_its_own_oar_is_not_offered_to_a_schedule(client):
    h, c = _ctx(client)
    s, _sch_oar = _schedule_with_oar(client, h, c, 100)
    po, line = _po_line(client, h, c, s["part_number"], 100)
    before = _cands(client, h, line)
    assert [x["schedule_number"] for x in before] == [s["schedule_number"]]          # unused PO line: offered
    assert _po_oar(client, h, c, po, line, s["part_number"], 100).status_code == 200
    assert _cands(client, h, line) == []                                               # now it has its OAR: not offered
    st = _status(client, h, line)
    assert st["can_match"] is False and st["available_for_matching"] == 0 and st["used_by_orders"] == 100
    assert "already fully used" in st["reason"]
    m = _match(client, h, line, s, acknowledge_mismatch=True)
    assert m.status_code == 400 and "no unused quantity" in m.json()["detail"]        # and a forced match is refused


def test_partly_used_po_line_offers_only_the_unused_quantity(client):
    h, c = _ctx(client)
    s, _ = _schedule_with_oar(client, h, c, 100)
    po, line = _po_line(client, h, c, s["part_number"], 100)
    assert _po_oar(client, h, c, po, line, s["part_number"], 60).status_code == 200   # 60 used by its own OAR
    cands = _cands(client, h, line)
    assert len(cands) == 1 and cands[0]["match_qty"] == 40 and cands[0]["po_line_available_qty"] == 40
    st = _status(client, h, line)
    assert st["can_match"] is True and st["available_for_matching"] == 40
    ok = _match(client, h, line, s, acknowledge_mismatch=True)
    assert ok.status_code == 200 and ok.json()["matched_qty"] == 40


def test_unused_po_line_is_offered_and_matches_exactly(client):
    h, c = _ctx(client)
    s, oar = _schedule_with_oar(client, h, c, 100)
    _po, line = _po_line(client, h, c, s["part_number"], 100)
    cands = _cands(client, h, line)
    assert cands[0]["quantity_match"] == "EXACT" and cands[0]["match_qty"] == 100
    r = _match(client, h, line, s)
    assert r.status_code == 200 and oar in r.json()["oar_number"]
    assert _status(client, h, line)["available_for_matching"] == 0


def test_line_status_for_unknown_line_and_other_customer_part_still_refused(client):
    h, c = _ctx(client)
    assert client.get("/api/v1/po-matching/line-status", headers=h, params={"po_line_id": "00000000-0000-0000-0000-000000000000"}).status_code == 404
    s, _ = _schedule_with_oar(client, h, c, 100)
    other = T._create_schedule(client, h, c["customer_code"], part_number="BRZ-RING-250", qty=50)
    _po, line = _po_line(client, h, c, s["part_number"], 100)
    m = _match(client, h, line, other)
    assert m.status_code == 400 and "different parts" in m.json()["detail"]
    c2 = T._create_customer(client, h)
    s2 = T._create_schedule(client, h, c2["customer_code"], qty=50)
    m2 = _match(client, h, line, s2)
    assert m2.status_code == 400 and "different customers" in m2.json()["detail"]


# ------------------------------------------------------------------ B: one PO line can never be matched twice

def test_two_schedules_without_oars_cannot_both_use_one_po_line(client):
    h, c = _ctx(client)
    s1 = T._create_schedule(client, h, c["customer_code"], qty=100)           # no OAR on either schedule
    s2 = T._create_schedule(client, h, c["customer_code"], qty=100)
    _po, line = _po_line(client, h, c, s1["part_number"], 100)
    assert _match(client, h, line, s1).status_code == 200
    again = _match(client, h, line, s2, acknowledge_mismatch=True)
    assert again.status_code == 400 and "no unused quantity" in again.json()["detail"]
    st = _status(client, h, line)
    assert st["matched_to_schedules"] == 100 and st["available_for_matching"] == 0 and st["can_match"] is False
    assert _cands(client, h, line) == []


def test_po_line_shared_across_schedules_without_oars_up_to_its_quantity(client):
    h, c = _ctx(client)
    s1 = T._create_schedule(client, h, c["customer_code"], qty=60)
    s2 = T._create_schedule(client, h, c["customer_code"], qty=60)
    _po, line = _po_line(client, h, c, s1["part_number"], 100)
    assert _match(client, h, line, s1, acknowledge_mismatch=True).status_code == 200   # 60 of 100 (PO above schedule)
    cands = _cands(client, h, line)
    assert len(cands) == 1 and cands[0]["match_qty"] == 40                     # only 40 left for the second schedule
    r = _match(client, h, line, s2, acknowledge_mismatch=True)
    assert r.status_code == 200 and r.json()["matched_qty"] == 40
    assert _status(client, h, line)["available_for_matching"] == 0


def test_cancelling_the_schedule_releases_its_earmark(client):
    h, c = _ctx(client)
    s1 = T._create_schedule(client, h, c["customer_code"], qty=100)
    s2 = T._create_schedule(client, h, c["customer_code"], qty=100)
    _po, line = _po_line(client, h, c, s1["part_number"], 100)
    assert _match(client, h, line, s1).status_code == 200
    assert _status(client, h, line)["available_for_matching"] == 0
    up = client.put(f"/api/v1/masters/schedules/{s1['id']}", headers=h, json={"po_status": "cancelled"})
    assert up.status_code == 200, up.text
    assert _status(client, h, line)["available_for_matching"] == 100          # released
    assert _match(client, h, line, s2).status_code == 200


def test_deleting_a_matched_schedule_does_not_break_the_po_line(client):
    h, c = _ctx(client)
    s1 = T._create_schedule(client, h, c["customer_code"], qty=100)
    _po, line = _po_line(client, h, c, s1["part_number"], 100)
    assert _match(client, h, line, s1).status_code == 200
    d = client.delete(f"/api/v1/masters/schedules/{s1['id']}", headers=h)
    assert d.status_code == 200, d.text
    assert _status(client, h, line)["available_for_matching"] == 100


def test_matching_does_not_change_the_po_master_or_intake_availability(client):
    """Raising the OAR for matched demand must stay possible: the PO line's own available quantity is untouched."""
    h, c = _ctx(client)
    s1 = T._create_schedule(client, h, c["customer_code"], qty=100)
    po, line = _po_line(client, h, c, s1["part_number"], 100)
    assert _match(client, h, line, s1).status_code == 200
    pos = client.get("/api/v1/masters/pos", headers=h).json()
    mine = next(p for p in pos if p["po_number"] == po["po_number"])
    assert mine["lines"][0]["available_qty"] == 100                            # PO Master still shows it free for an OAR
    assert _po_oar(client, h, c, po, line, s1["part_number"], 100).status_code == 200
