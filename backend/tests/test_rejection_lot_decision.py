"""Planner decision for a rejected lot (Rejection Stock): CONVERSION goes through the existing Rejection Tracking disposition, MELTING
is recorded as scrap sent for melting and queued to MMS. One decision per lot; never without Stores' GRN; never double-counting pieces."""
import json
import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.core.database import Base
from app.models.audit import AuditLog
from app.models.conversion import Conversion
from app.models.mms_notice import MmsRejectionGrn, MmsRejectionNotice, RejectionLotDecision
from app.models.mrb import MRBReview
from app.models.nc import NCRecord, next_nc_number
from app.models.order import Customer, Order, OrderStatus, Part
from app.models.rejection_disposition import RejectionDisposition
from app.models.user import User, UserRole
from app.models.work_order import WorkOrder
from app.schemas.conversion_mapping import ConversionMappingCreate
from app.services import mms_link_service as mms_mod
from app.services import rejection_decision_service as dec_mod
from app.services.conversion_mapping_service import ConversionMappingService
from app.services.mms_link_service import MmsLinkService
from app.services.rejection_decision_service import LotDecisionRequest, RejectionDecisionService
from app.services.rejection_service import _consumed_qty
from app.services.seed_service import seed_database_if_empty


class Env:
    pass


@pytest.fixture()
def env(monkeypatch):
    monkeypatch.setattr(settings, "MMS_INTEGRATION_ENABLED", True)
    monkeypatch.setattr(settings, "MMS_API_URL", "https://mms.example.test")
    mms_mod.set_token_provider(lambda aud: "tok")
    mms_mod.set_spawner(lambda fn: None)                     # no background thread in tests
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(autocommit=False, autoflush=False, bind=engine)()
    seed_database_if_empty(db)
    e = Env()
    e.db = db
    e.planner = db.query(User).filter(User.role == UserRole.PLANNER).first()
    e.admin = db.query(User).filter(User.role == UserRole.ADMIN).first()

    def lot(part_number, rejected=20, counted=None, book_grn=True, weight="125.5", mrb_no=None):
        """A rejected lot: customer order -> work order with an F1 rejection (its Rejection Tracking record) -> MRB ticket -> MMS notice (+GRN)."""
        cust = Customer(name="Lot Test Co", customer_code=f"C-{uuid.uuid4().hex[:6]}")
        part = Part(part_number=part_number, description=f"{part_number} casting")
        db.add_all([cust, part]); db.flush()
        order = Order(customer_id=cust.id, part_id=part.id, customer_po=f"PO-{uuid.uuid4().hex[:8]}", po_qty=100,
                      oar_number=f"OAR-{uuid.uuid4().hex[:8]}", status=OrderStatus.ACCEPT)
        db.add(order); db.flush()
        wo_no = f"WO-{uuid.uuid4().hex[:8]}"
        wo = WorkOrder(wo_number=wo_no, order_id=order.id, physical_wo_qty=100, current_stage="F1")
        db.add(wo); db.flush()
        nc = NCRecord(nc_number=next_nc_number(db), work_order_id=wo.id, stage="F1", defect_code="DEF-POROSITY", qty=rejected,
                      status="Open", source_type="REJECTION", disposition="Scrap")
        db.add(nc)
        m = MRBReview(mrb_number=mrb_no or f"MRB-{uuid.uuid4().hex[:5]}", work_order_id=wo.id, stage="F1", reported_ok_qty=0,
                      reported_reject_qty=rejected, status="ADJUSTED", disposition="SCRAP", verified_ok_qty=0,
                      verified_reject_qty=rejected, reviewed_by_name="QA One")
        db.add(m); db.flush()
        body = {"mrb_id": str(m.id), "mrb_number": m.mrb_number, "work_order_number": wo_no, "part_number": part_number, "pieces": rejected, "reviewed_by": "QA One"}
        db.add(MmsRejectionNotice(mrb_id=m.id, mrb_number=m.mrb_number, pieces=rejected, payload=json.dumps(body), status="SENT"))
        if book_grn:
            db.add(MmsRejectionGrn(mrb_id=m.id, grn_number=f"RGRN-{uuid.uuid4().hex[:6]}", pieces_notified=rejected,
                                   pieces_received=counted or rejected, weight_kg=weight, created_by="stores"))
        db.commit()
        return str(m.id), wo_no, nc.nc_number

    def dest_oar(part_number):
        part = db.query(Part).filter(Part.part_number == part_number).first()
        return db.query(Order).filter(Order.part_id == part.id).first().oar_number

    def map_parts(a, b, kind="PART_TO_PART"):
        ConversionMappingService.create_mapping(db, ConversionMappingCreate(source_part_number=a, destination_part_number=b, conversion_type=kind), current_user=e.planner)

    e.lot, e.dest_oar, e.map = lot, dest_oar, map_parts
    yield e
    mms_mod.set_token_provider(None)
    mms_mod.set_spawner(None)
    db.close()


def _conv(oar, cwo=None, stage="F1", **kw):
    return LotDecisionRequest(decision="CONVERSION", conversion_wo_number=cwo or f"C-{uuid.uuid4().hex[:6]}", destination_oar_number=oar,
                              entry_stage=stage, reason="Customer order needs it", **kw)


MELT = LotDecisionRequest(decision="MELTING")


# --------------------------------------------------------------------------------------------- preconditions
def test_lot_without_a_grn_cannot_be_decided(env):
    mrb, _, _ = env.lot("LD-A1", book_grn=False)
    with pytest.raises(HTTPException) as x:
        RejectionDecisionService.decide(env.db, mrb, MELT, env.planner)
    assert x.value.status_code == 409 and "GRN" in x.value.detail
    assert env.db.query(RejectionLotDecision).count() == 0


def test_unknown_lot_is_404(env):
    with pytest.raises(HTTPException) as x:
        RejectionDecisionService.decide(env.db, str(uuid.uuid4()), MELT, env.planner)
    assert x.value.status_code == 404


def test_a_lot_can_be_decided_only_once(env):
    mrb, _, _ = env.lot("LD-A2")
    RejectionDecisionService.decide(env.db, mrb, MELT, env.planner)
    for req in (MELT, LotDecisionRequest(decision="CONVERSION", conversion_wo_number="X", destination_oar_number="Y", entry_stage="F1", reason="abc")):
        with pytest.raises(HTTPException) as x:
            RejectionDecisionService.decide(env.db, mrb, req, env.planner)
        assert x.value.status_code == 409 and "already been decided" in x.value.detail
    assert env.db.query(RejectionLotDecision).count() == 1


# --------------------------------------------------------------------------------------------- conversion
def test_conversion_creates_the_work_order_from_the_counted_pieces_and_consumes_them_once(env):
    mrb, wo_no, nc_no = env.lot("LD-SRC-1", rejected=20, counted=18)
    env.lot("LD-DST-1", rejected=1)
    env.map("LD-SRC-1", "LD-DST-1")
    oar = env.dest_oar("LD-DST-1")
    d = RejectionDecisionService.decide(env.db, mrb, _conv(oar, cwo="C-9001"), env.planner)
    assert d.decision == "CONVERSION" and d.pieces == 18 and d.conversion_wo_number == "C-9001"
    assert d.destination_part_number == "LD-DST-1" and d.nc_number == nc_no and d.mms_status == "PENDING"
    new_wo = env.db.query(WorkOrder).filter(WorkOrder.wo_number == "C-9001").one()
    assert new_wo.physical_wo_qty == 18                                     # the COUNTED pieces, not the 20 OMS first reported
    conv = env.db.query(Conversion).filter(Conversion.conversion_wo_number == "C-9001").one()
    nc = env.db.query(NCRecord).filter(NCRecord.nc_number == nc_no).one()
    assert conv.quantity == 18 and conv.nc_record_id == nc.id
    assert _consumed_qty(env.db, nc.id) == 18                               # Rejection Tracking now knows 18 of 20 are handled


def test_conversion_needs_an_approved_destination_part(env):
    mrb, _, nc_no = env.lot("LD-SRC-2")
    env.lot("LD-DST-2", rejected=1)                                          # exists, but NO mapping to it
    with pytest.raises(HTTPException) as x:
        RejectionDecisionService.decide(env.db, mrb, _conv(env.dest_oar("LD-DST-2")), env.planner)
    assert x.value.status_code == 400 and "not an approved conversion" in x.value.detail
    assert env.db.query(RejectionLotDecision).count() == 0 and env.db.query(WorkOrder).filter(WorkOrder.wo_number.like("C-%")).count() == 0
    nc = env.db.query(NCRecord).filter(NCRecord.nc_number == nc_no).one()
    assert _consumed_qty(env.db, nc.id) == 0                                 # nothing was consumed


@pytest.mark.parametrize("bad", [{"conversion_wo_number": ""}, {"destination_oar_number": ""}, {"entry_stage": ""}, {"entry_stage": "ZZ"}, {"reason": "x"}])
def test_conversion_form_must_be_complete(env, bad):
    mrb, _, _ = env.lot("LD-SRC-3")
    env.lot("LD-DST-3", rejected=1)
    env.map("LD-SRC-3", "LD-DST-3")
    base = dict(decision="CONVERSION", conversion_wo_number="C-9100", destination_oar_number=env.dest_oar("LD-DST-3"), entry_stage="F1", reason="ok reason")
    base.update(bad)
    with pytest.raises(HTTPException) as x:
        RejectionDecisionService.decide(env.db, mrb, LotDecisionRequest(**base), env.planner)
    assert x.value.status_code == 400
    assert env.db.query(RejectionLotDecision).count() == 0


def test_duplicate_conversion_work_order_name_saves_nothing(env):
    mrb1, _, _ = env.lot("LD-SRC-4a")
    mrb2, _, _ = env.lot("LD-SRC-4b")
    env.lot("LD-DST-4", rejected=1)
    env.map("LD-SRC-4a", "LD-DST-4"); env.map("LD-SRC-4b", "LD-DST-4")
    oar = env.dest_oar("LD-DST-4")
    RejectionDecisionService.decide(env.db, mrb1, _conv(oar, cwo="C-9200"), env.planner)
    with pytest.raises(HTTPException) as x:
        RejectionDecisionService.decide(env.db, mrb2, _conv(oar, cwo="C-9200"), env.planner)
    assert x.value.status_code == 400 and "already exists" in x.value.detail
    assert env.db.query(RejectionLotDecision).count() == 1                  # the second lot stays undecided and can be retried


def test_pieces_already_handled_in_rejection_tracking_cannot_be_converted_again(env):
    """Quality already dispositioned 15 of the 20 pieces in Rejection Tracking; only 5 are left, so an 18-piece lot cannot convert."""
    from app.schemas.rejection import DispositionCreate
    from app.services.rejection_service import RejectionService
    mrb, _, nc_no = env.lot("LD-SRC-5", rejected=20, counted=18)
    env.lot("LD-DST-5", rejected=1)
    env.map("LD-SRC-5", "LD-DST-5")
    RejectionService.create_disposition(env.db, DispositionCreate(nc_number=nc_no, action="DEVIATION_ACCEPT", quantity=15, reason="accepted by customer"),
                                        current_user=env.admin)
    with pytest.raises(HTTPException) as x:
        RejectionDecisionService.decide(env.db, mrb, _conv(env.dest_oar("LD-DST-5")), env.planner)
    assert x.value.status_code == 409 and "Rejection Tracking" in x.value.detail
    assert env.db.query(RejectionLotDecision).count() == 0


def test_conversion_options_list_only_active_approved_destinations(env):
    mrb, wo_no, nc_no = env.lot("LD-SRC-6", rejected=20, counted=18)
    env.lot("LD-DST-6", rejected=1); env.lot("LD-OTHER-6", rejected=1)
    env.map("LD-SRC-6", "LD-DST-6")
    o = RejectionDecisionService.options(env.db, mrb)
    assert o["work_order_number"] == wo_no and o["source_part_number"] == "LD-SRC-6" and o["pieces"] == 18 and o["weight_kg"] == "125.5000"
    assert [m["destination_part_number"] for m in o["approved_destinations"]] == ["LD-DST-6"]
    assert o["tracking_record"] == {"nc_number": nc_no, "remaining": 20} and o["already_decided"] is False and "F1" in o["entry_stages"]


# --------------------------------------------------------------------------------------------- melting
def test_melting_records_scrap_sent_for_melting_in_rejection_tracking_and_queues_for_mms(env):
    mrb, _, nc_no = env.lot("LD-M-1", rejected=20, counted=18)
    d = RejectionDecisionService.decide(env.db, mrb, LotDecisionRequest(decision="MELTING", remarks="Not convertible"), env.planner)
    assert d.decision == "MELTING" and d.pieces == 18 and d.mms_status == "PENDING" and d.conversion_wo_number is None
    nc = env.db.query(NCRecord).filter(NCRecord.nc_number == nc_no).one()
    disp = env.db.query(RejectionDisposition).filter(RejectionDisposition.nc_record_id == nc.id).one()
    assert disp.action == "SCRAP" and disp.quantity == 18 and disp.melting_status == "SENT_FOR_MELTING"
    assert disp.melting_destination.startswith("MMS Stores") and disp.authorized_by_name == env.planner.full_name
    assert _consumed_qty(env.db, nc.id) == 18 and nc.status != "Closed"      # 2 pieces still open in tracking
    assert "Recorded as scrap" in d.tracking_note
    assert env.db.query(WorkOrder).filter(WorkOrder.wo_number.like("C-%")).count() == 0   # melting never creates a work order
    assert env.db.query(AuditLog).filter(AuditLog.action == "REJECTION_LOT_MELTING").count() == 1


def test_melting_the_whole_record_closes_it_and_blocks_a_later_conversion_of_the_same_pieces(env):
    mrb, _, nc_no = env.lot("LD-M-2", rejected=20, counted=20)
    RejectionDecisionService.decide(env.db, mrb, MELT, env.planner)
    nc = env.db.query(NCRecord).filter(NCRecord.nc_number == nc_no).one()
    assert nc.status == "Closed" and nc.date_closed is not None
    from app.schemas.rejection import DispositionCreate
    from app.services.rejection_service import RejectionService
    with pytest.raises(HTTPException) as x:                                  # Quality tries to scrap them again in Rejection Tracking
        RejectionService.create_disposition(env.db, DispositionCreate(nc_number=nc_no, action="SCRAP", quantity=5, reason="again"), current_user=env.admin)
    assert x.value.status_code == 400


def test_melting_without_a_matching_tracking_record_still_saves_the_decision(env):
    mrb, _, nc_no = env.lot("LD-M-3", rejected=20)
    env.db.query(NCRecord).filter(NCRecord.nc_number == nc_no).update({"qty": 1})   # tracking record too small for the lot
    env.db.commit()
    d = RejectionDecisionService.decide(env.db, mrb, MELT, env.planner)
    assert d.decision == "MELTING" and d.nc_number is None and "only the decision was saved" in d.tracking_note
    assert env.db.query(RejectionDisposition).count() == 0


# --------------------------------------------------------------------------------------------- sending to MMS
def test_decision_is_sent_to_mms_and_retried_when_mms_is_down(env, monkeypatch):
    import urllib.error
    mrb, _, _ = env.lot("LD-S-1", counted=18)
    d = RejectionDecisionService.decide(env.db, mrb, MELT, env.planner)

    def down(req, timeout=0):
        raise urllib.error.URLError("unreachable")
    monkeypatch.setattr(mms_mod.urllib.request, "urlopen", down)
    assert RejectionDecisionService.send_pending(env.db) == 0
    env.db.refresh(d)
    assert d.mms_status == "PENDING" and d.mms_attempts == 1 and "Could not reach MMS" in d.mms_error

    calls = []

    class Resp:
        status = 201
        def __enter__(self): return self
        def __exit__(self, *a): return False
    monkeypatch.setattr(mms_mod.urllib.request, "urlopen", lambda req, timeout=0: (calls.append((req.full_url, json.loads(req.data))) or Resp()))
    assert RejectionDecisionService.send_pending(env.db) == 1
    env.db.refresh(d)
    assert d.mms_status == "SENT" and d.mms_error is None and d.mms_sent_at is not None
    url, body = calls[0]
    assert url == "https://mms.example.test/api/v1/oms-notices/decision"
    assert body["mrb_id"] == mrb and body["decision"] == "MELTING" and body["decided_by"] == env.planner.full_name
    assert RejectionDecisionService.send_pending(env.db) == 0


def test_mms_refusal_is_recorded_not_raised_and_the_decision_stays_saved(env, monkeypatch):
    import io, urllib.error
    mrb, _, _ = env.lot("LD-S-2")
    d = RejectionDecisionService.decide(env.db, mrb, MELT, env.planner)

    def refuse(req, timeout=0):
        raise urllib.error.HTTPError(req.full_url, 503, "x", {}, io.BytesIO(b'{"detail":"stock item is not configured in MMS"}'))
    monkeypatch.setattr(mms_mod.urllib.request, "urlopen", refuse)
    assert RejectionDecisionService.send_pending(env.db) == 0
    env.db.refresh(d)
    assert d.mms_status == "PENDING" and "503" in d.mms_error and "not configured" in d.mms_error
    assert env.db.query(RejectionLotDecision).count() == 1


def test_nothing_is_sent_when_the_link_is_off(env, monkeypatch):
    mrb, _, _ = env.lot("LD-S-3")
    RejectionDecisionService.decide(env.db, mrb, MELT, env.planner)
    monkeypatch.setattr(settings, "MMS_INTEGRATION_ENABLED", False)
    monkeypatch.setattr(mms_mod.urllib.request, "urlopen", lambda *a, **k: pytest.fail("must not call MMS"))
    assert RejectionDecisionService.send_pending(env.db) == 0


# --------------------------------------------------------------------------------------------- the API
from fastapi.testclient import TestClient  # noqa: E402
from app.api.deps import get_current_user  # noqa: E402
from app.core.database import get_db  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture()
def api(env):
    def override_db():
        yield env.db
    app.dependency_overrides[get_db] = override_db
    env.as_user = lambda u: app.dependency_overrides.__setitem__(get_current_user, lambda: u)
    env.as_user(env.planner)
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_only_planner_admin_ceo_can_decide_or_see_options(env, api):
    mrb, _, _ = env.lot("LD-API-1")
    env.as_user(env.planner)
    assert api.get(f"/api/v1/rejection-stock/{mrb}/options").status_code == 200
    for role in (UserRole.STORE, UserRole.QA, UserRole.SALES, UserRole.MACHINE_OPERATOR, UserRole.PRODUCTION_MANAGER, UserRole.SCM):
        user = env.db.query(User).filter(User.role == role).first()
        if user is None:
            continue
        env.as_user(user)
        assert api.get(f"/api/v1/rejection-stock/{mrb}/options").status_code == 403, role
        assert api.post(f"/api/v1/rejection-stock/{mrb}/decision", json={"decision": "MELTING"}).status_code == 403, role
        assert api.post("/api/v1/rejection-stock/resend").status_code == 403, role
    assert env.db.query(RejectionLotDecision).count() == 0


def test_decide_melting_through_the_api_and_the_list_shows_it(env, api):
    mrb, wo_no, _ = env.lot("LD-API-2", counted=18)
    r = api.post(f"/api/v1/rejection-stock/{mrb}/decision", json={"decision": "MELTING", "remarks": "Scrap grade"})
    assert r.status_code == 200, r.text
    assert r.json()["decision"] == "MELTING" and r.json()["pieces"] == 18 and r.json()["sent_to_mms"] is False
    listing = api.get("/api/v1/rejection-stock").json()
    row = next(x for x in listing["items"] if x["mrb_id"] == mrb)
    assert row["decision"] == "MELTING" and row["decision_by"] == env.planner.full_name and row["decided_by"] == "QA One" and row["decision_remarks"] == "Scrap grade"
    assert row["decision_sent_to_mms"] is False and listing["can_decide"] is True
    assert listing["summary"]["melting"] == 1 and listing["summary"]["to_decide"] == 0
    assert api.post(f"/api/v1/rejection-stock/{mrb}/decision", json={"decision": "MELTING"}).status_code == 409


def test_decide_conversion_through_the_api(env, api):
    mrb, _, _ = env.lot("LD-API-3", counted=18)
    env.lot("LD-API-3D", rejected=1)
    env.map("LD-API-3", "LD-API-3D")
    body = {"decision": "CONVERSION", "conversion_type": "CONVERT_PART", "conversion_wo_number": "C-9300",
            "destination_oar_number": env.dest_oar("LD-API-3D"), "entry_stage": "F2", "reason": "Customer order", "remarks": "ok"}
    r = api.post(f"/api/v1/rejection-stock/{mrb}/decision", json=body)
    assert r.status_code == 200, r.text
    assert r.json()["conversion_wo_number"] == "C-9300" and r.json()["destination_part_number"] == "LD-API-3D"
    row = next(x for x in api.get("/api/v1/rejection-stock").json()["items"] if x["mrb_id"] == mrb)
    assert row["decision"] == "CONVERSION" and row["conversion_wo_number"] == "C-9300" and row["destination_part_number"] == "LD-API-3D"


def test_bad_requests_are_refused_with_clear_errors(env, api):
    mrb, _, _ = env.lot("LD-API-4")
    assert api.post(f"/api/v1/rejection-stock/{mrb}/decision", json={"decision": "SCRAP"}).status_code == 422
    assert api.post(f"/api/v1/rejection-stock/{mrb}/decision", json={"decision": "CONVERSION", "conversion_type": "WHATEVER"}).status_code == 422
    assert api.post(f"/api/v1/rejection-stock/not-a-uuid/decision", json={"decision": "MELTING"}).status_code == 422
    assert api.get(f"/api/v1/rejection-stock/{uuid.uuid4()}/options").status_code == 404
    assert api.post(f"/api/v1/rejection-stock/{mrb}/decision", json={"decision": "CONVERSION"}).status_code == 400   # form incomplete
    assert env.db.query(RejectionLotDecision).count() == 0


def test_resend_endpoint_reports_what_was_sent(env, api, monkeypatch):
    mrb, _, _ = env.lot("LD-API-5")
    api.post(f"/api/v1/rejection-stock/{mrb}/decision", json={"decision": "MELTING"})

    class Resp:
        status = 201
        def __enter__(self): return self
        def __exit__(self, *a): return False
    monkeypatch.setattr(mms_mod.urllib.request, "urlopen", lambda req, timeout=0: Resp())
    assert api.post("/api/v1/rejection-stock/resend").json() == {"sent": 1, "enabled": True}
    assert api.post("/api/v1/rejection-stock/resend").json() == {"sent": 0, "enabled": True}
