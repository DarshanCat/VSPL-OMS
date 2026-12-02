"""Final QA posting: classification of reject reasons, plan, apply, and a second run adds nothing."""
import datetime as dt
import importlib.util
import os
import sys

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.models  # noqa: F401
import app.models.vendor  # noqa: F401  (table used by production entry)
from app.core.database import Base
from app.core.security import get_password_hash
from app.models.order import Customer, Order, OrderStatus, Part
from app.models.packing import PackingRecord
from app.models.production_movement import StageWIP
from app.models.user import User, UserRole
from app.models.work_order import WORoute, WOStatus, WorkOrder
from app.services.seed_service import _seed_default_rejection_types

SCRIPTS = os.environ.get("FQA_SCRIPTS", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
sys.path.insert(0, SCRIPTS)
import final_qa_check as fq  # noqa: E402
import final_qa_post as fp  # noqa: E402


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    s = sessionmaker(autocommit=False, autoflush=False, bind=engine)()
    _seed_default_rejection_types(s)
    s.add_all([Customer(customer_code="C1", name="Cust"), Part(part_number="P1", description="part"),
               User(full_name="Admin", email="a@x.com", hashed_password=get_password_hash("Pw-123456-x"), role=UserRole.ADMIN,
                    is_active=True, must_change_password=False)])
    s.commit()
    yield s
    s.close()


def _wo(db, no, stage, qty, route=("F1", "F2", "FI", "PACKING", "DISPATCH"), fi_entered=0):
    c, p = db.query(Customer).first(), db.query(Part).first()
    o = Order(oar_number="OAR-" + no, customer_id=c.id, part_id=p.id, customer_po="PO", po_qty=qty, status=OrderStatus.ACCEPT)
    db.add(o)
    db.flush()
    w = WorkOrder(wo_number="WO-" + no, order_id=o.id, physical_wo_qty=qty, current_stage=stage, status=WOStatus.RELEASED,
                  release_date=dt.datetime.now())
    db.add(w)
    db.flush()
    for i, s in enumerate(route, 1):
        db.add(WORoute(work_order_id=w.id, stage=s, sequence=i, stage_target_qty=qty))
        ent = qty if (s == "F1" and not fi_entered) else (fi_entered if s == "FI" else 0)
        db.add(StageWIP(work_order_id=w.id, stage=s, ent_qty=ent, ok_qty=0, inproc_qty=ent, onhand_qty=0, rejected_qty=0, available_wip=ent))
    db.commit()


def _qa(no, received, fg, rej, reasons=(), defects=()):
    return {"wo": "WO-" + no, "oar": "x", "customer": "C", "rows": 1, "received": received, "fg": fg, "rejected": rej,
            "reasons": list(reasons), "defects": set(defects), "sheet_status": {"CLOSED"}, "last": dt.datetime(2026, 11, 20)}


def test_reject_reason_classification():
    c = fp.classify_rejection
    assert c("FD", "") == ("DEF-OTHERS", "FD")
    assert c("UT", "") == ("DEF-INTERNAL-UT", "FD")
    assert c("ut", "") == ("DEF-INTERNAL-UT", "FD")
    assert c("High Hardness", "Hardness Variation") == ("DEF-TEST-HARDNESS", "FD")
    assert c("", "Slag Inclusions") == ("DEF-SLAG-INC", "FD")
    assert c("MR", "") == ("DEF-OTHERS", "MR")
    assert c("COATING ISSUE", "") == ("DEF-OTHERS", "MR")
    assert c("2-MR&5-FD", "") == ("DEF-OTHERS", "FD+MR")
    assert c("6-FD&1-UT", "") == ("DEF-OTHERS", "FD")
    assert c("", "") == ("DEF-OTHERS", "FD")


def test_wo_behind_fi_goes_through_every_gate_to_packing(db):
    _wo(db, "9001", "F1", 20)
    qa = _qa("9001", 20, 18, 2, reasons=["UT"])
    appr = db.query(User).first()
    c = fq.classify(db, qa)
    assert c["group"] == "BEHIND FI"
    steps = fp.plan_wo(db, qa, c)
    assert [s["action"] for s in steps][:3] == ["PRODUCE", "APPROVE MRB", "MOVE"]
    res = fp.apply_wo(db, qa, steps, appr)
    assert all(r == "DONE" for r in res), res
    pr = db.query(PackingRecord).one()
    assert (pr.fi_approved_qty, pr.available_for_packing, pr.dispatched_qty) == (18, 18, 0)
    fi = db.query(StageWIP).filter(StageWIP.stage == "FI").one()
    assert (fi.ok_qty, fi.rejected_qty) == (18, 2)
    # second run: now PACKING DONE or nothing left to plan; no second packing entry
    c2 = fq.classify(db, qa)
    steps2 = fp.plan_wo(db, qa, c2) if c2["group"] in ("AT FI", "BEHIND FI") else []
    assert [s for s in steps2 if s["action"] in ("PRODUCE", "MOVE")] == []
    assert db.query(PackingRecord).one().fi_approved_qty == 18


def test_wo_already_at_fi_only_needs_fi_and_packing(db):
    _wo(db, "9002", "FI", 10, fi_entered=10)
    qa = _qa("9002", 10, 10, 0)
    c = fq.classify(db, qa)
    assert c["group"] == "AT FI"
    steps = fp.plan_wo(db, qa, c)
    assert [(s["action"], s["stage"]) for s in steps] == [("PRODUCE", "FI"), ("APPROVE MRB", "FI"), ("MOVE", "FI")]
    res = fp.apply_wo(db, qa, steps, db.query(User).first())
    assert all(r == "DONE" for r in res), res
    assert db.query(PackingRecord).one().available_for_packing == 10


def test_work_order_that_cannot_be_completed_is_skipped_whole(db):
    _wo(db, "9003", "F1", 5)
    qa = _qa("9003", 20, 18, 2)  # Final QA received 20 but OMS only has 5 at F1
    steps = fp.plan_wo(db, qa, fq.classify(db, qa))
    assert steps[-1]["action"] == "SHORT"
    res = fp.apply_wo(db, qa, steps, db.query(User).first())
    assert res[0].startswith("SKIPPED")
    assert db.query(PackingRecord).count() == 0
    assert db.query(StageWIP).filter(StageWIP.stage == "F1").one().ok_qty == 0  # nothing was posted
