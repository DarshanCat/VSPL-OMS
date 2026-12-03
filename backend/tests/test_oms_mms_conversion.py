"""Conversion material from MMS stock: the Planner reserves pieces of a GRN lot for a work order; OAR comes from the work order."""
import io
import json
import urllib.error

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.core.database import Base
from app.models.mms_conversion import MmsConversionReservation
from app.models.order import Customer, Order, OrderStatus, Part
from app.models.work_order import WorkOrder, WOStatus
from app.services import mms_conversion_service as mod
from app.services import mms_link_service as link
from app.services.mms_conversion_service import MmsConversionService


class _Resp:
    def __init__(self, payload):
        self._b = json.dumps(payload).encode()

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeMms:
    """Stands in for MMS: 60 pieces in lot 11, reservations held in memory."""

    def __init__(self):
        self.calls, self.res, self.fail = [], {}, None

    def __call__(self, req, timeout=None):
        path, method = req.full_url.split("example.test")[1], req.get_method()
        body = json.loads(req.data) if req.data else None
        self.calls.append((method, path, body, req.headers.get("Authorization")))
        if self.fail:
            raise urllib.error.HTTPError(req.full_url, self.fail[0], "x", {}, io.BytesIO(json.dumps({"detail": self.fail[1]}).encode()))
        if path.endswith("/conversion-stock"):
            return _Resp({"items": [{"item_id": 1, "item_code": "FDY-RM-700", "item_name": "Lakshmi profile", "oms_part_number": "LAK",
                                     "pieces_available": "60", "lots": [{"lot_entry_id": 11, "grn_number": "GRN-390", "pieces_available": "60"}]}]})
        if method == "POST" and path.endswith("/reservations"):
            out = []
            for l in body["lines"]:
                rid = len(self.res) + 1
                self.res[rid] = {"id": rid, "oms_wo_id": body["oms_wo_id"], "oms_wo_number": body["oms_wo_number"], "oar_reference": body["oar_reference"],
                                 "item_code": "FDY-RM-700", "item_name": "Lakshmi profile", "lot_entry_id": l["lot_entry_id"], "grn_number": "GRN-390",
                                 "pieces": str(l["pieces"]), "status": "RESERVED", "issue_slip_number": None, "issued_at": None, "cancel_reason": None}
                out.append(self.res[rid])
            return _Resp(out)
        if method == "POST" and path.endswith("/cancel"):
            rid = int(path.split("/")[-2])
            self.res[rid].update(status="CANCELLED", cancel_reason=body["reason"])
            return _Resp(self.res[rid])
        if method == "GET" and "/reservations" in path:
            return _Resp(list(self.res.values()))
        raise AssertionError(path)


@pytest.fixture()
def env(monkeypatch):
    monkeypatch.setattr(settings, "MMS_INTEGRATION_ENABLED", True)
    monkeypatch.setattr(settings, "MMS_API_URL", "https://mms.example.test")
    link.set_token_provider(lambda aud: f"token-for-{aud}")
    fake = FakeMms()
    monkeypatch.setattr(mod.urllib.request, "urlopen", fake)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    s = sessionmaker(bind=engine, autoflush=False)()
    cust = Customer(name="C", customer_code="C1")
    part = Part(part_number="P-9", description="Bracket")
    s.add_all([cust, part]); s.flush()
    order = Order(customer_id=cust.id, part_id=part.id, customer_po="PO-1", po_qty=20, status=OrderStatus.ACCEPT, oar_number="OAR-0007")
    s.add(order); s.flush()
    s.add(WorkOrder(wo_number="WO-9", order_id=order.id, physical_wo_qty=20, current_stage="F1"))
    s.add(WorkOrder(wo_number="WO-OLD", order_id=order.id, physical_wo_qty=5, current_stage="F1", status=WOStatus.CLOSED))
    s.commit()
    yield s, fake
    s.close()
    link.set_token_provider(None)


LINE = {"oms_part_number": "LAK", "lot_entry_id": 11, "pieces": 20}


class _U:
    full_name = "Plan Ner"


def test_off_when_link_is_off(env, monkeypatch):
    s, _ = env
    monkeypatch.setattr(settings, "MMS_INTEGRATION_ENABLED", False)
    with pytest.raises(HTTPException) as e:
        MmsConversionService.stock()
    assert e.value.status_code == 503


def test_stock_is_read_from_mms_with_service_token(env):
    _, fake = env
    assert MmsConversionService.stock()["items"][0]["item_code"] == "FDY-RM-700"
    assert fake.calls[0][3] == "Bearer token-for-https://mms.example.test"


def test_reserve_sends_wo_and_oar_taken_from_the_work_order(env):
    s, fake = env
    rows = MmsConversionService.reserve(s, _U(), "WO-9", [LINE])
    sent = fake.calls[-1][2]
    assert sent["oms_wo_number"] == "WO-9" and sent["oar_reference"] == "OAR-0007" and sent["oms_wo_id"]
    assert rows[0]["status"] == "RESERVED" and rows[0]["pieces"] == 20 and rows[0]["grn_number"] == "GRN-390"
    assert rows[0]["oar_reference"] == "OAR-0007" and rows[0]["created_by"] == "Plan Ner"
    assert s.query(MmsConversionReservation).count() == 1


def test_unknown_or_closed_work_order_is_refused_before_calling_mms(env):
    s, fake = env
    for wo, code in (("WO-NONE", 404), ("WO-OLD", 409)):
        with pytest.raises(HTTPException) as e:
            MmsConversionService.reserve(s, _U(), wo, [LINE])
        assert e.value.status_code == code
    assert fake.calls == []


def test_mms_refusal_is_shown_and_nothing_stored(env):
    s, fake = env
    fake.fail = (409, "Only 5 pieces are available in lot 11.")
    with pytest.raises(HTTPException) as e:
        MmsConversionService.reserve(s, _U(), "WO-9", [LINE])
    assert e.value.status_code == 409 and "Only 5 pieces" in e.value.detail
    assert s.query(MmsConversionReservation).count() == 0


def test_resend_is_stored_once(env):
    s, fake = env
    MmsConversionService.reserve(s, _U(), "WO-9", [LINE])
    # real MMS answers a resent reservation with the same id, so replay the stored answer
    stored = list(fake.res.values())
    fake.__class__.__call__, original = (lambda self, req, timeout=None: _Resp(stored)), fake.__class__.__call__
    try:
        MmsConversionService.reserve(s, _U(), "WO-9", [LINE])
    finally:
        fake.__class__.__call__ = original
    assert s.query(MmsConversionReservation).count() == 1


def test_cancel_then_sync_picks_up_issue(env):
    s, fake = env
    MmsConversionService.reserve(s, _U(), "WO-9", [LINE, {**LINE, "lot_entry_id": 12}])
    first, second = s.query(MmsConversionReservation).order_by(MmsConversionReservation.mms_reservation_id).all()
    assert MmsConversionService.cancel(s, first.id, "WO dropped")["status"] == "CANCELLED"
    fake.res[second.mms_reservation_id].update(status="ISSUED", issue_slip_number="ISS-1", issued_at="2026-12-04T10:00:00Z")
    assert MmsConversionService.sync(s) == 1
    s.refresh(second)
    assert second.status == "ISSUED" and second.issue_slip_number == "ISS-1" and second.issued_at is not None
    assert MmsConversionService.sync(s) == 0


def test_lookup_shows_oar_for_the_chosen_work_order(env):
    s, _ = env
    info = MmsConversionService.lookup_work_order(s, "WO-9")
    assert info["oar_reference"] == "OAR-0007" and info["part_number"] == "P-9"
