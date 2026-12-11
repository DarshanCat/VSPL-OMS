"""DC Software <-> OMS vendor dispatch sync, version 2: the gate sends pieces + a receive gate, DC Software creates /
dispatches / counts, OMS follows through MRB to SCM approval.

Contract: dc-oms-integration-contract.md (VERSION 2). The work order is the 10-piece one from test_vendor_trips (all at F1).
After every step the same rule as for vendor trips must hold: the pieces are counted exactly once.
"""
import json
import urllib.error

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.api.deps import get_current_user
from app.core.config import settings
from app.core.database import get_db
from app.main import app
from app.models.audit import AuditLog
from app.models.dc_intent import DcIntegrationEvent, DcIntentReview, DcOutboundEvent, VendorDispatchIntent
from app.models.user import User, UserRole
from app.models.vendor import VendorDispatch
from app.services import dc_link_service as svc_mod
from app.schemas.mrb import MRBReviewDecisionRequest
from app.models.mrb import MRBReview
from app.services.dc_link_service import DcLinkService, SERVICE_USER_EMAIL, PENDING_VENDOR
from app.services.mrb_service import MRBService
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base          # importing app.models.* below registers every table
from app.models.order import Customer, Order, OrderStatus, Part
from app.models.production_movement import StageWIP
from app.models.rejection_type import RejectionType
from app.models.work_order import WORoute, WorkOrder
from tests.test_vendor_trips import QTY, ROUTE, WO_NO, Env, approve, counted_once, entry, move, refused, trip, wip  # noqa: F401


@pytest.fixture()
def env(monkeypatch):
    """The 10-piece work order of test_vendor_trips (all at F1), on ONE shared in-memory connection so the
    HTTP test client (which runs requests on another thread) sees the same database."""
    monkeypatch.setattr(settings, "VENDOR_TRIPS_ENABLED", True)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine, autoflush=False)()
    e = Env()
    e.db, e.mp = db, monkeypatch

    def mk(name, role):
        u = User(full_name=name, email=f"{name}@vspl.test", hashed_password="x", role=role)
        db.add(u)
        return u
    e.admin = mk("admin", UserRole.ADMIN)
    e.scm = mk("scm", UserRole.SP_MANAGER)
    e.f1sup = mk("f1sup", UserRole.F1_SUPERVISOR)
    e.f2sup = mk("f2sup", UserRole.F2_SUPERVISOR)
    e.op = mk("op", UserRole.OPERATOR)
    db.add(RejectionType(code="DEF-POROSITY", name="Porosity", is_active=True))
    cust = Customer(name="Customer", customer_code="TRIP")
    part = Part(part_number="P-TRIP")
    db.add_all([cust, part])
    db.flush()
    order = Order(customer_id=cust.id, part_id=part.id, customer_po="PO-TRIP", po_qty=QTY, status=OrderStatus.ACCEPT)
    db.add(order)
    db.flush()
    e.wo = WorkOrder(wo_number=WO_NO, order_id=order.id, physical_wo_qty=QTY, current_stage="F1")
    db.add(e.wo)
    db.flush()
    for i, stage in enumerate(ROUTE, 1):
        db.add(WORoute(work_order_id=e.wo.id, stage=stage, sequence=i, stage_target_qty=QTY))
    db.add(StageWIP(work_order_id=e.wo.id, stage="F1", ent_qty=QTY, ok_qty=0, inproc_qty=QTY,
                    onhand_qty=0, rejected_qty=0, available_wip=QTY))
    db.commit()
    yield e
    db.close()


class _Resp:
    def __init__(self, status=200):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@pytest.fixture()
def link(env):
    """The link switched on, with a fake DC Software that records every request it receives."""
    mp = env.mp
    mp.setattr(settings, "DC_INTEGRATION_ENABLED", True)
    mp.setattr(settings, "DC_API_URL", "http://dc.test")
    mp.setattr(settings, "DC_API_TOKEN", "to-dc-secret")
    mp.setattr(settings, "DC_INBOUND_TOKEN", "from-dc-secret")
    env.sent = []
    env.dc_down = False

    def fake_urlopen(req, timeout=None):
        if env.dc_down:
            raise urllib.error.URLError("connection refused")
        env.sent.append({"url": req.full_url, "headers": {k.lower(): v for k, v in req.header_items()},
                         "body": json.loads(req.data.decode())})
        return _Resp(200)

    mp.setattr(svc_mod.urllib.request, "urlopen", fake_urlopen)
    return env


_n = [0]


def _ev():
    _n[0] += 1
    return f"evt-{_n[0]}"


def plan(e, qty=10, ret="FI", stage="F1", vendor="Acme HT", process="Stress relieving", **kw):
    return DcLinkService.plan(e.db, WO_NO, stage, qty, vendor, process, ret, user=e.scm, **kw)


def fulfilled(e, i, dc="DC-77", ev=None):
    return DcLinkService.on_dc_created(e.db, ev or _ev(), str(i.id), dc, "dc-id-1")


def dispatched(e, i, dc="DC-77", qty=10, ev=None):
    return DcLinkService.on_dispatched(e.db, ev or _ev(), str(i.id), dc, qty, None, "TN01AB1234", None)


def sec_in(e, i, dc="DC-77", ev=None):
    return DcLinkService.on_security_return(e.db, ev or _ev(), str(i.id), dc, None, None)


def returned(e, i, dc="DC-77", good=10, rej=0, scrap=0, ev=None):
    return DcLinkService.on_returned(e.db, ev or _ev(), str(i.id), dc, good, rej, scrap, None, None)


def fresh(e, i):
    e.db.expire_all()
    return e.db.query(VendorDispatchIntent).filter(VendorDispatchIntent.id == i.id).one()



# ----------------------------------------------------------------------------------------------- helpers
_n = [0]


def _ev():
    _n[0] += 1
    return f"evt-{_n[0]}"


def plan(e, qty=10, ret="FI", stage="F1", source=None, user=None, **kw):
    return DcLinkService.plan(e.db, WO_NO, stage, qty, ret, source_state=source, user=user or e.scm, **kw)


def fulfilled(e, i, dc="DC-77", vendor="Acme HT", process="Stress relieving", ev=None):
    return DcLinkService.on_dc_created(e.db, ev or _ev(), str(i.id), dc, "dc-id-1", vendor, process, "2026-11-30")


def dispatched(e, i, dc="DC-77", qty=10, ev=None):
    return DcLinkService.on_dispatched(e.db, ev or _ev(), str(i.id), dc, qty, None, "TN01AB1234", None)


def sec_in(e, i, dc="DC-77", ev=None):
    return DcLinkService.on_security_return(e.db, ev or _ev(), str(i.id), dc, None, None)


def counted(e, i, dc="DC-77", good=10, ev=None):
    """Store entry in DC Software: the pieces it counted."""
    return DcLinkService.on_returned(e.db, ev or _ev(), str(i.id), dc, good, 0, 0, None, None)


def fresh(e, i):
    e.db.expire_all()
    return e.db.query(VendorDispatchIntent).filter(VendorDispatchIntent.id == i.id).one()


def to_dc(e, kind=None):
    return [c for c in e.sent if kind is None or c["url"].endswith(kind)]


def ticket(e, stage):
    e.db.expire_all()
    return e.db.query(MRBReview).filter(MRBReview.work_order_id == e.wo.id, MRBReview.stage == stage).order_by(MRBReview.created_at.desc()).first()


def decide(e, m, action="APPROVE", ok=None, rej=None, disposition="SCRAP"):
    return MRBService.process_review_decision(e.db, str(m.id), MRBReviewDecisionRequest(
        action=action, verified_ok_qty=ok, verified_reject_qty=rej, disposition=disposition), current_user=e.admin)


def land_at(e, i, ret):
    """The journey up to and including the Store count."""
    fulfilled(e, i)
    dispatched(e, i, qty=i.qty)
    sec_in(e, i)
    return counted(e, i, good=i.qty)

# ------------------------------------------------------------------------------------------- Send to vendor
def test_send_takes_the_pieces_out_of_the_gate_and_asks_dc(link):
    e = link
    i = plan(e, qty=6)
    assert i.status == "PLANNED" and i.qty == 6 and i.stage == "F1" and i.target_return_stage == "FI"
    assert i.vendor_name is None and i.dc_notified_at is not None and i.dc_notify_error is None
    t = trip(e, i.placeholder_dc)                                               # the pieces left the gate at Send
    assert (t.origin, t.dispatched_qty, t.status, t.vendor_name, t.target_return_stage) == ("DC", 6, "AT_VENDOR", PENDING_VENDOR, "FI")
    assert i.trip_id == t.id and wip(e, "F1").inproc_qty == 4
    counted_once(e)
    call = e.sent[-1]
    assert call["url"] == "http://dc.test/api/integrations/oms/wo-intent" and call["headers"]["x-oms-token"] == "to-dc-secret"
    b = call["body"]
    assert (b["action"], b["wo_number"], b["qty"], b["stage"], b["target_return_stage"]) == ("PLAN", WO_NO, 6, "F1", "FI")
    assert b["vendor_name"] is None and b["process_name"] is None and b["part_number"] == "P-TRIP"
    assert e.db.query(AuditLog).filter(AuditLog.action == "VENDOR_DISPATCH_PLANNED").count() == 1


def test_receive_gate_defaults_to_the_gate_they_leave_from(link):
    assert plan(link, qty=4, ret=None).target_return_stage == "F1"


def test_send_refusals_keep_nothing(link):
    e = link
    with refused(400, "not part of the route"):
        plan(e, stage="XX")
    with refused(400, "not part of the route"):
        plan(e, ret="XX")
    with refused(400, "later gate"):
        DcLinkService.plan(e.db, WO_NO, "F2", 1, "F1", source_state="UNPROCESSED", user=e.scm)
    with refused(400, "not Dispatch"):
        plan(e, ret="DISPATCH")
    with refused(400, "Cannot send"):
        plan(e, qty=11)                                                          # only 10 pieces exist
    assert e.db.query(VendorDispatchIntent).count() == 0 and e.db.query(VendorDispatch).count() == 0 and e.sent == []
    assert wip(e, "F1").inproc_qty == 10


def test_pieces_that_are_out_cannot_be_sent_again(link):
    e = link
    plan(e, qty=6)
    with refused(400, "Cannot send"):
        plan(e, qty=5)                                                           # 6 already left, 4 remain
    plan(e, qty=4)
    counted_once(e)


def test_a_gate_supervisor_can_send_only_from_their_own_gate(link):
    e = link
    assert plan(e, qty=2, user=e.f1sup).status == "PLANNED"
    with refused():
        plan(e, qty=1, user=e.f2sup)


def test_a_dc_that_is_down_never_blocks_sending_and_can_be_resent(link):
    e = link
    e.dc_down = True
    i = plan(e)
    assert i.status == "PLANNED" and i.dc_notified_at is None and "Could not reach" in i.dc_notify_error
    e.dc_down = False
    j = DcLinkService.resend(e.db, str(i.id))
    assert j.dc_notified_at is not None and j.dc_notify_error is None and j.dc_notify_attempts == 2


def test_everything_is_refused_while_the_link_is_off(env):
    env.mp.setattr(settings, "DC_INTEGRATION_ENABLED", False)
    assert DcLinkService.enabled() is False
    with refused(503):
        DcLinkService.plan(env.db, WO_NO, "F1", 1, "F1", user=env.scm)
    with refused(503):
        DcLinkService.on_dc_created(env.db, "e", "00000000-0000-0000-0000-000000000000", "DC-1", None)


# ------------------------------------------------------------------------------------------- the journey
def test_dc_details_flow_back_into_the_trip(link):
    e = link
    i = plan(e)
    assert fulfilled(e, i)["status"] == "DC_CREATED"
    i = fresh(e, i)
    assert (i.dc_number, i.vendor_name, i.process_name, i.dc_date) == ("DC-77", "Acme HT", "Stress relieving", "2026-11-30")
    t = trip(e, "DC-77")                                                         # the placeholder became the real trip
    assert (t.vendor_name, t.process_name, t.dc_number, t.status) == ("Acme HT", "Stress relieving", "DC-77", "AT_VENDOR")
    assert e.db.query(VendorDispatch).count() == 1
    counted_once(e)


def test_full_journey_to_scm_approval_through_final_inspection(link):
    e = link
    i = plan(e, qty=10, ret="FI")
    fulfilled(e, i)
    assert dispatched(e, i)["status"] == "AT_VENDOR" and fresh(e, i).out_at is not None
    assert sec_in(e, i)["status"] == "SECURITY_IN" and fresh(e, i).security_in_at is not None
    assert trip(e, "DC-77").status == "AT_VENDOR"                                 # inside the gate: nothing moved yet
    counted_once(e)

    assert counted(e, i)["status"] == "RECEIVED"                                  # Store count lands the pieces, SCM enters nothing
    t = trip(e, "DC-77")
    assert (t.status, t.received_qty, t.scrap_qty) == ("RECEIVED", 10, 0)
    assert wip(e, "FI").ent_qty == 10 and wip(e, "F1").inproc_qty == 0
    j = fresh(e, i)
    assert (j.received_qty, j.mrb_applicable) == (10, True)
    assert to_dc(e, "/mrb-result") == []                                          # the system ticket at F1 is not the review
    counted_once(e)

    entry(e, "FI", 10)                                                            # the gate makes its normal entry; FI passes it directly
    j = fresh(e, i)
    assert j.status == "MRB_DONE" and (j.reviewed_ok, j.reviewed_reject, j.reviewed_scrap) == (10, 0, 0)
    r = to_dc(e, "/mrb-result")
    assert len(r) == 1 and r[0]["headers"]["x-oms-token"] == "to-dc-secret"
    b = r[0]["body"]
    assert (b["applicable"], b["good_qty"], b["rejected_qty"], b["scrap_qty"], b["dc_number"]) == (True, 10, 0, 0, "DC-77")
    assert b["intent_id"] == str(i.id) and b["event_id"]

    k = DcLinkService.approve(e.db, str(i.id), e.scm)
    assert k.status == "APPROVED" and k.approved_by_name == "scm"
    a = to_dc(e, "/scm-approval")
    assert len(a) == 1 and a[0]["body"]["approved_by"] == "scm" and a[0]["body"]["dc_number"] == "DC-77"
    counted_once(e)
    u = e.db.query(User).filter(User.email == SERVICE_USER_EMAIL).one()
    assert u.role == UserRole.SCM and u.is_active
    assert e.db.query(AuditLog).filter(AuditLog.action == "VENDOR_TRIP_SENT").one().user_name == "scm"   # the gate user sent it


def test_mrb_decision_at_the_same_gate_feeds_dc_quality(link):
    e = link
    i = plan(e, qty=10, ret=None)                                                 # comes back to F1
    land_at(e, i, "F1")
    assert wip(e, "F1").inproc_qty == 10                                           # back to unprocessed, waiting for an entry
    entry(e, "F1", 10)
    m = ticket(e, "F1")
    assert m.status == "PENDING" and fresh(e, i).status == "RECEIVED" and to_dc(e, "/mrb-result") == []   # not decided yet
    decide(e, m, "ADJUST", ok=8, rej=2, disposition="SCRAP")
    j = fresh(e, i)
    assert j.status == "MRB_DONE"
    b = to_dc(e, "/mrb-result")[-1]["body"]
    assert (b["good_qty"], b["rejected_qty"], b["scrap_qty"]) == (8, 0, 2)        # rejected by scrap disposition
    counted_once(e)


def test_rejected_pieces_that_are_not_scrap_are_rejections(link):
    e = link
    i = plan(e, qty=10, ret=None)
    land_at(e, i, "F1")
    entry(e, "F1", 10)
    decide(e, ticket(e, "F1"), "ADJUST", ok=7, rej=3, disposition="REWORK")
    b = to_dc(e, "/mrb-result")[-1]["body"]
    assert (b["good_qty"], b["rejected_qty"], b["scrap_qty"]) == (7, 3, 0)


def test_review_waits_until_every_received_piece_is_reviewed(link):
    e = link
    i = plan(e, qty=10, ret=None)
    land_at(e, i, "F1")
    entry(e, "F1", 6)
    decide(e, ticket(e, "F1"), "APPROVE")
    assert fresh(e, i).status == "RECEIVED" and to_dc(e, "/mrb-result") == []     # 4 pieces still to be entered
    entry(e, "F1", 4)
    decide(e, ticket(e, "F1"), "APPROVE")
    assert fresh(e, i).status == "MRB_DONE"
    b = to_dc(e, "/mrb-result")[-1]["body"]
    assert (b["good_qty"], b["rejected_qty"], b["scrap_qty"]) == (10, 0, 0)
    assert e.db.query(DcIntentReview).count() == 2


def test_completed_pieces_back_at_the_same_gate_have_no_mrb(link):
    e = link
    entry(e, "F1", 10)                                                            # produced and approved at F1 first
    approve(e, "F1")
    i = plan(e, qty=10, ret=None, source="COMPLETED")
    land_at(e, i, "F1")
    j = fresh(e, i)
    assert j.mrb_applicable is False and j.status == "MRB_DONE"
    b = to_dc(e, "/mrb-result")[-1]["body"]
    assert b["applicable"] is False and (b["good_qty"], b["rejected_qty"], b["scrap_qty"]) == (0, 0, 0)
    counted_once(e)


def test_fewer_pieces_counted_keeps_the_trip_open_until_scm_closes_them_short(link):
    e = link
    i = plan(e, qty=10, ret=None)
    fulfilled(e, i)
    dispatched(e, i)
    sec_in(e, i)
    counted(e, i, good=7)
    t = trip(e, "DC-77")
    assert (t.status, t.received_qty) == ("PARTIALLY_RECEIVED", 7)
    entry(e, "F1", 7)
    decide(e, ticket(e, "F1"), "APPROVE")
    assert fresh(e, i).status == "MRB_DONE" and DcLinkService.to_dict(e.db, fresh(e, i))["missing_qty"] == 3
    with refused(409, "still missing"):
        DcLinkService.approve(e.db, str(i.id), e.scm)
    with refused(403):
        DcLinkService.close_short(e.db, str(i.id), "lost", user=e.op)
    DcLinkService.close_short(e.db, str(i.id), "vendor lost 3 pcs", user=e.scm)
    t = trip(e, "DC-77")
    assert (t.status, t.received_qty, t.scrap_qty) == ("RECEIVED", 7, 3)
    assert DcLinkService.approve(e.db, str(i.id), e.scm).status == "APPROVED"
    b = to_dc(e, "/mrb-result")[-1]["body"]
    assert b["good_qty"] == 7                                                      # DC's Quality covers what Store counted
    counted_once(e)


def test_extra_pieces_counted_are_added_to_the_work_order_and_received_once(link):
    e = link
    i = plan(e, qty=10, ret=None)
    fulfilled(e, i)
    dispatched(e, i)
    sec_in(e, i)
    counted(e, i, good=12)                                   # the vendor made 2 more than were sent
    t = trip(e, "DC-77")
    assert (t.status, t.dispatched_qty, t.received_qty) == ("RECEIVED", 12, 12)
    e.db.expire_all()
    assert (e.wo.physical_wo_qty, e.wo.excess_qty) == (QTY + 2, 2)
    assert all(r.stage_target_qty == QTY + 2 for r in e.db.query(WORoute).filter(WORoute.work_order_id == e.wo.id))
    assert fresh(e, i).qty == 12
    a = e.db.query(AuditLog).filter(AuditLog.action == "VENDOR_EXTRA_PIECES").one()
    assert "+2 extra" in a.new_value
    counted_once(e, QTY + 2)


def test_extra_finished_pieces_come_back_as_stock_and_a_typo_sized_extra_is_refused(link):
    e = link
    entry(e, "F1", QTY)
    approve(e, "F1")
    i = plan(e, qty=QTY, ret=None, source="COMPLETED")
    fulfilled(e, i)
    dispatched(e, i, qty=QTY)
    sec_in(e, i)
    with refused(409, "typing error"):
        counted(e, i, good=QTY * 3)
    assert trip(e, "DC-77").status == "AT_VENDOR"            # nothing was kept
    e.db.expire_all()
    assert e.wo.physical_wo_qty == QTY
    counted(e, i, good=QTY + 3)
    assert trip(e, "DC-77").received_qty == QTY + 3
    e.db.expire_all()
    assert e.wo.physical_wo_qty == QTY + 3
    counted_once(e, QTY + 3)


# ------------------------------------------------------------------------------------------- safety
def test_a_replayed_event_changes_nothing(link):
    e = link
    i = plan(e, qty=10, ret=None)
    fulfilled(e, i, ev="E1")
    assert fulfilled(e, i, ev="E1")["duplicate"] is True
    dispatched(e, i, ev="E2")
    assert dispatched(e, i, ev="E2")["duplicate"] is True
    sec_in(e, i, ev="E3")
    assert sec_in(e, i, ev="E3")["duplicate"] is True
    counted(e, i, good=4, ev="E4")
    assert counted(e, i, good=4, ev="E4")["duplicate"] is True
    t = trip(e, "DC-77")
    assert t.received_qty == 4 and fresh(e, i).received_qty == 4                   # applied once, not twice
    assert e.db.query(DcIntegrationEvent).count() == 4
    assert e.db.query(VendorDispatch).count() == 1
    counted_once(e)


def test_out_of_order_and_impossible_events_are_refused_with_409(link):
    e = link
    i = plan(e)
    with refused(409, "cannot come back"):
        sec_in(e, i)
    with refused(409, "nothing can be received"):
        counted(e, i)
    fulfilled(e, i)
    with refused(409):
        fulfilled(e, i, dc="DC-OTHER")
    with refused(409, "belongs to DC"):
        dispatched(e, i, dc="DC-OTHER")
    assert fresh(e, i).status == "DC_CREATED" and e.db.query(DcIntegrationEvent).count() == 1


def test_security_cannot_dispatch_more_than_was_sent(link):
    e = link
    i = plan(e, qty=10)
    fulfilled(e, i)
    with refused(409, "cancel and send again"):
        dispatched(e, i, qty=11)
    j = fresh(e, i)
    assert j.status == "DC_CREATED" and j.out_at is None and e.db.query(DcIntegrationEvent).count() == 1
    assert dispatched(e, i, qty=10, ev="retry")["status"] == "AT_VENDOR"


def test_security_dispatching_fewer_pieces_shrinks_the_trip_instead_of_a_409(link):
    """The vehicle left with 7 of the 10 planned: that is what is at the vendor. The DC must not be stuck on a 409."""
    e = link
    i = plan(e, qty=10)
    fulfilled(e, i)
    assert dispatched(e, i, qty=7)["status"] == "AT_VENDOR"
    j = fresh(e, i)
    assert j.qty == 7
    t = e.db.query(VendorDispatch).filter(VendorDispatch.id == j.trip_id).one()
    assert t.dispatched_qty == 7 and t.status == "AT_VENDOR"
    assert wip(e, "F1").inproc_qty == QTY - 7                                   # the other 3 are back at the gate


def test_two_dispatches_cannot_share_a_dc_number(link):
    e = link
    a, b = plan(e, qty=4), plan(e, qty=4)
    fulfilled(e, a, dc="DC-1")
    with refused(409, "one DC is one trip"):
        fulfilled(e, b, dc="DC-1")
    assert fresh(e, b).status == "PLANNED"


def test_cancelling_a_request_gives_the_pieces_back(link):
    e = link
    i = plan(e, qty=10)
    assert wip(e, "F1").inproc_qty == 0
    j = DcLinkService.cancel(e.db, str(i.id), "vendor changed", user=e.scm)
    assert j.status == "CANCELLED" and trip(e, i.placeholder_dc).status == "CANCELLED"
    assert wip(e, "F1").inproc_qty == 10 and e.sent[-1]["body"]["action"] == "CANCEL"
    counted_once(e)
    with refused(409, "cancelled"):
        fulfilled(e, i)
    k = plan(e, qty=10)
    with refused(400, "reason"):
        DcLinkService.cancel(e.db, str(k.id), " ", user=e.scm)


def test_only_a_request_dc_has_not_started_can_be_cancelled(link):
    e = link
    i = plan(e)
    fulfilled(e, i)
    with refused(409, "not turned into a DC"):
        DcLinkService.cancel(e.db, str(i.id), "too late", user=e.scm)


def test_messages_to_dc_wait_in_the_outbox_until_dc_is_back(link):
    e = link
    i = plan(e, qty=10, ret="FI")
    land_at(e, i, "FI")
    e.dc_down = True
    entry(e, "FI", 10)                                                             # MRB done while DC Software is down
    j = fresh(e, i)
    assert j.status == "MRB_DONE"
    pend = e.db.query(DcOutboundEvent).filter(DcOutboundEvent.status == "PENDING").all()
    assert [p.event_type for p in pend] == ["mrb-result"] and "Could not reach" in pend[0].last_error
    d = DcLinkService.to_dict(e.db, j)
    assert d["outbound_pending"] == 1 and "Could not reach" in d["outbound_error"]
    DcLinkService.approve(e.db, str(i.id), e.scm)                                  # the approval queues behind it
    assert [p.event_type for p in e.db.query(DcOutboundEvent).filter(DcOutboundEvent.status == "PENDING").order_by(DcOutboundEvent.created_at).all()] == ["mrb-result", "scm-approval"]
    e.dc_down = False
    assert DcLinkService.retry_outbound(e.db) == 2
    assert [c["url"].rsplit("/", 1)[-1] for c in e.sent if "mrb-result" in c["url"] or "scm-approval" in c["url"]] == ["mrb-result", "scm-approval"]
    assert e.db.query(DcOutboundEvent).filter(DcOutboundEvent.status == "PENDING").count() == 0


def test_a_failing_mrb_hook_never_breaks_the_mrb_decision(link):
    e = link
    i = plan(e, qty=10, ret=None)
    land_at(e, i, "F1")
    entry(e, "F1", 10)
    e.mp.setattr(DcLinkService, "refresh_reviews", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    decide(e, ticket(e, "F1"), "APPROVE")                                          # the MRB decision still goes through
    assert ticket(e, "F1").status == "APPROVED"
    e.mp.undo()
    e.mp.setattr(settings, "VENDOR_TRIPS_ENABLED", True)
    e.mp.setattr(settings, "DC_INTEGRATION_ENABLED", True)
    DcLinkService.refresh_reviews(e.db, fresh(e, i))                               # the sweep repairs it
    assert fresh(e, i).status == "MRB_DONE"


# ------------------------------------------------------------------------------------------- the HTTP layer
@pytest.fixture()
def client(link):
    e = link
    app.dependency_overrides[get_db] = lambda: e.db
    app.dependency_overrides[get_current_user] = lambda: e.scm
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


H = {"x-dc-token": "from-dc-secret"}
BASE = "/api/v1/integrations/dc"


def test_inbound_endpoints_need_the_shared_secret(client, link):
    i = plan(link)
    url = f"{BASE}/wo-intent-fulfilled"
    body = {"event_id": "h1", "intent_id": str(i.id), "dc_number": "DC-9", "vendor_name": "V", "process_name": "P"}
    assert client.post(url, json=body).status_code == 401
    assert client.post(url, json=body, headers={"x-dc-token": "wrong"}).status_code == 401
    r = client.post(url, json=body, headers=H)
    assert r.status_code == 200 and r.json() == {"ok": True, "intent_id": str(i.id), "status": "DC_CREATED"}
    assert client.post(url, json=body, headers=H).json()["duplicate"] is True
    link.mp.setattr(settings, "DC_INBOUND_TOKEN", "")
    assert client.post(url, json=body, headers=H).status_code == 503
    link.mp.setattr(settings, "DC_INBOUND_TOKEN", "from-dc-secret")
    link.mp.setattr(settings, "DC_INTEGRATION_ENABLED", False)
    assert client.post(url, json=body, headers=H).status_code == 503


def test_inbound_full_journey_over_http(client, link):
    e = link
    i = plan(e, qty=10, ret="FI")
    iid = str(i.id)
    assert client.post(f"{BASE}/wo-intent-fulfilled", headers=H, json={"event_id": "a1", "intent_id": iid, "dc_number": "DC-5", "vendor_name": "Acme", "process_name": "HT"}).status_code == 200
    r = client.post(f"{BASE}/vendor-trips", headers=H, json={"event_id": "a2", "intent_id": iid, "dc_number": "DC-5", "dispatched_qty": 10})
    assert r.status_code == 200 and r.json()["status"] == "AT_VENDOR"
    assert client.post(f"{BASE}/vendor-trips/DC-5/security-return", headers=H, json={"event_id": "a3", "intent_id": iid}).json()["status"] == "SECURITY_IN"
    r = client.post(f"{BASE}/vendor-trips/DC-5/returns", headers=H, json={"event_id": "a4", "intent_id": iid, "good_qty": 10})
    assert r.status_code == 200 and r.json()["status"] == "RECEIVED"
    assert client.post(f"{BASE}/vendor-trips/DC-5/returns", headers=H, json={"event_id": "a5", "intent_id": iid, "good_qty": 1}).status_code == 409
    assert client.post(f"{BASE}/vendor-trips", headers=H, json={"event_id": "a6", "intent_id": iid, "dc_number": "DC-5", "dispatched_qty": 0}).status_code == 422
    entry(e, "FI", 10)
    got = client.get("/api/v1/vendor/intents?status=ALL").json()[0]
    assert got["status"] == "MRB_DONE" and got["vendor_name"] == "Acme" and got["dc_number"] == "DC-5"
    ok = client.post(f"/api/v1/vendor/intents/{iid}/approve")
    assert ok.status_code == 200 and ok.json()["status"] == "APPROVED"
    counted_once(e)


def test_scm_endpoints_and_roles(client, link):
    e = link
    r = client.post("/api/v1/vendor/intents", json={"wo_number": WO_NO, "stage": "F1", "qty": 5, "target_return_stage": "FI"})
    assert r.status_code == 200 and r.json()["status"] == "PLANNED" and r.json()["vendor_name"] is None
    iid = r.json()["id"]
    assert client.get("/api/v1/vendor/intents").json()[0]["id"] == iid
    assert client.get("/api/v1/vendor/intents/config").json() == {"enabled": True, "dc_configured": True, "inbound_configured": True}
    assert client.get("/api/v1/vendor/config").json() == {"trips_enabled": True, "dc_link_enabled": True}
    assert client.post(f"/api/v1/vendor/intents/{iid}/resend").status_code == 200
    assert client.post("/api/v1/vendor/intents/retry").json() == {"sent": 0}
    assert client.post(f"/api/v1/vendor/intents/{iid}/cancel", json={"reason": "no longer needed"}).json()["status"] == "CANCELLED"
    assert client.post("/api/v1/vendor/intents", json={"wo_number": WO_NO, "stage": "F1", "qty": 0}).status_code == 422
    acct = User(full_name="acct", email="acct@vspl.test", hashed_password="x", role=UserRole.ACCOUNTS)
    e.db.add(acct)
    e.db.commit()
    app.dependency_overrides[get_current_user] = lambda: acct                    # accounts may neither send nor follow
    assert client.get("/api/v1/vendor/intents").status_code == 403
    assert client.post("/api/v1/vendor/intents", json={"wo_number": WO_NO, "stage": "F1", "qty": 1}).status_code == 403
    app.dependency_overrides[get_current_user] = lambda: e.op                   # an operator can send (as on today's trip screen) but not follow
    assert client.get("/api/v1/vendor/intents").status_code == 403
    app.dependency_overrides[get_current_user] = lambda: e.f1sup                # a gate supervisor may send, not approve
    assert client.post("/api/v1/vendor/intents", json={"wo_number": WO_NO, "stage": "F1", "qty": 1, "target_return_stage": "F1"}).status_code == 200
    assert client.post(f"/api/v1/vendor/intents/{iid}/approve").status_code == 403


def test_a_dc_trip_cannot_be_received_or_cancelled_by_hand(client, link):
    e = link
    i = plan(e, qty=10, ret="FI")
    tid = str(i.trip_id)
    r = client.post(f"/api/v1/vendor/trips/{tid}/returns", json={"good_qty": 10, "destination_stage": "FI"})
    assert r.status_code == 409 and "through DC Software" in r.json()["detail"]
    counted_once(e)


def test_cancelling_the_trip_of_a_request_without_a_dc_cancels_the_request(client, link):
    """Awaiting DC (Stores have not made the DC): the trip's Cancel button works, the same as cancelling the request."""
    e = link
    i = plan(e, qty=10, ret="FI")
    tid = str(i.trip_id)
    r = client.post(f"/api/v1/vendor/trips/{tid}/cancel", json={"reason": "wrong vendor"})
    assert r.status_code == 200 and r.json()["success"], r.text
    assert fresh(e, i).status == "CANCELLED" and _t(e, i).status == "CANCELLED"
    counted_once(e)


# ------------------------------------------------------------------------- cancel a trip that has a DC (SCM/Admin)
def _t(e, i):
    e.db.expire_all()
    return e.db.get(VendorDispatch, i.trip_id)

def _dc_answers(e, code, detail="refused"):
    """Make the fake DC Software answer the next calls with an HTTP error (e.g. 409 'DC already dispatched')."""
    def fake(req, timeout=None):
        e.sent.append({"url": req.full_url, "body": json.loads(req.data.decode())})
        raise urllib.error.HTTPError(req.full_url, code, "x", {}, __import__("io").BytesIO(json.dumps({"ok": False, "error": detail}).encode()))
    e.mp.setattr(svc_mod.urllib.request, "urlopen", fake)


def _scm(e):
    u = e.db.query(User).filter(User.email == "realscm@vspl.test").first()
    if u is None:
        u = User(full_name="real scm", email="realscm@vspl.test", hashed_password="x", role=UserRole.SCM)
        e.db.add(u)
        e.db.commit()
    return u


def test_scm_cancels_a_trip_with_a_dc_and_dc_software_deletes_it(link):
    e = link
    i = plan(e, qty=10)
    fulfilled(e, i)
    scm = _scm(e)
    assert DcLinkService.to_dict(e.db, fresh(e, i))["cancellable_with_dc"] is True
    j, resp = DcLinkService.cancel_with_dc(e.db, str(i.id), "Vendor cannot take it", user=scm)
    assert j.status == "CANCELLED" and j.cancel_reason == "Vendor cannot take it"
    assert _t(e, i).status == "CANCELLED" and resp["success"]
    assert wip(e, "F1").inproc_qty == 10                                           # pieces are back at their gate
    counted_once(e)
    call = to_dc(e, "cancel-dc")[-1]
    assert call["headers"]["x-oms-token"] == "to-dc-secret"
    assert call["body"]["intent_id"] == str(i.id) and call["body"]["dc_number"] == "DC-77" and call["body"]["reason"] == "Vendor cannot take it"
    log = e.db.query(AuditLog).filter(AuditLog.action == "VENDOR_TRIP_CANCELLED_WITH_DC").all()
    assert len(log) == 1 and "DC #DC-77" in log[0].new_value and log[0].user_name == "real scm"
    assert e.db.query(DcOutboundEvent).count() == 0                                # DC took it at once, nothing to retry
    assert DcLinkService.to_dict(e.db, j)["cancellable_with_dc"] is False


def test_a_dc_dispatched_to_the_vendor_but_not_received_can_still_be_cancelled(link):
    e = link
    i = plan(e, qty=10)
    fulfilled(e, i)
    dispatched(e, i, qty=10)
    assert fresh(e, i).status == "AT_VENDOR"
    j, _ = DcLinkService.cancel_with_dc(e.db, str(i.id), "changed mind", user=e.admin)
    assert j.status == "CANCELLED" and wip(e, "F1").inproc_qty == 10


def test_if_dc_software_refuses_oms_keeps_the_trip_exactly_as_it_was(link):
    e = link
    i = plan(e, qty=10)
    fulfilled(e, i)
    _dc_answers(e, 409, "DC is dispatched; only a DC that has not been dispatched can be removed.")
    with refused(409, "not removed"):
        DcLinkService.cancel_with_dc(e.db, str(i.id), "try", user=e.admin)
    j = fresh(e, i)
    assert j.status == "DC_CREATED" and j.cancel_reason is None and _t(e, i).status == "AT_VENDOR"
    assert wip(e, "F1").inproc_qty == 0
    assert e.db.query(DcOutboundEvent).count() == 0
    assert e.db.query(AuditLog).filter(AuditLog.action == "VENDOR_TRIP_CANCELLED_WITH_DC").count() == 0
    counted_once(e)


def test_a_dc_outage_still_cancels_and_the_delete_is_retried(link):
    e = link
    i = plan(e, qty=10)
    fulfilled(e, i)
    e.dc_down = True
    j, _ = DcLinkService.cancel_with_dc(e.db, str(i.id), "vendor closed", user=e.admin)
    assert j.status == "CANCELLED" and _t(e, i).status == "CANCELLED"
    pend = e.db.query(DcOutboundEvent).filter(DcOutboundEvent.status == "PENDING").all()
    assert [p.event_type for p in pend] == ["cancel-dc"]
    assert json.loads(pend[0].payload)["path"] == "/api/integrations/oms/cancel-dc"
    assert json.loads(pend[0].payload)["body"]["reason"] == "vendor closed"
    e.dc_down = False
    assert DcLinkService.retry_outbound(e.db) == 1
    assert to_dc(e, "cancel-dc")[-1]["body"]["event_id"] == pend[0].event_id
    assert e.db.query(DcOutboundEvent).filter(DcOutboundEvent.status == "PENDING").count() == 0


def test_nothing_received_is_the_only_time_a_dc_trip_can_be_cancelled(link):
    e = link
    k = plan(e, qty=2, stage="F1")
    i = plan(e, qty=8)
    land_at(e, i, "FI")                                                            # Store counted the 8 pieces
    with refused(409, "cancelled only before anything is received"):
        DcLinkService.cancel_with_dc(e.db, str(i.id), "too late", user=e.admin)
    assert not to_dc(e, "cancel-dc")
    with refused(409, "not created a DC"):
        DcLinkService.cancel_with_dc(e.db, str(k.id), "no dc yet", user=e.admin)


def test_a_reason_is_required_and_only_scm_or_admin_may_do_it(link):
    e = link
    i = plan(e, qty=10)
    fulfilled(e, i)
    with refused(400, "reason"):
        DcLinkService.cancel_with_dc(e.db, str(i.id), "  ", user=e.admin)
    for other in (e.scm, e.f1sup):                                                 # SP manager and gate supervisors may not
        with refused(403):
            DcLinkService.cancel_with_dc(e.db, str(i.id), "no right", user=other)
    assert fresh(e, i).status == "DC_CREATED" and not to_dc(e, "cancel-dc")


def test_http_cancel_of_a_dc_trip(client, link):
    e = link
    i = plan(e, qty=10)
    fulfilled(e, i)
    tid = str(i.trip_id)
    r = client.post(f"/api/v1/vendor/trips/{tid}/cancel", json={"reason": "by hand"})   # e.scm is an SP manager: refused
    assert r.status_code == 403 and fresh(e, i).status == "DC_CREATED"
    app.dependency_overrides[get_current_user] = lambda: _scm(e)
    assert client.post(f"/api/v1/vendor/trips/{tid}/cancel", json={"reason": "ab"}).status_code in (400, 422)
    r = client.post(f"/api/v1/vendor/trips/{tid}/cancel", json={"reason": "Vendor cannot take it"})
    assert r.status_code == 200 and r.json()["success"], r.text
    j = fresh(e, i)
    assert j.status == "CANCELLED" and to_dc(e, "cancel-dc")
    counted_once(e)
    # the intent route does the same for a second dispatch
    k = plan(e, qty=3)
    fulfilled(e, k, dc="DC-78")
    r = client.post(f"/api/v1/vendor/intents/{k.id}/cancel-with-dc", json={"reason": "also cancelled"})
    assert r.status_code == 200 and r.json()["status"] == "CANCELLED" and r.json()["cancellable_with_dc"] is False


def test_trip_list_flags_trips_that_belong_to_a_live_dc_dispatch(link):
    from app.services.vendor_service import VendorService
    e = link
    i = plan(e, qty=10)
    fulfilled(e, i)
    rows = VendorService.list_dispatches(e.db, status_filter="ALL", search=None, limit=50, offset=0)
    assert [r["dc_linked"] for r in rows] == [True]
    DcLinkService.cancel_with_dc(e.db, str(i.id), "gone", user=e.admin)
    rows = VendorService.list_dispatches(e.db, status_filter="ALL", search=None, limit=50, offset=0)
    assert [r["dc_linked"] for r in rows] == [False]
