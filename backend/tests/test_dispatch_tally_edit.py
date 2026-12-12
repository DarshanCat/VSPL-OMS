"""Editing the Tally number of an issued invoice (dispatch / accounts / admin), logged in the audit trail."""
import pytest
from fastapi import HTTPException

from app.models.audit import AuditLog
from app.models.dispatch import Dispatch
from app.services.dispatch_service import DispatchService
from test_setup_planning import env, mkwo  # noqa: F401


def _dispatch(env, wo, tally):
    d = Dispatch(work_order_id=wo.id, invoice_number="INV-T-1", dispatched_qty=5, unit_price=10.0, total_invoice_value=50.0, tally_number=tally)
    env.db.add(d)
    env.db.commit()
    return d


def test_tally_number_can_be_corrected_cleared_and_is_audited(env):
    wo = mkwo(env, "WO-TL")
    _dispatch(env, wo, "2227")
    item = DispatchService.update_tally_number(env.db, "INV-T-1", "  2228  ", env.admin)
    assert item.tally_number == "2228" and item.invoice_number == "INV-T-1" and item.total_invoice_value == 50.0
    log = env.db.query(AuditLog).filter(AuditLog.action == "UPDATE_TALLY_NUMBER").one()
    assert (log.old_value, log.new_value, log.entity_id) == ("Tally: 2227", "Tally: 2228", "INV-T-1")
    assert DispatchService.update_tally_number(env.db, "INV-T-1", "2228", env.admin).tally_number == "2228"      # same value: no second log
    assert env.db.query(AuditLog).filter(AuditLog.action == "UPDATE_TALLY_NUMBER").count() == 1
    assert DispatchService.update_tally_number(env.db, "INV-T-1", "", env.admin).tally_number is None           # cleared
    with pytest.raises(HTTPException) as e:
        DispatchService.update_tally_number(env.db, "INV-NOPE", "1", env.admin)
    assert e.value.status_code == 404
