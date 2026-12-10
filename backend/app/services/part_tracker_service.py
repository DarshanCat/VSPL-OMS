"""Part Tracker: where is every open order of a part, right now? (read-only)

One call returns a row per open, generated work order for the searched internal part number. It adds NO new quantity semantics -- it reads the
existing, authoritative sources:

  * StageWIP              pieces at the in-house gates F1..FI   (inproc_qty + onhand_qty)
  * VendorDispatch        pieces out at a vendor (AT_VENDOR / PARTIALLY_RECEIVED); taken out of the gate
                          they left from, exactly as WO Tracking does (effective_onhand = onhand - at_vendor)
  * VendorDispatchIntent  planned / DC-created trips that have not gone out yet (informational only)
  * PackingRecord         awaiting packing (pending_qty) and packed / ready to dispatch (BSR)
  * Dispatch              shipped pieces

The reserved / issued / consumed / free stock of the China (continuous casting) model is a
raw-material concept and is deliberately not touched here.
"""
from collections import defaultdict
from datetime import date
from typing import Any, Dict, List, Optional

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.models.dc_intent import VendorDispatchIntent
from app.models.dispatch import Dispatch
from app.models.order import Customer, Order, OrderStatus, Part
from app.models.packing import PackingRecord
from app.models.production_movement import StageWIP
from app.models.vendor import VendorDispatch
from app.models.work_order import WORoute, WorkOrder, WorkOrderOARAllocation

STANDARD_ROUTE = ["F1", "F2", "F3", "SP", "FI", "PACKING", "BSR", "DISPATCH"]
FLOOR_STAGES = ("F1", "F2", "F3", "SP", "FI")
OPEN_INTENT = ("PLANNED", "DC_CREATED")
ACTIVE_TRIP = ("AT_VENDOR", "PARTIALLY_RECEIVED")
DUE_SOON_DAYS = 7
MAX_PARTS = 1000   # a short name such as "wdb" must find every part that contains it; this only guards against an empty-ish search


def _norm(stage: Optional[str]) -> str:
    v = (stage or "").strip().upper()
    return "PACKING" if v in ("PACKING / BSR", "PACKING/BSR") else v


def _iso(d) -> Optional[str]:
    return d.isoformat() if d else None


def resolve_parts(db: Session, q: str) -> List[Part]:
    """Parts matching an INTERNAL part number: exact match wins, else "contains"."""
    term = (q or "").strip()
    if not term:
        return []
    exact = db.query(Part).filter(func.lower(Part.part_number) == term.lower()).all()
    if exact:
        return exact
    return (db.query(Part).filter(Part.part_number.ilike(f"%{term}%"))
            .order_by(Part.part_number).limit(MAX_PARTS).all())


def _effective_date(order: Order):
    if order.revised_commitment_date:
        return order.revised_commitment_date, "revised_commitment"
    if order.commitment_date:
        return order.commitment_date, "commitment"
    if order.delivery_date:
        return order.delivery_date, "delivery"
    return None, None


def _health(effective: Optional[date], remaining: int, today: date):
    """(code, days_left): DONE / OVERDUE / DUE_SOON / ON_TRACK / NO_DATE."""
    if remaining <= 0:
        return "DONE", None
    if effective is None:
        return "NO_DATE", None
    days = (effective - today).days
    if days < 0:
        return "OVERDUE", days
    if days <= DUE_SOON_DAYS:
        return "DUE_SOON", days
    return "ON_TRACK", days


def _dates(order: Order, remaining: int, today: date) -> Dict[str, Any]:
    eff, src = _effective_date(order)
    health, days = _health(eff, remaining, today)
    return {
        "delivery_date": _iso(order.delivery_date), "commitment_date": _iso(order.commitment_date),
        "revised_commitment_date": _iso(order.revised_commitment_date),
        "effective_date": _iso(eff), "effective_date_source": src, "days_left": days, "health": health,
    }


def search_part(db: Session, q: str, include_closed: bool = False, today: Optional[date] = None) -> Dict[str, Any]:
    today = today or date.today()
    parts = resolve_parts(db, q)
    out: Dict[str, Any] = {
        "query": q, "rows": [], "summary": _summary([]),
        "parts": [{"id": str(p.id), "part_number": p.part_number, "description": p.description, "grade": p.grade}
                  for p in parts],
    }
    if not parts:
        return out
    part_by_id = {p.id: p for p in parts}

    orders = db.query(Order).filter(Order.part_id.in_(list(part_by_id)), Order.status != OrderStatus.REJECT).all()
    if not orders:
        return out
    order_by_id = {o.id: o for o in orders}

    # Work orders: primary link OR a clubbed-WO allocation to one of these OARs.
    clubbed_wo_ids = {a.work_order_id for a in db.query(WorkOrderOARAllocation)
                      .filter(WorkOrderOARAllocation.order_id.in_(list(order_by_id))).all()}
    cond = WorkOrder.order_id.in_(list(order_by_id))
    if clubbed_wo_ids:
        cond = or_(cond, WorkOrder.id.in_(clubbed_wo_ids))
    wos = db.query(WorkOrder).filter(cond).all()
    wo_ids = [w.id for w in wos]

    allocs = (db.query(WorkOrderOARAllocation).filter(WorkOrderOARAllocation.work_order_id.in_(wo_ids)).all()
              if wo_ids else [])
    allocs_by_wo = defaultdict(list)
    covered_orders = {w.order_id for w in wos}
    for a in allocs:
        allocs_by_wo[a.work_order_id].append(a)
        covered_orders.add(a.order_id)
    need = ({w.order_id for w in wos} | {a.order_id for a in allocs}) - set(order_by_id)
    if need:
        for o in db.query(Order).filter(Order.id.in_(need)).all():
            order_by_id[o.id] = o
    cust_ids = {o.customer_id for o in order_by_id.values()}
    customers = {c.id: c for c in db.query(Customer).filter(Customer.id.in_(cust_ids)).all()}

    routes, wips, trips, intents = defaultdict(list), defaultdict(dict), defaultdict(list), defaultdict(list)
    packing = defaultdict(lambda: {"pending": 0, "ready": 0, "packed": 0})
    shipped: Dict[Any, int] = defaultdict(int)
    if wo_ids:
        for r in db.query(WORoute).filter(WORoute.work_order_id.in_(wo_ids)).order_by(WORoute.sequence).all():
            routes[r.work_order_id].append(r)
        for s in db.query(StageWIP).filter(StageWIP.work_order_id.in_(wo_ids)).all():
            wips[s.work_order_id][_norm(s.stage)] = s
        for t in db.query(VendorDispatch).filter(VendorDispatch.work_order_id.in_(wo_ids),
                                                 VendorDispatch.status.in_(ACTIVE_TRIP),
                                                 VendorDispatch.cancelled_at.is_(None)).all():
            trips[t.work_order_id].append(t)
        for i in db.query(VendorDispatchIntent).filter(VendorDispatchIntent.work_order_id.in_(wo_ids),
                                                       VendorDispatchIntent.status.in_(OPEN_INTENT)).all():
            intents[i.work_order_id].append(i)
        for p in db.query(PackingRecord).filter(PackingRecord.work_order_id.in_(wo_ids)).all():
            b = packing[p.work_order_id]
            b["pending"] += p.pending_qty or 0
            b["ready"] += p.ready_for_dispatch_qty or 0
            b["packed"] += p.packed_qty or 0
        for wid, qty in (db.query(Dispatch.work_order_id, func.coalesce(func.sum(Dispatch.dispatched_qty), 0))
                         .filter(Dispatch.work_order_id.in_(wo_ids)).group_by(Dispatch.work_order_id).all()):
            shipped[wid] = int(qty or 0)

    rows: List[Dict[str, Any]] = []
    for wo in wos:
        order = order_by_id.get(wo.order_id)
        if order is None:
            continue
        part = part_by_id.get(order.part_id)
        if part is None:  # primary OAR of a clubbed WO belongs to another part variant; skip the dupe
            continue
        status = wo.status.value if hasattr(wo.status, "value") else str(wo.status)
        wo_qty = wo.physical_wo_qty or 0
        sent = shipped[wo.id]
        finished = (status in ("dispatched", "closed") or str(wo.current_stage or "").lower() == "completed"
                    or (wo_qty > 0 and sent >= wo_qty))
        if finished and not include_closed:
            continue
        route = [_norm(r.stage) for r in routes[wo.id]] or STANDARD_ROUTE

        vendor_out = defaultdict(int)
        trip_rows = []
        for t in trips[wo.id]:
            out_qty = max((t.dispatched_qty or 0) - (t.received_qty or 0) - (t.scrap_qty or 0), 0)
            if out_qty <= 0:
                continue
            vendor_out[_norm(t.dispatch_stage)] += out_qty
            trip_rows.append({"vendor": t.vendor_name, "dc_number": t.dc_number, "stage": _norm(t.dispatch_stage),
                              "qty": out_qty, "return_stage": t.target_return_stage, "status": t.status,
                              "sent_at": _iso(t.dispatched_at)})

        where: List[Dict[str, Any]] = []
        pk = packing[wo.id]
        # A packing record is created from the Final Inspection approval, so pieces it already carries
        # (awaiting packing + packed) are not counted a second time at FI.
        in_packing = pk["pending"] + pk["ready"]
        for stg in route:
            w = wips[wo.id].get(stg)
            if stg not in FLOOR_STAGES or not w:
                continue
            held = max((w.inproc_qty or 0) + (w.onhand_qty or 0) - vendor_out.get(stg, 0), 0)
            if stg == "FI":
                held = max(held - in_packing, 0)
            if held > 0:
                where.append({"stage": stg, "kind": "IN_HOUSE", "qty": held,
                              "inproc": w.inproc_qty or 0, "onhand": w.onhand_qty or 0})
        for t in trip_rows:
            where.append({"stage": t["stage"], "kind": "VENDOR", "qty": t["qty"], "vendor": t["vendor"],
                          "dc_number": t["dc_number"]})
        if pk["pending"] > 0:
            where.append({"stage": "PACKING", "kind": "AWAITING_PACKING", "qty": pk["pending"]})
        if pk["ready"] > 0:
            where.append({"stage": "BSR", "kind": "READY_TO_DISPATCH", "qty": pk["ready"]})
        if sent > 0:
            where.append({"stage": "DISPATCH", "kind": "DISPATCHED", "qty": sent})

        live = [x for x in where if x["kind"] != "DISPATCHED"]
        primary = max(live, key=lambda x: (x["qty"], route.index(x["stage"]) if x["stage"] in route else 0)) if live else None

        oars = [order.oar_number] if order.oar_number else []
        for a in allocs_by_wo.get(wo.id, []):
            o2 = order_by_id.get(a.order_id)
            if o2 and o2.oar_number and o2.oar_number not in oars:
                oars.append(o2.oar_number)
        cust = customers.get(order.customer_id)
        remaining = max(wo_qty - sent, 0)
        rows.append({
            "key": f"wo:{wo.id}", "wo_id": str(wo.id), "wo_number": wo.wo_number, "wo_status": status,
            "oar_id": str(order.id), "oar_number": order.oar_number, "oar_numbers": oars,
            "customer_code": cust.customer_code if cust else None, "customer_name": cust.name if cust else None,
            "customer_po": order.customer_po, "part_number": part.part_number,
            "customer_part_number": order.customer_part_number,
            "order_qty": order.po_qty, "wo_qty": wo_qty,
            "current_stage": _norm(wo.current_stage) or None,
            "primary_location": None if primary is None else {
                "stage": primary["stage"], "kind": primary["kind"], "qty": primary["qty"], "vendor": primary.get("vendor")},
            "where": where, "vendor_trips": trip_rows,
            "planned_vendor_trips": [
                {"vendor": i.vendor_name, "stage": _norm(i.stage), "qty": i.qty, "status": i.status,
                 "dc_number": i.dc_number, "expected_return": _iso(i.expected_return_date)} for i in intents[wo.id]],
            "packing": {"awaiting_packing": pk["pending"], "ready_to_dispatch": pk["ready"], "packed_total": pk["packed"]},
            "dispatched_qty": sent, "remaining_qty": remaining,
            "rejected_qty": sum((s.rejected_qty or 0) for s in wips[wo.id].values()),
            "classification": wo.classification, "is_replacement": bool(wo.is_replacement),
            "released": bool(wo.release_date), "route": route,
            "timeline": _timeline(routes[wo.id], wips[wo.id], route, wo, vendor_out, pk, sent),
            **_dates(order, remaining, today),
        })

    rank = {"OVERDUE": 0, "DUE_SOON": 1, "NO_DATE": 2, "ON_TRACK": 3, "DONE": 4}
    rows.sort(key=lambda r: (rank.get(r["health"], 9), r["effective_date"] or "9999", r["wo_number"] or ""))
    out["rows"] = rows
    out["summary"] = _summary(rows)
    return out


def _timeline(route_rows, wip_by_stage, route, wo, vendor_out, pk, sent):
    cur = _norm(wo.current_stage)
    cur_idx = route.index(cur) if cur in route else 0
    by_stage = {_norm(r.stage): r for r in route_rows}
    steps = []
    for idx, stg in enumerate(route):
        w, r = wip_by_stage.get(stg), by_stage.get(stg)
        step = {
            "stage": stg, "sequence": idx + 1, "target_qty": r.stage_target_qty if r else None,
            "ok_qty": (w.ok_qty if w else 0) or 0, "rejected_qty": (w.rejected_qty if w else 0) or 0,
            "in_process": (w.inproc_qty if w else 0) or 0, "on_hand": (w.onhand_qty if w else 0) or 0,
            "at_vendor": vendor_out.get(stg, 0),
            "planned_start": _iso(r.planned_start) if r else None, "planned_end": _iso(r.planned_end) if r else None,
            "state": "DONE" if idx < cur_idx else ("CURRENT" if idx == cur_idx else "PENDING"),
        }
        if stg == "PACKING":
            step.update(in_process=pk["pending"], on_hand=0, ok_qty=pk["packed"])
        elif stg == "BSR":
            step.update(in_process=0, on_hand=pk["ready"])
        elif stg == "DISPATCH":
            step.update(ok_qty=sent, in_process=0, on_hand=0)
        steps.append(step)
    return steps


def _summary(rows):
    s = {"rows": len(rows), "overdue": 0, "due_soon": 0, "on_track": 0, "no_date": 0, "done": 0,
         "wo_qty": 0, "remaining_qty": 0, "dispatched_qty": 0, "at_vendor_qty": 0, "ready_qty": 0}
    key = {"OVERDUE": "overdue", "DUE_SOON": "due_soon", "ON_TRACK": "on_track", "NO_DATE": "no_date", "DONE": "done"}
    for r in rows:
        s[key.get(r["health"], "on_track")] += 1
        s["wo_qty"] += r["wo_qty"] or 0
        s["remaining_qty"] += r["remaining_qty"] or 0
        s["dispatched_qty"] += r["dispatched_qty"] or 0
        s["at_vendor_qty"] += sum(x["qty"] for x in r["where"] if x["kind"] == "VENDOR")
        s["ready_qty"] += r["packing"]["ready_to_dispatch"] or 0
    return s
