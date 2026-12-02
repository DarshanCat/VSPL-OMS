"""OMS -> MMS rejected-material notices (docs/oms-mms-contract.md). Off by default; queued after an MRB decision;
retried until MMS takes it; never breaks the MRB decision."""
import json
import urllib.error

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.core.database import Base
from app.models.mms_notice import MmsRejectionNotice
from app.models.mrb import MRBReview
from app.models.order import Customer, Order, OrderStatus, Part
from app.models.work_order import WorkOrder
from app.services import mms_link_service as mod
from app.services.mms_link_service import MmsLinkService


class _Resp:
    def __init__(self, status=201):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@pytest.fixture()
def db(monkeypatch):
    monkeypatch.setattr(settings, "MMS_INTEGRATION_ENABLED", True)
    monkeypatch.setattr(settings, "MMS_API_URL", "https://mms.example.test")
    mod.set_token_provider(lambda aud: f"token-for-{aud}")
    mod.set_spawner(lambda fn: None)          # by default the commit listener queues nothing to send on its own
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    s = sessionmaker(bind=engine, autoflush=False)()
    cust = Customer(name="C", customer_code="C1")
    part = Part(part_number="P-9", description="Bracket")
    s.add_all([cust, part]); s.flush()
    order = Order(customer_id=cust.id, part_id=part.id, customer_po="PO-1", po_qty=20, status=OrderStatus.ACCEPT)
    s.add(order); s.flush()
    s.add(WorkOrder(wo_number="WO-9", order_id=order.id, physical_wo_qty=20, current_stage="F1", heat_number="H-1"))
    s.commit()
    yield s
    s.close()
    mod.set_token_provider(None)
    mod.set_spawner(None)


def _mrb(db, **kw):
    wo = db.query(WorkOrder).first()
    base = dict(mrb_number=f"MRB-{db.query(MRBReview).count() + 1:05d}", work_order_id=wo.id, stage="F1", heat_number="H-1",
                reported_ok_qty=8, reported_reject_qty=2, status="PENDING", disposition="PENDING")
    base.update(kw)
    m = MRBReview(**base)
    db.add(m); db.commit()
    return m


def _fake_post(monkeypatch, status=201, calls=None):
    def fake(req, timeout=0):
        if calls is not None:
            calls.append((req.full_url, req.headers, json.loads(req.data)))
        return _Resp(status)
    monkeypatch.setattr(mod.urllib.request, "urlopen", fake)


def test_off_by_default_queues_nothing(db, monkeypatch):
    monkeypatch.setattr(settings, "MMS_INTEGRATION_ENABLED", False)
    m = _mrb(db, status="APPROVED", verified_ok_qty=8, verified_reject_qty=2, reviewed_by_name="QA One")
    assert MmsLinkService.process_mrb_changes(db, [m.id]) == 0
    assert db.query(MmsRejectionNotice).count() == 0


def test_decided_ticket_with_rejects_is_queued_once_with_the_lot_details(db):
    m = _mrb(db, status="ADJUSTED", verified_ok_qty=7, verified_reject_qty=3, verified_defect_code="SH01",
             review_notes="Shrinkage", reviewed_by_name="QA One")
    assert MmsLinkService.process_mrb_changes(db, [m.id]) == 1
    assert MmsLinkService.process_mrb_changes(db, [m.id]) == 0          # second look: nothing new
    n = db.query(MmsRejectionNotice).one()
    body = json.loads(n.payload)
    assert n.pieces == 3 and n.status == "PENDING"
    assert body["mrb_number"] == m.mrb_number and body["work_order_number"] == "WO-9" and body["part_number"] == "P-9"
    assert body["heat_number"] == "H-1" and body["pieces"] == 3 and body["defect_code"] == "SH01" and body["reason"] == "Shrinkage"


def test_scrapped_rejects_are_sent(db):
    m = _mrb(db, status="ADJUSTED", verified_ok_qty=8, verified_reject_qty=2, disposition="SCRAP", reviewed_by_name="QA One")
    assert MmsLinkService.process_mrb_changes(db, [m.id]) == 1
    assert db.query(MmsRejectionNotice).one().pieces == 2


def test_verified_ok_label_does_not_hide_rejected_pieces(db):
    """The MRB form saves VERIFIED_OK by default; QA then enters rejected pieces without changing the dropdown."""
    m = _mrb(db, status="ADJUSTED", verified_ok_qty=3, verified_reject_qty=2, disposition="VERIFIED_OK", reviewed_by_name="QA One")
    assert MmsLinkService.process_mrb_changes(db, [m.id]) == 1
    assert db.query(MmsRejectionNotice).one().pieces == 2


@pytest.mark.parametrize("disposition", ["REWORK", "CONCESSION", "RECLASSIFY_OK", "RETURN_TO_SUPPLIER"])
def test_pieces_that_stay_in_production_or_go_back_to_a_supplier_are_not_sent(db, disposition):
    m = _mrb(db, status="ADJUSTED", verified_ok_qty=8, verified_reject_qty=2, disposition=disposition, reviewed_by_name="QA One")
    assert MmsLinkService.process_mrb_changes(db, [m.id]) == 0


def test_nothing_for_pending_zero_rejects_or_system_tickets(db):
    pending = _mrb(db)                                                                   # not decided yet
    clean = _mrb(db, status="APPROVED", reported_reject_qty=0, verified_reject_qty=0, reviewed_by_name="QA One")
    system = _mrb(db, status="APPROVED", verified_reject_qty=2, reviewed_by_name="System (vendor return)")
    assert MmsLinkService.process_mrb_changes(db, [pending.id, clean.id, system.id]) == 0


def test_whole_ticket_rejected_sends_every_piece(db):
    m = _mrb(db, status="REJECTED", reviewed_by_name="QA One")        # 8 ok + 2 reject reported
    MmsLinkService.process_mrb_changes(db, [m.id])
    assert db.query(MmsRejectionNotice).one().pieces == 10


def test_send_uses_service_token_and_marks_sent(db, monkeypatch):
    calls = []
    _fake_post(monkeypatch, 201, calls)
    m = _mrb(db, status="APPROVED", verified_reject_qty=2, reviewed_by_name="QA One")
    MmsLinkService.process_mrb_changes(db, [m.id])
    assert MmsLinkService.retry_pending(db) == 1
    url, headers, body = calls[0]
    assert url == "https://mms.example.test/api/v1/oms-notices"
    assert headers["Authorization"] == "Bearer token-for-https://mms.example.test"
    assert body["mrb_id"] == str(m.id)
    n = db.query(MmsRejectionNotice).one()
    assert n.status == "SENT" and n.attempts == 1 and n.sent_at is not None
    assert MmsLinkService.retry_pending(db) == 0                      # nothing left to send


def test_failed_send_stays_queued_and_is_retried(db, monkeypatch):
    m = _mrb(db, status="APPROVED", verified_reject_qty=2, reviewed_by_name="QA One")
    MmsLinkService.process_mrb_changes(db, [m.id])

    def down(req, timeout=0):
        raise urllib.error.URLError("unreachable")
    monkeypatch.setattr(mod.urllib.request, "urlopen", down)
    assert MmsLinkService.retry_pending(db) == 0
    n = db.query(MmsRejectionNotice).one()
    assert n.status == "PENDING" and n.attempts == 1 and "Could not reach MMS" in n.last_error
    _fake_post(monkeypatch, 201)
    assert MmsLinkService.retry_pending(db) == 1
    db.refresh(n)
    assert n.status == "SENT" and n.last_error is None


def test_mms_refusal_is_recorded_not_raised(db, monkeypatch):
    def refuse(req, timeout=0):
        raise urllib.error.HTTPError(req.full_url, 409, "conflict", {}, __import__("io").BytesIO(b'{"detail":"different details"}'))
    monkeypatch.setattr(mod.urllib.request, "urlopen", refuse)
    m = _mrb(db, status="APPROVED", verified_reject_qty=2, reviewed_by_name="QA One")
    MmsLinkService.process_mrb_changes(db, [m.id])
    assert MmsLinkService.retry_pending(db) == 0
    assert "409" in db.query(MmsRejectionNotice).one().last_error


def test_token_failure_is_recorded_not_raised(db, monkeypatch):
    def boom(aud):
        raise RuntimeError("no credentials")
    mod.set_token_provider(boom)
    m = _mrb(db, status="APPROVED", verified_reject_qty=2, reviewed_by_name="QA One")
    MmsLinkService.process_mrb_changes(db, [m.id])
    assert MmsLinkService.retry_pending(db) == 0
    assert "no credentials" in db.query(MmsRejectionNotice).one().last_error


def test_mrb_decision_commit_queues_and_sends_without_touching_the_ticket(db, monkeypatch):
    """The real path: a commit that decides an MRB ticket is noticed by the session listener."""
    calls = []
    _fake_post(monkeypatch, 201, calls)
    mod.set_spawner(lambda fn: fn())          # run the background send inline
    m = _mrb(db)
    bind = db.get_bind()
    with Session(bind=bind) as s:
        t = s.query(MRBReview).filter(MRBReview.id == m.id).one()
        t.status, t.verified_ok_qty, t.verified_reject_qty, t.reviewed_by_name = "APPROVED", 8, 2, "QA One"
        s.commit()
    with Session(bind=bind) as s:
        n = s.query(MmsRejectionNotice).one()
        assert n.status == "SENT" and n.pieces == 2
        t = s.query(MRBReview).filter(MRBReview.id == m.id).one()
        assert t.status == "APPROVED" and t.verified_reject_qty == 2           # the MRB decision is untouched
    assert len(calls) == 1


def test_a_broken_link_never_blocks_the_mrb_decision(db, monkeypatch):
    def boom(fn):
        raise RuntimeError("cannot start worker")
    mod.set_spawner(boom)
    m = _mrb(db)
    with Session(bind=db.get_bind()) as s:
        t = s.query(MRBReview).filter(MRBReview.id == m.id).one()
        t.status, t.verified_reject_qty, t.reviewed_by_name = "APPROVED", 2, "QA One"
        s.commit()                                                              # must not raise
    with Session(bind=db.get_bind()) as s:
        assert s.query(MRBReview).filter(MRBReview.id == m.id).one().status == "APPROVED"
