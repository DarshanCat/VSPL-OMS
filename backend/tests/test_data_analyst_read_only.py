"""A Data Analyst account can read every endpoint but cannot write to any (global guard in get_current_user)."""
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.api.deps import is_read_only_account
from app.core.database import Base, get_db
from app.core.security import create_access_token
from app.main import app
from app.models.user import User, UserRole


@pytest.fixture()
def client():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine, autoflush=False)
    db = Session()
    for name, role in (("analyst", UserRole.DATA_ANALYST), ("admin", UserRole.ADMIN)):
        db.add(User(id=uuid.uuid4(), full_name=name, email=f"{name}@vspl.test", hashed_password="x", role=role, is_active=True))
    db.commit()

    def _db():
        s = Session()
        try:
            yield s
        finally:
            s.close()
    app.dependency_overrides[get_db] = _db
    yield TestClient(app)
    app.dependency_overrides.pop(get_db, None)
    db.close()


def _h(email):
    return {"Authorization": f"Bearer {create_access_token({'sub': email})}"}


def test_analyst_can_read_but_every_write_is_refused(client):
    assert client.get("/api/v1/dispatch/history", headers=_h("analyst@vspl.test")).status_code == 200
    for method, url in (("post", "/api/v1/dispatch/ship"), ("patch", "/api/v1/dispatch/x/payment"), ("patch", "/api/v1/dispatch/x/tally"),
                        ("post", "/api/v1/production/move"), ("delete", "/api/v1/work-orders/WO-1")):
        r = client.request(method.upper(), url, json={}, headers=_h("analyst@vspl.test"))
        assert r.status_code == 403 and "view-only" in r.json()["detail"], (method, url, r.status_code, r.text[:120])
    # the same calls are not blocked by this guard for other roles (they fail later, on their own rules)
    r = client.patch("/api/v1/dispatch/x/tally", json={"tally_number": "1"}, headers=_h("admin@vspl.test"))
    assert r.status_code != 403 or "view-only" not in r.text


def test_read_only_account_detection():
    assert is_read_only_account(User(role=UserRole.DATA_ANALYST))
    assert not is_read_only_account(User(role=UserRole.ADMIN))
    assert not is_read_only_account(User(role=UserRole.DATA_ANALYST, secondary_role=UserRole.PLANNER))


def test_analyst_can_read_role_restricted_endpoints_but_not_user_management(client):
    h = _h("analyst@vspl.test")
    # an endpoint limited to other roles (accounts/admin/...): the analyst may look, not touch
    assert client.get("/api/v1/invoices", headers=h).status_code == 200
    assert client.post("/api/v1/invoices/drafts", json={}, headers=h).status_code == 403
    assert client.get("/api/v1/users", headers=h).status_code == 403          # user management stays closed
    assert client.get("/api/v1/superadmin-wo/WO-1", headers=h).status_code in (403, 404)
