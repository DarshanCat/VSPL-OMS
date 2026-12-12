"""Setup F1 outcome per heat, PPC remarks, and the bell notices to PPC + Sales."""
from datetime import date, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
import app.models  # noqa: F401
from app.models import bsr_stock, continuous_casting, conversion, customer_return, dc_intent, mms_conversion  # noqa: F401
from app.models.notification import Notification
from app.models.order import Customer, Order, OrderStatus, Part
from app.models.production import ProductionStatus, ProductionUpdate
from app.models.setup_planning import PlanningSetup, WOHeat
from app.models.user import User, UserRole
from app.models.work_order import WORoute, WorkOrder, WOStatus
from app.services import f1_outcome_service as svc
from app.services import inbox_service


def _user(db, name, role, secondary=None):
    u = User(full_name=name, email=f"{name.lower().replace(' ', '.')}@x.in", hashed_password="x", role=role,
             secondary_role=secondary, is_active=True)
    db.add(u)
    db.flush()
    return u


@pytest.fixture()
def env():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine, autoflush=False)()
    ppc1, ppc2 = _user(db, "Ppc One", UserRole.PLANNER), _user(db, "Ppc Two", UserRole.PLANNER)
    sales = _user(db, "Sales One", UserRole.SALES)
    _user(db, "Floor Op", UserRole.OPERATOR)
    cust = Customer(name="Acme", customer_code="AC")
    part = Part(part_number="P-1", description="Bracket")
    db.add_all([cust, part]); db.flush()
    order = Order(customer_id=cust.id, part_id=part.id, customer_po="PO-1", po_qty=20, status=OrderStatus.ACCEPT, oar_number="OAR-1")
    db.add(order); db.flush()
    setup = PlanningSetup(setup_number="S-1", setup_date=date.today() - timedelta(days=1), status="OPEN")
    db.add(setup); db.flush()
    wo = WorkOrder(wo_number="WO-1", order_id=order.id, physical_wo_qty=20, current_stage="F1", status=WOStatus.RELEASED, setup_id=setup.id)
    db.add(wo); db.flush()
    db.add(WORoute(work_order_id=wo.id, stage="F1", sequence=1, stage_target_qty=20))
    db.add_all([WOHeat(work_order_id=wo.id, setup_id=setup.id, heat_number="H100"),
                WOHeat(work_order_id=wo.id, setup_id=setup.id, heat_number="H200")])
    db.commit()

    class E: pass
    e = E()
    e.db, e.setup, e.wo, e.ppc1, e.ppc2, e.sales = db, setup, wo, ppc1, ppc2, sales
    yield e
    db.close()


def _f1_entry(e, heat, good=5):
    e.db.add(ProductionUpdate(work_order_id=e.wo.id, stage="F1", status=ProductionStatus.COMPLETED, good_qty=good, heat_number=heat))
    e.db.commit()


def _by_heat(board):
    return {h["heat_number"]: h for w in board["work_orders"] for h in w["heats"]}


def test_heat_with_f1_entries_is_done_and_the_other_is_not_done_after_the_day(env):
    _f1_entry(env, "H100")
    b = svc.board(env.db, "S-1")
    h = _by_heat(b)
    assert h["H100"]["status"] == "DONE" and h["H100"]["f1_qty"] == 5
    assert h["H200"]["status"] == "NOT_DONE"
    assert b["counts"] == {"done": 1, "not_done": 1, "pending": 0, "remark_missing": 1}


def test_before_the_day_ends_a_heat_without_entries_is_only_pending(env):
    env.setup.setup_date = date.today() + timedelta(days=1)
    env.db.commit()
    assert _by_heat(svc.board(env.db, "S-1"))["H100"]["status"] == "PENDING"
    assert env.db.query(Notification).count() == 0


def test_not_done_without_a_remark_reminds_ppc_only_and_once(env):
    svc.board(env.db, "S-1")
    svc.board(env.db, "S-1")                         # a second look does not repeat the reminder
    rows = env.db.query(Notification).all()
    assert len(rows) == 2 and all(n.kind == "REMARK_MISSING" for n in rows)          # one per not-done heat
    assert inbox_service.unread_count(env.db, env.ppc1) == 2 and inbox_service.unread_count(env.db, env.ppc2) == 2
    assert inbox_service.unread_count(env.db, env.sales) == 0


def test_saving_a_remark_notifies_other_ppc_and_sales_but_not_the_writer(env):
    svc.board(env.db, "S-1")
    r = svc.save_remark(env.db, "S-1", "WO-1", "H200", "Pouring not done: furnace breakdown", env.ppc1)
    assert r["notified"] is True
    n = env.db.query(Notification).filter(Notification.kind == "F1_NOT_DONE").one()
    assert "furnace breakdown" in n.body and "Acme" in n.body and n.wo_number == "WO-1" and n.heat_number == "H200"
    assert inbox_service.unread_count(env.db, env.sales) == 1
    assert inbox_service.unread_count(env.db, env.ppc2) == 3          # 2 reminders + this
    mine = inbox_service.list_for_user(env.db, env.ppc1)
    assert all(i["kind"] != "F1_NOT_DONE" for i in mine["items"])
    assert mine["items"][0]["link"] == "/planning/setups/S-1"
    assert inbox_service.list_for_user(env.db, env.sales)["items"][0]["link"] is None      # sales do not open the planning screen


def test_same_remark_again_does_not_notify_twice(env):
    svc.board(env.db, "S-1")
    svc.save_remark(env.db, "S-1", "WO-1", "H200", "Pouring not done", env.ppc1)
    r = svc.save_remark(env.db, "S-1", "WO-1", "H200", "Pouring not done", env.ppc1)
    assert r["notified"] is False
    assert env.db.query(Notification).filter(Notification.kind == "F1_NOT_DONE").count() == 1


def test_remark_for_a_done_heat_or_a_blank_remark_is_refused(env):
    _f1_entry(env, "H100")
    svc.board(env.db, "S-1")
    with pytest.raises(HTTPException) as e:
        svc.save_remark(env.db, "S-1", "WO-1", "H100", "anything at all", env.ppc1)
    assert "done at F1" in e.value.detail
    with pytest.raises(HTTPException):
        svc.save_remark(env.db, "S-1", "WO-1", "H200", "  ", env.ppc1)


def test_remark_written_early_is_sent_when_the_day_ends(env):
    env.setup.setup_date = date.today() + timedelta(days=1)
    env.db.commit()
    svc.board(env.db, "S-1")
    assert svc.save_remark(env.db, "S-1", "WO-1", "H200", "Mould not ready", env.ppc1)["notified"] is False
    env.setup.setup_date = date.today() - timedelta(days=1)          # the day is now over
    env.db.commit()
    svc.board(env.db, "S-1")
    n = env.db.query(Notification).filter(Notification.heat_number == "H200").one()
    assert n.kind == "F1_NOT_DONE" and "Mould not ready" in n.body
    assert inbox_service.unread_count(env.db, env.sales) == 1


def test_late_pouring_turns_not_done_into_done_and_keeps_the_remark(env):
    svc.board(env.db, "S-1")
    svc.save_remark(env.db, "S-1", "WO-1", "H200", "Pouring not done", env.ppc1)
    _f1_entry(env, "H200")
    h = _by_heat(svc.board(env.db, "S-1"))["H200"]
    assert h["status"] == "DONE" and h["remarks"] == "Pouring not done"


def test_bell_read_and_read_all(env):
    svc.board(env.db, "S-1")
    items = inbox_service.list_for_user(env.db, env.ppc1)["items"]
    assert len(items) == 2
    assert inbox_service.mark_read(env.db, env.ppc1, __import__("uuid").UUID(items[0]["id"])) == 1
    assert inbox_service.mark_all_read(env.db, env.ppc1) == 0
    assert inbox_service.unread_count(env.db, env.ppc2) == 2          # someone else's bell is untouched


def test_user_holding_the_role_as_secondary_role_also_receives(env):
    extra = _user(env.db, "Dual Role", UserRole.SUPERVISOR, secondary=UserRole.SALES)
    env.db.commit()
    svc.board(env.db, "S-1")
    svc.save_remark(env.db, "S-1", "WO-1", "H200", "Pouring not done", env.ppc1)
    assert inbox_service.unread_count(env.db, extra) == 1
