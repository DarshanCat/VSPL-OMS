"""MMS -> OMS: the rejection GRN comes back, and OMS shows it in Rejection Stock (docs/oms-mms-contract.md, step 2).
MMS signs in with its Google service account; OMS never edits a GRN and never touches MRB, production or stock."""
import json
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_current_user
from app.core import mms_service_auth
from app.core.config import settings
from app.core.database import Base, get_db
from app.services import mms_link_service
from app.main import app
from app.models.mms_notice import MmsRejectionGrn, MmsRejectionNotice
from app.models.mrb import MRBReview
from app.models.order import Customer, Order, OrderStatus, Part
from app.models.user import User, UserRole
from app.models.work_order import WorkOrder

MMS_SA = "mms-runner@vspl-mms-prod.iam.gserviceaccount.com"
AUD = "https://oms.example.test"
INBOUND = "/api/v1/integrations/mms/rejection-grn"
H = {"Authorization": "Bearer good"}


def _verifier(token, audience):
    assert audience == AUD
    claims = {"iss": "https://accounts.google.com", "email": MMS_SA, "email_verified": True}
    if token == "good":
        return claims
    if token == "other":
        return {**claims, "email": "someone@else.com"}
    if token == "unverified":
        return {**claims, "email_verified": False}
    if token == "bad-issuer":
        return {**claims, "iss": "https://evil.example"}
    raise ValueError("bad signature")


class Env:
    pass


@pytest.fixture()
def env(monkeypatch):
    monkeypatch.setattr(settings, "MMS_INTEGRATION_ENABLED", True)
    monkeypatch.setattr(settings, "MMS_API_URL", "https://mms.example.test")
    monkeypatch.setattr(settings, "MMS_CALLER_EMAIL", MMS_SA)
    monkeypatch.setattr(settings, "MMS_INBOUND_AUDIENCE", AUD)
    mms_service_auth.set_verifier(_verifier)
    # The MRB listener's background send is not under test here, and its thread would share this test's single in-memory connection.
    mms_link_service.set_spawner(lambda fn: None)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine, autoflush=False)()
    e = Env()
    e.db = db
    cust = Customer(name="C", customer_code="C1")
    part = Part(part_number="P-9", description="Bracket")
    db.add_all([cust, part]); db.flush()
    order = Order(customer_id=cust.id, part_id=part.id, customer_po="PO-1", po_qty=50, status=OrderStatus.ACCEPT)
    db.add(order); db.flush()
    wo = WorkOrder(wo_number="WO-9", order_id=order.id, physical_wo_qty=50, current_stage="F1", heat_number="H-1")
    db.add(wo); db.flush()

    def lot(number, pieces=10, sent=True):
        m = MRBReview(mrb_number=number, work_order_id=wo.id, stage="F1", heat_number="H-1", reported_ok_qty=20, reported_reject_qty=pieces,
                      status="ADJUSTED", disposition="SCRAP", verified_ok_qty=20, verified_reject_qty=pieces, reviewed_by_name="QA One")
        db.add(m); db.flush()
        body = {"mrb_id": str(m.id), "mrb_number": number, "work_order_number": "WO-9", "part_number": "P-9", "part_name": "Bracket",
                "heat_number": "H-1", "pieces": pieces, "reason": "Porosity", "defect_code": "SH01", "reviewed_by": "QA One"}
        db.add(MmsRejectionNotice(mrb_id=m.id, mrb_number=number, pieces=pieces, payload=json.dumps(body), status="SENT" if sent else "PENDING",
                                  last_error=None if sent else "Could not reach MMS"))
        db.commit()
        return m
    e.lot = lot
    e.users = {}
    for role in (UserRole.ADMIN, UserRole.PLANNER, UserRole.STORE, UserRole.QA, UserRole.CEO, UserRole.MACHINE_OPERATOR, UserRole.SALES, UserRole.ACCOUNTS):
        u = User(full_name=role.value, email=f"{role.value}@vspl.test", hashed_password="x", role=role)
        db.add(u); e.users[role] = u
    db.commit()
    e.current = e.users[UserRole.ADMIN]

    def override_db():
        yield db
    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = lambda: e.current
    e.client = TestClient(app)
    yield e
    app.dependency_overrides.clear()
    mms_service_auth.set_verifier(None)
    mms_link_service.set_spawner(None)
    db.close()


def _grn(m, number="RGRN-20261202-0001", received=10, weight="125.5", **kw):
    body = {"mrb_id": str(m.id), "mrb_number": m.mrb_number, "grn_number": number, "pieces_notified": 10, "pieces_received": received,
            "weight_kg": weight, "remarks": None, "created_by": "usr_stores_01", "created_at": "2026-12-02T10:00:00Z"}
    body.update(kw)
    return body


# --------------------------------------------------------------------------------- MMS sign-in
def test_not_configured_answers_503(env, monkeypatch):
    m = env.lot("MRB-00001")
    monkeypatch.setattr(settings, "MMS_INTEGRATION_ENABLED", False)
    assert env.client.post(INBOUND, json=_grn(m), headers=H).status_code == 503
    monkeypatch.setattr(settings, "MMS_INTEGRATION_ENABLED", True)
    monkeypatch.setattr(settings, "MMS_CALLER_EMAIL", "")
    assert env.client.post(INBOUND, json=_grn(m), headers=H).status_code == 503


@pytest.mark.parametrize("token", [None, "garbage", "other", "unverified", "bad-issuer"])
def test_bad_or_foreign_token_is_401_and_nothing_is_stored(env, token):
    m = env.lot("MRB-00001")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    assert env.client.post(INBOUND, json=_grn(m), headers=headers).status_code == 401
    assert env.db.query(MmsRejectionGrn).count() == 0


def test_a_logged_in_user_token_cannot_post_a_grn(env):
    m = env.lot("MRB-00001")
    assert env.client.post(INBOUND, json=_grn(m), headers={"Authorization": "Bearer some-user-jwt"}).status_code == 401


# --------------------------------------------------------------------------------- storing the GRN
def test_grn_is_stored_once_and_safe_to_resend(env):
    m = env.lot("MRB-00001")
    r = env.client.post(INBOUND, json=_grn(m), headers=H)
    assert r.status_code == 201 and r.json() == {"mrb_id": str(m.id), "grn_number": "RGRN-20261202-0001", "stored": True}
    again = env.client.post(INBOUND, json=_grn(m), headers=H)
    assert again.status_code == 200 and again.json()["stored"] is False
    row = env.db.query(MmsRejectionGrn).one()
    assert row.pieces_notified == 10 and row.pieces_received == 10 and float(row.weight_kg) == 125.5 and row.created_by == "usr_stores_01"


def test_other_grn_number_for_the_same_lot_is_refused(env):
    m = env.lot("MRB-00001")
    assert env.client.post(INBOUND, json=_grn(m), headers=H).status_code == 201
    r = env.client.post(INBOUND, json=_grn(m, number="RGRN-20261202-0002"), headers=H)
    assert r.status_code == 409 and "already has GRN RGRN-20261202-0001" in r.json()["detail"]
    assert env.db.query(MmsRejectionGrn).one().grn_number == "RGRN-20261202-0001"


def test_grn_number_cannot_belong_to_two_lots(env):
    a, b = env.lot("MRB-00001"), env.lot("MRB-00002")
    assert env.client.post(INBOUND, json=_grn(a), headers=H).status_code == 201
    assert env.client.post(INBOUND, json=_grn(b), headers=H).status_code == 409
    assert env.db.query(MmsRejectionGrn).count() == 1


def test_unknown_lot_is_404(env):
    ghost = type("G", (), {"id": uuid.uuid4(), "mrb_number": "MRB-99999"})()
    assert env.client.post(INBOUND, json=_grn(ghost), headers=H).status_code == 404


def test_cannot_count_more_than_oms_reported(env):
    m = env.lot("MRB-00001", pieces=10)
    r = env.client.post(INBOUND, json=_grn(m, received=11), headers=H)
    assert r.status_code == 422 and env.db.query(MmsRejectionGrn).count() == 0


def test_fewer_pieces_than_reported_is_stored_with_the_difference(env):
    m = env.lot("MRB-00001", pieces=10)
    assert env.client.post(INBOUND, json=_grn(m, received=8, remarks="2 broken in transit"), headers=H).status_code == 201
    row = env.client.get("/api/v1/rejection-stock").json()["items"][0]
    assert row["pieces_notified"] == 10 and row["pieces_received"] == 8 and row["difference"] == 2 and row["remarks"] == "2 broken in transit"


@pytest.mark.parametrize("bad", [{"weight_kg": "0"}, {"weight_kg": "-1"}, {"weight_kg": "x"}, {"pieces_received": 0}, {"grn_number": ""}, {"mrb_id": "not-a-uuid"}])
def test_invalid_body_is_422(env, bad):
    m = env.lot("MRB-00001")
    assert env.client.post(INBOUND, json=_grn(m, **bad), headers=H).status_code == 422
    assert env.db.query(MmsRejectionGrn).count() == 0


def test_receiving_a_grn_never_touches_the_mrb_ticket(env):
    m = env.lot("MRB-00001")
    before = (m.status, m.disposition, m.verified_ok_qty, m.verified_reject_qty)
    assert env.client.post(INBOUND, json=_grn(m), headers=H).status_code == 201
    env.db.refresh(m)
    assert (m.status, m.disposition, m.verified_ok_qty, m.verified_reject_qty) == before


# --------------------------------------------------------------------------------- Rejection Stock screen API
def test_rejection_stock_shows_done_and_awaiting_with_counts(env):
    a, b, c = env.lot("MRB-00001"), env.lot("MRB-00002", pieces=4), env.lot("MRB-00003", pieces=2, sent=False)
    assert env.client.post(INBOUND, json=_grn(a), headers=H).status_code == 201
    data = env.client.get("/api/v1/rejection-stock").json()
    assert data["enabled"] is True
    assert {k: data["summary"][k] for k in ("total", "awaiting_grn", "grn_done", "not_sent_to_mms")} == {"total": 3, "awaiting_grn": 2, "grn_done": 1, "not_sent_to_mms": 1}
    assert data["summary"]["to_decide"] == 1 and data["summary"]["conversion"] == 0 and data["summary"]["melting"] == 0
    assert data["can_decide"] is True                                        # the test user is an Admin
    by = {r["mrb_number"]: r for r in data["items"]}
    assert by["MRB-00001"]["grn_status"] == "GRN_DONE" and by["MRB-00001"]["grn_number"] == "RGRN-20261202-0001" and by["MRB-00001"]["weight_kg"] == "125.5000"
    assert by["MRB-00002"]["grn_status"] == "AWAITING_GRN" and by["MRB-00002"]["grn_number"] is None
    assert by["MRB-00002"]["work_order_number"] == "WO-9" and by["MRB-00002"]["part_number"] == "P-9" and by["MRB-00002"]["heat_number"] == "H-1"
    assert by["MRB-00003"]["sent_to_mms"] is False and by["MRB-00003"]["send_error"] == "Could not reach MMS"


def test_rejection_stock_status_filter(env):
    a, b = env.lot("MRB-00001"), env.lot("MRB-00002")
    env.client.post(INBOUND, json=_grn(a), headers=H)
    done = env.client.get("/api/v1/rejection-stock?status=GRN_DONE").json()
    waiting = env.client.get("/api/v1/rejection-stock?status=AWAITING_GRN").json()
    assert [r["mrb_number"] for r in done["items"]] == ["MRB-00001"] and [r["mrb_number"] for r in waiting["items"]] == ["MRB-00002"]
    assert done["summary"]["total"] == 2                           # counts always cover everything
    assert env.client.get("/api/v1/rejection-stock?status=BOGUS").status_code == 422


@pytest.mark.parametrize("role,allowed", [(UserRole.ADMIN, True), (UserRole.PLANNER, True), (UserRole.CEO, True),
                                          (UserRole.STORE, False), (UserRole.QA, False), (UserRole.MACHINE_OPERATOR, False), (UserRole.SALES, False), (UserRole.ACCOUNTS, False)])
def test_who_can_open_rejection_stock(env, role, allowed):
    env.current = env.users[role]
    assert env.client.get("/api/v1/rejection-stock").status_code == (200 if allowed else 403)


def test_rejection_stock_is_read_only_here(env):
    for method in ("post", "put", "patch", "delete"):
        assert getattr(env.client, method)("/api/v1/rejection-stock").status_code in (404, 405)
