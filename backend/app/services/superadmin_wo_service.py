"""Super admin Work Order control: change a work order's quantity, or move it forward / backward to any stage.

Same guarantees as the Data Editor (one transaction, locked rows, version check, preview, audit + correction log, read-back):
  * the whole work order is placed at one stage: every earlier stage is marked complete, that stage holds the pieces
    waiting to be worked, every later stage is cleared. Rejections already recorded at earlier stages are kept and
    the piece counts are derived from them, so the chain stays exact;
  * "BSR (ready for dispatch)" packs everything and puts it in BSR; moving back from Packing/BSR removes the packing
    record (only if nothing was dispatched);
  * after the change the stage balances are recalculated and CHECKED; if they do not come out exactly as intended
    the change is refused and nothing is saved.
Not handled here (refused with a clear reason, use the Data Editor instead): merged work orders, work orders with
pieces currently at a vendor, anything with dispatched pieces when moving back before Packing/BSR.
"""
import hashlib
import json
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.audit import AuditLog
from app.models.data_correction import DataCorrection
from app.models.dispatch import Dispatch
from app.models.packing import PackingRecord, PackingTransaction
from app.models.production_movement import ProductionMovement, StageWIP
from app.models.user import User
from app.models.vendor import VendorDispatch, VendorTripReturn
from app.models.dc_intent import VendorDispatchIntent
from app.models.work_order import WORoute, WorkOrder, WOStatus, WorkOrderOARAllocation
from app.services.oms_integration_service import OMSIntegrationService
from app.services.dc_link_service import DcLinkService

PACKING_NAMES = ("PACKING", "BSR", "PACKING / BSR", "PACKING/BSR")
BSR_READY = "BSR_READY"
OPEN_TRIP = ("AT_VENDOR", "PARTIALLY_RECEIVED")


def _bad(detail: str, code: int = status.HTTP_422_UNPROCESSABLE_ENTITY) -> HTTPException:
    return HTTPException(status_code=code, detail=detail)


def _wo(db: Session, wo_number: str, lock: bool = False) -> WorkOrder:
    q = db.query(WorkOrder).filter(WorkOrder.wo_number == (wo_number or "").strip())
    wo = (q.with_for_update() if lock else q).first()
    if wo is None:
        raise _bad(f"Work Order '{wo_number}' not found.", status.HTTP_404_NOT_FOUND)
    return wo


def _routes(db: Session, wo: WorkOrder) -> List[WORoute]:
    return db.query(WORoute).filter(WORoute.work_order_id == wo.id).order_by(WORoute.sequence).all()


def _is_packing(stage: str) -> bool:
    return (stage or "").upper() in PACKING_NAMES


def _wip(db: Session, wo: WorkOrder, stage: str, lock: bool = False) -> StageWIP:
    q = db.query(StageWIP).filter(StageWIP.work_order_id == wo.id, StageWIP.stage == stage)
    w = (q.with_for_update() if lock else q).first()
    if w is None:
        w = StageWIP(work_order_id=wo.id, stage=stage, ent_qty=0, ok_qty=0, inproc_qty=0, onhand_qty=0,
                     rejected_qty=0, available_wip=0, received_qty=0)
        db.add(w)
        db.flush()
    return w


def state(db: Session, wo_number: str) -> Dict[str, Any]:
    wo = _wo(db, wo_number)
    routes = _routes(db, wo)
    stages = []
    for r in routes:
        w = db.query(StageWIP).filter(StageWIP.work_order_id == wo.id, StageWIP.stage == r.stage).first()
        stages.append({"stage": r.stage, "target": r.stage_target_qty,
                       "ent": w.ent_qty if w else 0, "ok": w.ok_qty if w else 0, "inproc": w.inproc_qty if w else 0,
                       "onhand": w.onhand_qty if w else 0, "rejected": w.rejected_qty if w else 0})
    pr = db.query(PackingRecord).filter(PackingRecord.work_order_id == wo.id).first()
    disp = db.query(Dispatch).filter(Dispatch.work_order_id == wo.id).all()
    trips = db.query(VendorDispatch).filter(VendorDispatch.work_order_id == wo.id, VendorDispatch.status != "CANCELLED").all()
    merged = db.query(WorkOrderOARAllocation).filter(WorkOrderOARAllocation.work_order_id == wo.id).count() > 1
    out = {
        "wo_number": wo.wo_number,
        "status": wo.status.value if hasattr(wo.status, "value") else str(wo.status),
        "current_stage": wo.current_stage,
        "quantity": wo.physical_wo_qty,
        "oar_number": wo.order.oar_number if wo.order else None,
        "part_number": wo.order.part.part_number if (wo.order and wo.order.part) else None,
        "stages": stages,
        "packing": None if pr is None else {"packed": pr.packed_qty, "pending": pr.pending_qty, "ready": pr.ready_for_dispatch_qty,
                                            "dispatched": pr.dispatched_qty, "status": pr.status},
        "dispatched_qty": sum(d.dispatched_qty or 0 for d in disp),
        "dispatches": [{"invoice": d.invoice_number, "qty": d.dispatched_qty, "value": d.total_invoice_value, "paid": d.paid_amount or 0} for d in disp],
        "vendor_trips": [{"dc": t.dc_number, "status": t.status, "stage": t.dispatch_stage, "source_state": t.source_state,
                          "sent": t.dispatched_qty, "received": t.received_qty, "scrap": t.scrap_qty or 0, "at_vendor": _at_vendor(t)} for t in trips],
        "merged": merged,
        "allocations": [{"order_id": str(a.order_id), "oar": a.order.oar_number if a.order else None, "qty": a.allocated_qty}
                        for a in db.query(WorkOrderOARAllocation).filter(WorkOrderOARAllocation.work_order_id == wo.id)
                        .order_by(WorkOrderOARAllocation.created_at).all()],
        "payments_total": _payments_total(db, disp),
        "targets": [r.stage for r in routes if r.stage.upper() != "DISPATCH"] + [BSR_READY],
    }
    out["version"] = hashlib.sha256(json.dumps(out, sort_keys=True, default=str).encode()).hexdigest()[:20]
    out["dc_sync"] = DcLinkService.editor_sync_for_wo(db, wo.id)       # delivery news, not part of the version (it changes after the save)
    return out


def _at_vendor(t: VendorDispatch) -> int:
    if t.status not in OPEN_TRIP:
        return 0
    return max((t.dispatched_qty or 0) - (t.received_qty or 0) - (t.scrap_qty or 0), 0)


def _payments_total(db: Session, disp) -> float:
    from app.models.accounts import InvoicePayment
    nums = {d.invoice_number for d in disp if d.invoice_number}
    if not nums:
        return 0.0
    return float(sum(float(p.amount or 0) for p in db.query(InvoicePayment).filter(InvoicePayment.invoice_number.in_(nums)).all()))


# ---------------------------------------------------------------------------------------------------- reversing dispatches
def _reverse_dispatches(db: Session, wo: WorkOrder, actor: User, notes: List[str], force_payments: bool = False) -> None:
    """Moving a dispatched work order back un-dispatches it: the dispatch records are removed and everything that was
    derived from them follows (accounts invoice amount, tax-invoice line, PO closed-by-dispatch). Refused only where
    money is involved (a payment is recorded), because a payment cannot simply vanish."""
    from app.models.accounts import CustomerInvoice, InvoicePayment
    from app.models.customer_return import CustomerReturn
    from app.models.master_data import POMaster, POStatus
    ds = db.query(Dispatch).filter(Dispatch.work_order_id == wo.id).with_for_update().all()
    if not ds:
        return
    for d in ds:
        pays = db.query(InvoicePayment).filter(InvoicePayment.invoice_number == d.invoice_number).all()
        if (d.paid_amount or 0) > 0 or pays:
            total = sum(float(p.amount or 0) for p in pays) or (d.paid_amount or 0)
            if not force_payments:
                raise _bad(f"Invoice {d.invoice_number} has payments recorded (Rs {total:,.2f}). Tick 'also remove the recorded payments' "
                           f"to reverse them together with the dispatch, or reverse the payment in Invoices & Payments first.", 409)
            others = db.query(Dispatch).filter(Dispatch.invoice_number == d.invoice_number, Dispatch.work_order_id != wo.id).count()
            if others:
                raise _bad(f"Invoice {d.invoice_number} also covers shipments of other work orders, so its payments cannot be removed here. "
                           f"Reverse the payment in Invoices & Payments.", 409)
            for p in pays:
                notes.append(f"Payment of Rs {float(p.amount or 0):,.2f} on {d.invoice_number} (ref {p.reference or '-'}) removed together with the dispatch")
                db.delete(p)
    if db.query(CustomerReturn).filter(CustomerReturn.original_wo_id == wo.id).first() is not None:
        notes.append("A customer return exists for this work order; it stays on record unchanged")
    numbers = {d.invoice_number for d in ds}
    for d in ds:
        notes.append(f"Dispatch {d.invoice_number}: {d.dispatched_qty} pcs, value {d.total_invoice_value} reversed (removed)")
        if getattr(d, "sales_invoice_id", None):
            try:
                from app.models.sales_invoice import SalesInvoiceLine
                line = db.query(SalesInvoiceLine).filter(SalesInvoiceLine.invoice_id == d.sales_invoice_id,
                                                         SalesInvoiceLine.work_order_id == wo.id).first()
                if line is not None:
                    line.dispatched = False
                    notes.append(f"Tax invoice line for {wo.wo_number} is marked not dispatched again")
            except ImportError:
                pass
        db.delete(d)
    db.flush()
    for number in numbers:
        rest = db.query(Dispatch).filter(Dispatch.invoice_number == number).all()
        ci = db.query(CustomerInvoice).filter(CustomerInvoice.invoice_number == number).first()
        if ci is None:
            continue
        if not rest:
            db.delete(ci)
            notes.append(f"Accounts invoice {number} removed (no shipments left on it)")
        else:
            new_sum = round(sum(x.total_invoice_value or 0 for x in rest), 2)
            ci.amount = new_sum
            notes.append(f"Accounts invoice {number} amount set to {new_sum}")
    # a PO that was closed automatically because everything was dispatched is open again
    order = wo.order
    po = order.po_line.po if (order is not None and order.po_line is not None and getattr(order.po_line, "po", None) is not None) else None
    if po is None and order is not None and order.customer_id and order.customer_po:
        po = db.query(POMaster).filter(POMaster.customer_id == order.customer_id, POMaster.po_number == order.customer_po.strip()).first()
    if po is not None and po.status == POStatus.CLOSED:
        last = (db.query(AuditLog).filter(AuditLog.action == "PO_AUTO_CLOSED", AuditLog.entity_id == po.po_number)
                .order_by(AuditLog.created_at.desc()).first())
        if last is not None:
            try:
                po.status = POStatus(last.old_value) if last.old_value else POStatus.OPEN
            except ValueError:
                po.status = POStatus.OPEN
            notes.append(f"PO {po.po_number} reopened (it had closed automatically on full dispatch)")


# ---------------------------------------------------------------------------------------------------- operations
def _set_quantity(db: Session, wo: WorkOrder, new_qty: int, notes: List[str], allocations: Optional[Dict[str, int]] = None) -> None:
    routes = _routes(db, wo)
    if new_qty < 1:
        raise _bad("Quantity must be at least 1.")
    names = [r.stage for r in routes]
    wips = {r.stage: _wip(db, wo, r.stage, lock=True) for r in routes}
    old = wo.physical_wo_qty
    pr = db.query(PackingRecord).filter(PackingRecord.work_order_id == wo.id).with_for_update().first()
    if pr is not None and (pr.dispatched_qty or 0) > new_qty:
        raise _bad(f"{pr.dispatched_qty} pieces were already dispatched, more than the new quantity {new_qty}. "
                   f"Move the work order back first (that reverses the dispatch), then change the quantity.")
    # the work order's own numbers
    wo.physical_wo_qty = new_qty
    diff = new_qty - old
    if diff > 0:
        wo.excess_qty = (wo.excess_qty or 0) + diff
        wo.shortfall_qty = max(0, (wo.shortfall_qty or 0) - diff)
        if wo.shortfall_qty == 0:
            wo.shortfall = "No"
    else:
        wo.shortfall = "YES"
        wo.shortfall_qty = (wo.shortfall_qty or 0) - diff
        wo.shortfall_reason = wo.shortfall_reason or "Quantity reduced by super admin"
    for r in routes:
        r.stage_target_qty = new_qty
    notes.append(f"Work order quantity {old} -> {new_qty}; every stage target set to {new_qty}")
    # pieces recorded beyond the new quantity are trimmed from every stage (they no longer belong to this order)
    trimmed = []
    for i, st in enumerate(names):
        w = wips[st]
        before = (w.ent_qty, w.ok_qty)
        w.ent_qty = new_qty if i == 0 else min(w.ent_qty or 0, new_qty)
        w.ok_qty = min(w.ok_qty or 0, max(w.ent_qty - (w.rejected_qty or 0), 0))
        w.received_qty = w.ent_qty
        if before != (w.ent_qty, w.ok_qty) and i > 0:
            trimmed.append(f"{st} {before} -> ({w.ent_qty}, {w.ok_qty})")
    if trimmed:
        notes.append("Stage counters (entered, ok) trimmed to the new quantity: " + "; ".join(trimmed))
    if pr is not None:
        cap = new_qty
        for fld in ("fi_approved_qty", "available_for_packing", "received_qty"):
            setattr(pr, fld, min(getattr(pr, fld) or 0, cap))
        pr.packed_qty = min(pr.packed_qty or 0, cap)
        pr.ready_for_dispatch_qty = max(min(pr.ready_for_dispatch_qty or 0, cap - (pr.dispatched_qty or 0)), 0)
        pr.pending_qty = max(cap - (pr.packed_qty or 0), 0) if (pr.pending_qty or 0) > 0 else 0
        pr.pending_qty = min(pr.pending_qty or 0, cap - (pr.packed_qty or 0))
        notes.append("Packing record trimmed to the new quantity")
    # merged work orders: the per-OAR quantities follow
    allocs = (db.query(WorkOrderOARAllocation).filter(WorkOrderOARAllocation.work_order_id == wo.id)
              .order_by(WorkOrderOARAllocation.created_at).with_for_update().all())
    if allocs:
        if allocations:
            if set(allocations) != {str(a.order_id) for a in allocs}:
                raise _bad("The quantities given do not match this work order's OARs.")
            if sum(int(v) for v in allocations.values()) != new_qty or any(int(v) < 0 for v in allocations.values()):
                raise _bad(f"The OAR quantities must add up to the new quantity {new_qty}.")
            target = {k: int(v) for k, v in allocations.items()}
        else:
            target = {str(a.order_id): a.allocated_qty for a in allocs}
            left = diff
            for a in reversed(allocs):             # change the last OAR first, then the one before it
                k = str(a.order_id)
                if left < 0:
                    cut_ = min(-left, target[k])
                    target[k] -= cut_
                    left += cut_
                elif left > 0:
                    target[k] += left
                    left = 0
            if left:
                raise _bad("Could not spread the quantity change over the OARs.")
        for a in allocs:
            k = str(a.order_id)
            if target[k] != a.allocated_qty:
                notes.append(f"OAR {a.order.oar_number if a.order else k}: allocated {a.allocated_qty} -> {target[k]}")
                if target[k] == 0:
                    db.delete(a)
                else:
                    a.allocated_qty = target[k]


def _auto_receive(db: Session, wo: WorkOrder, tr: VendorDispatch, rem: int, dest: str, actor: User, notes: List[str],
                  reason: str = "", counted: Optional[int] = None, queued: Optional[List[Any]] = None) -> None:
    """The work order is placed beyond the gate an open vendor trip left from: close the trip in OMS (pieces are back, good) and
    close its DC request, so nobody has to receive them somewhere else first. When the trip belongs to a DC, DC Software is told
    (queued with this change, see DcLinkService.queue_editor_receipt): `counted` is the cumulative quantity the vendor returned."""
    now = datetime.now()
    tr.received_qty = (tr.received_qty or 0) + rem
    tr.status = "RECEIVED"
    tr.received_at = now
    tr.received_stage = tr.dispatch_stage
    tr.remarks = f"{tr.remarks or ''} | Received in OMS by super admin (work order placed at {dest})".strip(" |")
    db.add(VendorTripReturn(trip_id=tr.id, good_qty=rem, scrap_qty=0, decision="MOVED_ON",
                            destination_stage=(dest if dest != tr.dispatch_stage else None),
                            remarks="Super admin: work order placed beyond the vendor gate", received_by=actor.id))
    intent = db.query(VendorDispatchIntent).filter(VendorDispatchIntent.trip_id == tr.id).first()
    if intent is not None and intent.status not in ("APPROVED", "CANCELLED"):
        intent.status = "APPROVED"
        intent.received_qty = (intent.received_qty or 0) + rem
        intent.received_at = intent.received_at or now
        intent.security_in_at = intent.security_in_at or now
        intent.mrb_applicable = False
        intent.approved_at = now
        intent.approved_by = actor.id
        intent.approved_by_name = actor.full_name or actor.email
    db.add(AuditLog(user_id=actor.id, user_name=actor.full_name or actor.email, action="VENDOR_TRIP_RECEIVED_BY_SUPERADMIN",
                    entity="WorkOrder", entity_id=wo.wo_number, old_value=f"{rem} pcs at vendor (DC #{tr.dc_number})",
                    new_value=f"Received in OMS, placed at {dest}",
                    details="Closed in OMS; DC Software is told to record the Store receipt on the DC." if intent is not None and intent.dc_number
                    else "Closed in OMS."))
    if intent is not None and intent.dc_number and intent.status != "CANCELLED" and DcLinkService.enabled():
        cq = int(counted if counted is not None else rem)
        DcLinkService.queue_editor_receipt(db, intent, cq, actor, reason, "DATA_EDITOR_PLACE", wo.wo_number)
        if queued is not None:
            queued.append(intent.id)
        notes.append(f"{rem} pieces at vendor (DC {tr.dc_number}) received in OMS and placed at {dest}; DC Software is told the vendor "
                     f"returned {cq} pieces and will record the Store receipt (a refusal is shown here)")
    else:
        notes.append(f"{rem} pieces at vendor (DC {tr.dc_number}) received in OMS and placed at {dest}; the DC in DC Software is not linked, so it is not changed")


def _place(db: Session, wo: WorkOrder, target: str, actor: User, notes: List[str], force_payments: bool = False,
           reason: str = "", vendor_extra: int = 0, queued: Optional[List[Any]] = None) -> Dict[str, Any]:
    routes = _routes(db, wo)
    names = [r.stage for r in routes]
    pk = next((i for i, s in enumerate(names) if _is_packing(s)), None)
    bsr = target == BSR_READY
    if bsr:
        if pk is None:
            raise _bad("This work order's route has no Packing / BSR stage.")
        t = pk
    else:
        if target not in names:
            raise _bad(f"'{target}' is not on this work order's route ({' > '.join(names)}).")
        t = names.index(target)
    if names[t].upper() == "DISPATCH":
        raise _bad("A work order cannot be placed at Dispatch; use BSR (ready for dispatch) and dispatch from the Dispatch Center.")
    pr = db.query(PackingRecord).filter(PackingRecord.work_order_id == wo.id).with_for_update().first()
    dispatched = db.query(Dispatch).filter(Dispatch.work_order_id == wo.id).count()
    qty_total = wo.physical_wo_qty
    wips = {s: _wip(db, wo, s, lock=True) for s in names}

    # pieces that are out at a vendor stay at the vendor, held at the stage they left from
    vunp = {s: 0 for s in names}     # sent unprocessed: entered the stage but not worked
    vcomp = {s: 0 for s in names}    # sent after the stage's work: passed the stage but not yet moved on
    auto_receive = []                # open trips from an earlier gate: received in OMS because the work order is placed beyond them
    trips = db.query(VendorDispatch).filter(VendorDispatch.work_order_id == wo.id, VendorDispatch.status.in_(OPEN_TRIP)).all()
    for tr in trips:
        rem = _at_vendor(tr)
        if rem <= 0:
            continue
        if tr.source_state is None:
            raise _bad(f"DC {tr.dc_number} is an earlier-style vendor record ({rem} pieces at the vendor). Receive or cancel it in Vendor Tracking first.")
        if tr.dispatch_stage not in names:
            raise _bad(f"Pieces are at a vendor from '{tr.dispatch_stage}', which is not on this route.")
        si = names.index(tr.dispatch_stage)
        if si > t:
            raise _bad(f"{rem} pieces are at a vendor from {tr.dispatch_stage}, which is after {target}. Receive them first, or choose "
                       f"{tr.dispatch_stage} or a later stage.", 409)
        if si < t:
            auto_receive.append((tr, rem))          # the work order is placed beyond the vendor's gate: the pieces are back
            continue
        (vcomp if tr.source_state == "COMPLETED" else vunp)[tr.dispatch_stage] += rem
        notes.append(f"{rem} pieces at vendor (DC {tr.dc_number}) stay at the vendor")
    v_total = sum(vunp.values()) + sum(vcomp.values())

    rej = {s: wips[s].rejected_qty or 0 for s in names}
    good = qty_total - sum(rej[s] for s in names[:t]) - v_total
    if good < 0:
        raise _bad("Rejections and pieces at the vendor are more than the work order quantity.")
    # entered / ok per stage, derived backwards from the target so earlier rejections and vendor pieces stay exact
    ent = [0] * len(names)
    ok = [0] * len(names)
    ent[t] = good + vunp[names[t]] + vcomp[names[t]]
    ok[t] = vcomp[names[t]]
    for i in range(t - 1, -1, -1):
        ok[i] = ent[i + 1] + vcomp[names[i]]
        ent[i] = ok[i] + rej[names[i]] + vunp[names[i]]
    if ent[0] != qty_total:
        raise _bad(f"Piece counts do not add up ({ent[0]} entered at {names[0]} but the work order is {qty_total}).")
    cleared = [s for s in names[t:] if rej[s] > 0]
    if cleared:
        notes.append("Rejection counts recorded at this and later stages (" + ", ".join(f"{s}: {rej[s]}" for s in cleared) +
                     ") are cleared; their Quality tickets stay in MRB")

    if dispatched or (pr is not None and (pr.dispatched_qty or 0) > 0):
        _reverse_dispatches(db, wo, actor, notes, force_payments)

    for tr, rem in auto_receive:
        # Extra pieces the admin added to the quantity in this same action belong to the vendor's return when exactly one trip is
        # closed and the extra is no more than was sent (the same limit OMS and DC Software apply to extra pieces).
        extra = vendor_extra if (len(auto_receive) == 1 and 0 < vendor_extra <= (tr.dispatched_qty or 0)) else 0
        _auto_receive(db, wo, tr, rem, names[t] if not bsr else names[pk], actor, notes, reason, rem + extra, queued)
    before = {s: (wips[s].ent_qty, wips[s].ok_qty, wips[s].rejected_qty) for s in names}
    for i, s in enumerate(names):
        w = wips[s]
        if i < t:
            w.ent_qty, w.ok_qty, w.rejected_qty = ent[i], ok[i], rej[s]
        elif i == t:
            w.ent_qty, w.ok_qty, w.rejected_qty = ent[i], ok[i], 0
        else:
            w.ent_qty = w.ok_qty = w.rejected_qty = 0
        w.received_qty = w.ent_qty
        w.moved_out_qty = 0
    changed = [s for s in names if before[s] != (wips[s].ent_qty, wips[s].ok_qty, wips[s].rejected_qty)]
    if changed:
        notes.append("Stage counters (entered, ok, rejected): " + "; ".join(
            f"{s} {before[s]} -> ({wips[s].ent_qty}, {wips[s].ok_qty}, {wips[s].rejected_qty})" for s in changed))

    # packing record: rebuilt when the work order is at Packing/BSR, removed when it moves back before it
    if pr is not None:
        db.delete(pr)
        db.flush()
        notes.append("Existing packing record removed" if t < pk else "Packing record rebuilt")
        pr = None
    if t == pk and good > 0:
        pr = PackingRecord(work_order_id=wo.id, fi_approved_qty=good, available_for_packing=good, received_qty=good,
                           packed_qty=0, pending_qty=good, ready_for_dispatch_qty=0, dispatched_qty=0, status="In-Packing")
        db.add(pr)
        db.flush()
    if bsr and pr is not None:
        from app.services.packing_service import _get_next_packing_unit_code
        pr.packed_qty, pr.pending_qty, pr.ready_for_dispatch_qty, pr.status = good, 0, good, "Ready-for-Dispatch"
        pw = wips[names[pk]]
        pw.ok_qty, pw.onhand_qty = good, good
        db.add(PackingTransaction(work_order_id=wo.id, packing_unit_code=_get_next_packing_unit_code(db), packed_quantity=good,
                                  box_count=0, remarks="Super admin: placed in BSR", created_by=actor.id))
        notes.append(f"{good} pieces packed and ready for dispatch in BSR")
    # work order status
    if bsr:
        wo.status = WOStatus.READY
    elif t == 0:
        wo.status = WOStatus.RELEASED
    else:
        wo.status = WOStatus.IN_PRODUCTION
    prev = wo.current_stage or names[0]
    db.add(ProductionMovement(
        movement_id=_next_movement_id(db), source_type="SYSTEM", work_order_id=wo.id,
        part_id=wo.order.part_id if wo.order else None, from_stage=prev, to_stage=(names[pk] if bsr else target),
        quantity_moved=good, rejected_quantity=0, production_type="IN_HOUSE", operator_name=actor.full_name or actor.email,
        movement_date=str(datetime.now().date()), movement_time=datetime.now().strftime("%H:%M:%S"), heat_number=wo.heat_number,
        remarks=f"Super admin: work order placed {'in BSR (ready for dispatch)' if bsr else 'at ' + target}", created_by=actor.id))
    return {"names": names, "t": t, "good": good, "bsr": bsr}


def _next_movement_id(db: Session) -> str:
    from app.services.production_service import _get_next_movement_id
    return _get_next_movement_id(db)


def _verify(db: Session, wo: WorkOrder, plan: Dict[str, Any]) -> None:
    """After recalculation the balances must be exactly what was intended, or the change is refused."""
    names, t, good = plan["names"], plan["t"], plan["good"]
    problems = []
    for i, s in enumerate(names):
        w = db.query(StageWIP).filter(StageWIP.work_order_id == wo.id, StageWIP.stage == s).first()
        inproc, onhand = (w.inproc_qty if w else 0), (w.onhand_qty if w else 0)
        if i != t and (inproc or onhand):
            problems.append(f"{s} would hold {inproc + onhand} pieces")
        if i == t and (inproc + onhand) != good:
            problems.append(f"{s} would hold {inproc + onhand} instead of {good}")
    if problems:
        raise _bad("The recalculated balances do not match what was asked, so nothing was saved: " + "; ".join(problems) +
                   ". Tell me the work order number and I will look at it.", status.HTTP_409_CONFLICT)


def _stay_target(before: Dict[str, Any]) -> Optional[str]:
    """Where the whole work order sits now, when it sits at exactly one stage; None when the pieces are spread out.

    A quantity correction must keep the pieces where they are (e.g. all at FI), not send the difference back to F1.
    Spread-out work orders (several stages, vendor pieces, dispatches) keep the older behaviour."""
    if before.get("dispatches") or before.get("dispatched_qty"):
        return None
    if any((t.get("at_vendor") or 0) > 0 for t in before.get("vendor_trips", [])):
        return None
    held = [s for s in before["stages"] if (s["inproc"] or 0) + (s["onhand"] or 0) > 0]
    if len(held) != 1:
        return None
    s = held[0]
    if s["stage"].upper() == "DISPATCH":
        return None
    if (s["inproc"] or 0) + (s["onhand"] or 0) + sum(x["rejected"] or 0 for x in before["stages"]) != before["quantity"]:
        return None
    if _is_packing(s["stage"]):
        pk = before.get("packing")
        if pk and (pk["ready"] or 0) > 0 and (pk["pending"] or 0) == 0 and (pk["packed"] or 0) > 0:
            return BSR_READY
        if pk and (pk["packed"] or 0) > 0:
            return None               # partly packed: not a single clean position
    return s["stage"]


def _sync_closed_trip_quantity(db: Session, wo: WorkOrder, before: Dict[str, Any], new_qty: int, actor: User, reason: str,
                               notes: List[str], queued: List[Any]) -> None:
    """The admin ticked 'the vendor returned these pieces too' on a plain quantity change: DC Software is told the new cumulative
    count for the DC whose trip OMS already closed (Store counted less than the vendor really returned). Only an increase, only
    when no DC trip is still open (use 'place' then), only up to the quantity sent, and only with one candidate DC."""
    diff = new_qty - before["quantity"]
    if diff <= 0:
        raise _bad("Only a quantity increase can be sent to DC Software as extra pieces returned by the vendor. Untick the box, or correct the DC in DC Software.")
    if not DcLinkService.enabled():
        raise _bad("The DC Software link is not enabled, so the DC cannot be told. Untick the box.")
    if any((t.get("at_vendor") or 0) > 0 for t in before["vendor_trips"]):
        raise _bad("Pieces are still at a vendor. Place the work order at a stage beyond the vendor gate instead; that records the DC receipt too.", 409)
    intents = (db.query(VendorDispatchIntent).filter(VendorDispatchIntent.work_order_id == wo.id, VendorDispatchIntent.dc_number.isnot(None),
                                                     VendorDispatchIntent.status.in_(("RECEIVED", "MRB_DONE", "APPROVED")))
               .order_by(VendorDispatchIntent.created_at.desc()).all())
    if len(intents) != 1:
        raise _bad("This work order has " + ("no" if not intents else str(len(intents))) + " closed DC dispatches, so it is unclear which DC the extra pieces "
                   "belong to. Untick the box and correct the DC in DC Software.", 409)
    i = intents[0]
    tr = db.query(VendorDispatch).filter(VendorDispatch.id == i.trip_id).first()
    sent = (tr.dispatched_qty if tr is not None else i.qty) or 0
    if diff > sent:
        raise _bad(f"{diff} extra pieces is more than the {sent} sent on DC {i.dc_number}; extra pieces are accepted only up to the quantity sent.", 409)
    counted = int((tr.received_qty if tr is not None else i.received_qty) or 0) + int((tr.scrap_qty if tr is not None else 0) or 0) + diff
    DcLinkService.queue_editor_receipt(db, i, counted, actor, reason, "DATA_EDITOR_QUANTITY", wo.wo_number)
    queued.append(i.id)
    notes.append(f"DC Software is told the vendor returned {counted} pieces on DC {i.dc_number} (was {counted - diff}); it will record the Store receipt (a refusal is shown here)")


def apply(db: Session, wo_number: str, action: str, reason: str, expected_version: str, actor: User,
          new_qty: Optional[int] = None, target: Optional[str] = None, dry_run: bool = False,
          allocations: Optional[Dict[str, int]] = None, force_payments: bool = False, dc_sync: bool = False) -> Dict[str, Any]:
    reason = (reason or "").strip()
    queued: List[Any] = []
    if len(reason) < 3:
        raise _bad("A reason is required (at least 3 characters).")
    if action not in ("set_quantity", "place"):
        raise _bad("Unknown action.")
    try:
        wo = _wo(db, wo_number, lock=True)
        before = state(db, wo_number)
        if before["version"] != expected_version:
            raise _bad("This work order changed after you opened it. Reload it and try again.", status.HTTP_409_CONFLICT)
        notes: List[str] = []
        plan = None
        qty_changing = new_qty is not None and int(new_qty) != wo.physical_wo_qty
        if action == "set_quantity" and not qty_changing and not target:
            raise _bad("Enter a new quantity different from the current one.")
        if action == "place" and not target:
            raise _bad("Choose the stage to place the work order at.")
        stay = None
        if dc_sync and not qty_changing:
            raise _bad("Enter a new quantity to send to DC Software.")
        if qty_changing:
            stay = None if target else _stay_target(before)
            _set_quantity(db, wo, int(new_qty), notes, allocations)
            db.flush()
        dest = target or stay
        if dest:
            # a quantity change keeps the work order where it is; a chosen stage can be combined with it
            vendor_extra = max(int(new_qty) - before["quantity"], 0) if qty_changing else 0
            plan = _place(db, wo, dest, actor, notes, force_payments, reason, vendor_extra, queued)
            if stay:
                notes.append(f"Kept the work order at {'BSR (ready for dispatch)' if stay == BSR_READY else stay}")
        if dc_sync and qty_changing and not queued:
            _sync_closed_trip_quantity(db, wo, before, int(new_qty), actor, reason, notes, queued)
        db.flush()
        OMSIntegrationService.recompute_work_order(db, wo)
        db.flush()
        if plan is not None:
            _verify(db, wo, plan)
        db.expire(wo)
        after = state(db, wo_number)
        changes = {k: {"from": before[k], "to": after[k]} for k in ("status", "current_stage", "quantity") if before[k] != after[k]}
        for b, a in zip(before["stages"], after["stages"]):
            for f in ("ent", "ok", "inproc", "onhand", "rejected"):
                if b[f] != a[f]:
                    changes[f"{b['stage']}.{f}"] = {"from": b[f], "to": a[f]}
        if before["vendor_trips"] != after["vendor_trips"]:
            changes["vendor_trips"] = {"from": before["vendor_trips"], "to": after["vendor_trips"]}
        if before["dispatches"] != after["dispatches"]:
            changes["dispatches"] = {"from": before["dispatches"], "to": after["dispatches"]}
        if (before["packing"] or {}) != (after["packing"] or {}):
            changes["packing"] = {"from": before["packing"], "to": after["packing"]}
        if not changes:
            raise _bad("Nothing would change.")
        db.add(DataCorrection(entity="work_order_control", record_id=wo.wo_number, actor_id=actor.id, actor_name=actor.full_name or actor.email,
                              reason=reason, changes=json.dumps(changes, default=str), cascades=json.dumps(notes),
                              version_before=before["version"], version_after=after["version"]))
        db.add(AuditLog(user_id=actor.id, user_name=actor.full_name or actor.email, action="SUPERADMIN_WO_CONTROL", entity="WorkOrder",
                        entity_id=wo.wo_number, old_value=f"{before['status']} at {before['current_stage']}, qty {before['quantity']}",
                        new_value=f"{after['status']} at {after['current_stage']}, qty {after['quantity']}",
                        details=f"{action} {target or new_qty}: {reason}"[:900]))
        db.flush()
        if dry_run:
            db.rollback()
            return {"applied": False, "wo_number": wo_number, "changes": changes, "notes": notes, "after": after}
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise
    DcLinkService.send_editor_events(db, set(queued))      # after the commit: a DC Software outage never undoes the OMS change
    db.expire_all()
    saved = state(db, wo_number)
    return {"applied": True, "wo_number": wo_number, "changes": changes, "notes": notes, "after": saved}
