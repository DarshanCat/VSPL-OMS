"""OAR list: dispatched / still to dispatch / open-partly-closed state."""
from datetime import date

from tests.test_setup_planning import env  # noqa: F401
from tests.test_sales_order_status import _order, _po
from app.models.order import OrderStatus
from app.services.work_order_service import WorkOrderService


def _summary(env, o):
    env.db.refresh(o)
    return WorkOrderService.build_oar_summary(env.db, o)


def test_oar_state_open_partial_closed_rejected(env):
    _po(env, "PO-A", 100, 10.0, date(2026, 12, 5))
    o = _order(env, "PO-A", 100, date(2026, 12, 10))
    s = _summary(env, o)
    assert (s.dispatch_state, s.dispatched_qty, s.to_dispatch_qty) == ("OPEN", 0, 100)

    o.fulfilled_from_stock_qty = 40                    # 40 given from stock count as delivered
    env.db.commit()
    s = _summary(env, o)
    assert (s.dispatch_state, s.dispatched_qty, s.to_dispatch_qty) == ("PARTIAL", 40, 60)

    o.fulfilled_from_stock_qty = 100
    env.db.commit()
    s = _summary(env, o)
    assert (s.dispatch_state, s.dispatched_qty, s.to_dispatch_qty) == ("CLOSED", 100, 0)

    o.status = OrderStatus.REJECT
    env.db.commit()
    assert _summary(env, o).dispatch_state == "REJECTED"
