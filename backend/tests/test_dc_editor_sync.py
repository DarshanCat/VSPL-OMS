"""Data Editor <-> DC Software sync: a Data Editor change that closes / corrects a DC's vendor trip is queued as a typed
'data-editor-receipt' message (outbox), never blocks the OMS change, and a later Store count from DC Software is a no-op."""
import io
import json
import urllib.error

import pytest
from fastapi import HTTPException

from app.models.dc_intent import DcOutboundEvent
from app.models.user import User
from app.services import dc_link_service as svc_mod
from app.services import superadmin_wo_service as wo_svc
from app.services.dc_link_service import DcLinkService
from tests.test_dc_link import _Resp, env, link, plan, fulfilled, dispatched, sec_in, returned, fresh  # noqa: F401
from tests.test_vendor_trips import WO_NO


def boss(e):
    if getattr(e, "_boss", None) is not None:
        return e._boss
    u = User(full_name="Darshan", email="boss@x.com", hashed_password="x", role=e.admin.role, is_super_admin=True)
    e.db.add(u)
    e.db.commit()
    e._boss = u
    return u


def edit(e, action, **kw):
    st = wo_svc.state(e.db, WO_NO)
    return wo_svc.apply(e.db, WO_NO, action, "vendor returned extra", st["version"], boss(e), **kw)


def at_vendor(e, qty=10):
    i = plan(e, qty=qty)
    fulfilled(e, i)
    dispatched(e, i, qty=qty)
    return fresh(e, i)


def editor_calls(e):
    return [c for c in e.sent if c["url"].endswith("/data-editor-receipt")]


def test_place_beyond_trip_with_extra_pieces_tells_dc_the_cumulative_count(link):
    e = link
    i = at_vendor(e, 10)
    out = edit(e, "set_quantity", new_qty=13, target="FI")          # 10 sent, vendor returned 13
    calls = editor_calls(e)
    assert len(calls) == 1
    b = calls[0]["body"]
    assert (b["counted_qty"], b["dc_number"], b["intent_id"], b["applied_by"]) == (13, "DC-77", str(i.id), "Darshan")
    assert b["event_id"] and b["source"] == "DATA_EDITOR_PLACE" and b["reason"]
    assert calls[0]["headers"]["x-oms-token"] == "to-dc-secret"
    assert out["after"]["quantity"] == 13 and out["after"]["vendor_trips"][0]["status"] == "RECEIVED"
    assert out["after"]["dc_sync"][0]["status"] == "SENT"
    assert fresh(e, i).status == "APPROVED"


def test_place_without_quantity_change_counts_what_was_at_the_vendor(link):
    e = link
    at_vendor(e, 10)
    edit(e, "place", target="FI")
    assert editor_calls(e)[0]["body"]["counted_qty"] == 10


def test_a_dc_outage_never_blocks_the_change_and_the_message_is_resent(link):
    e = link
    at_vendor(e, 10)
    e.dc_down = True
    out = edit(e, "place", target="FI")
    assert out["applied"] and out["after"]["current_stage"] == "FI"
    ev = e.db.query(DcOutboundEvent).filter(DcOutboundEvent.event_type == "data-editor-receipt").one()
    assert ev.status == "PENDING" and "Could not reach" in ev.last_error
    e.dc_down = False
    assert DcLinkService.retry_outbound(e.db) == 1
    assert e.db.query(DcOutboundEvent).filter(DcOutboundEvent.event_type == "data-editor-receipt").one().status == "SENT"
    assert len(editor_calls(e)) == 1


def test_a_refusal_is_stored_shown_and_not_retried_forever(link, monkeypatch):
    e = link

    def refuse(req, timeout=None):
        raise urllib.error.HTTPError(req.full_url, 409, "Conflict", {}, io.BytesIO(json.dumps({"ok": False, "error": "DC is cancelled."}).encode()))
    monkeypatch.setattr(svc_mod.urllib.request, "urlopen", refuse)
    at_vendor(e, 10)
    out = edit(e, "place", target="FI")
    assert out["applied"]                                            # OMS change stays
    s = out["after"]["dc_sync"][0]
    assert s["status"] == "REFUSED" and "DC is cancelled" in s["error"]
    assert DcLinkService.retry_outbound(e.db) == 0                    # a refused message is not sent again by itself
    # after DC Software is fixed the admin can resend it
    monkeypatch.setattr(svc_mod.urllib.request, "urlopen", lambda req, timeout=None: _Resp(200))
    assert DcLinkService.resend_editor_event(e.db, s["event_id"]).status == "SENT"


def test_the_dc_store_count_after_the_admin_closed_the_trip_is_a_harmless_no_op(link):
    e = link
    i = at_vendor(e, 10)
    sec_in(e, i)
    edit(e, "set_quantity", new_qty=12, target="FI")
    before = wo_svc.state(e.db, WO_NO)
    r = returned(e, i, good=12)                                       # Stores count it in DC Software afterwards
    assert r["ok"] and r["already_received_in_oms"] is True
    after = wo_svc.state(e.db, WO_NO)
    assert (before["quantity"], before["stages"], before["vendor_trips"]) == (after["quantity"], after["stages"], after["vendor_trips"])
    assert fresh(e, i).received_qty == 10                             # not counted twice
    # replaying the same event is a duplicate, and DC's own retry loop ends
    ev = "same-event"
    returned(e, i, good=12, ev=ev)
    assert returned(e, i, good=12, ev=ev).get("duplicate") is True


def test_without_a_data_editor_close_an_early_store_count_is_still_refused(link):
    e = link
    i = plan(e, qty=10)
    with pytest.raises(HTTPException) as x:
        returned(e, i, good=10)
    assert x.value.status_code == 409


def test_plain_quantity_increase_is_only_sent_when_ticked_and_valid(link):
    e = link
    i = at_vendor(e, 10)
    sec_in(e, i)
    returned(e, i, good=10)                                           # Store counted 10, DC and trip closed
    edit(e, "set_quantity", new_qty=12)                               # not ticked: DC is not told
    assert editor_calls(e) == []
    edit(e, "set_quantity", new_qty=14, dc_sync=True)                 # ticked: +2 extra -> counted 12 + 2? (qty 12 -> 14)
    assert editor_calls(e)[0]["body"]["counted_qty"] == 12
    assert editor_calls(e)[0]["body"]["source"] == "DATA_EDITOR_QUANTITY"
    with pytest.raises(HTTPException):
        edit(e, "set_quantity", new_qty=13, dc_sync=True)             # a decrease is never sent to DC


def test_ticked_quantity_change_with_pieces_still_at_the_vendor_is_refused_and_keeps_nothing(link):
    e = link
    at_vendor(e, 10)
    with pytest.raises(HTTPException) as x:
        edit(e, "set_quantity", new_qty=12, dc_sync=True)
    assert x.value.status_code == 409
    assert wo_svc.state(e.db, WO_NO)["quantity"] == 10
    assert e.db.query(DcOutboundEvent).filter(DcOutboundEvent.event_type == "data-editor-receipt").count() == 0


def test_dry_run_queues_nothing(link):
    e = link
    at_vendor(e, 10)
    out = wo_svc.apply(
        e.db, WO_NO, "place", "preview", wo_svc.state(e.db, WO_NO)["version"], boss(e), target="FI", dry_run=True)
    assert out["applied"] is False and any("DC Software is told" in n for n in out["notes"])
    assert e.db.query(DcOutboundEvent).filter(DcOutboundEvent.event_type == "data-editor-receipt").count() == 0
    assert editor_calls(e) == []


def test_the_link_off_changes_nothing_extra(env):
    e = env
    st = wo_svc.state(e.db, WO_NO)
    assert st["dc_sync"] == []
