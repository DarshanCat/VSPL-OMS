"""Super admin Data Editor: correct any OMS record without breaking the database.

Guarantees (see docs/SUPERADMIN_DATA_EDITOR.md):
  * Atomic        - the edit, every automatic follow-on change, the audit row and the activity-log row are one
                    database transaction. Any failure rolls back ALL of it.
  * Consistent    - values are type-checked; NOT NULL, length, unique, foreign-key and enum rules are checked BEFORE
                    the write; after the follow-on changes a set of business invariants is re-checked and the edit is
                    refused if it would make any invariant newly false.
  * Isolated      - the row (and the rows its follow-on changes touch) are locked with SELECT ... FOR UPDATE, and the
                    caller must send the version it saw (optimistic concurrency): a stale edit is refused (409).
  * Durable       - the response is sent only after COMMIT, and the committed values are read back from the database.
Linked values adapt automatically (invoice number everywhere it is stored, quantities in Packing/WIP/Work Order,
invoice totals, payment status, ...). Everything that adapted is listed in the result and in the correction log.
"""
import datetime as _dt
import enum
import hashlib
import json
import uuid
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Dict, List, Optional, Tuple

from fastapi import HTTPException, status
from sqlalchemy import Boolean, Date, DateTime, Enum as SAEnum, Float, Integer, Numeric, String, Text, select, func, inspect as sa_inspect
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.core.database import Base
from app.models.audit import AuditLog
from app.models.data_correction import DataCorrection
from app.models.user import User

# Immutable ledgers and secrets are never editable.
BLOCKED_TABLES = {"audit_logs", "data_corrections"}
BLOCKED_COLUMNS = {("users", "hashed_password"), ("users", "is_super_admin")}
READ_ONLY_COLUMNS = {"created_at"}


def _bad(detail: str, code: int = status.HTTP_422_UNPROCESSABLE_ENTITY) -> HTTPException:
    return HTTPException(status_code=code, detail=detail)


# ----------------------------------------------------------------------------------------------- registry
def _models() -> Dict[str, type]:
    out: Dict[str, type] = {}
    for mapper in Base.registry.mappers:
        cls = mapper.class_
        t = getattr(cls, "__tablename__", None)
        if t and t not in BLOCKED_TABLES and len(mapper.primary_key) == 1:
            out[t] = cls
    return out


def _model(entity: str) -> type:
    m = _models().get(entity)
    if m is None:
        raise _bad(f"'{entity}' is not an editable table.", status.HTTP_404_NOT_FOUND)
    return m


def _kind(col) -> str:
    t = col.type
    if isinstance(t, SAEnum):
        return "enum"
    if isinstance(t, Boolean):
        return "bool"
    if isinstance(t, Integer):
        return "int"
    if isinstance(t, Float):
        return "float"
    if isinstance(t, Numeric):
        return "decimal"
    if isinstance(t, DateTime):
        return "datetime"
    if isinstance(t, Date):
        return "date"
    if t.__class__.__name__ == "GUID":
        return "uuid"
    if isinstance(t, (String, Text)):
        return "str"
    return "other"


def _enum_values(col) -> List[str]:
    cls = getattr(col.type, "enum_class", None)
    if cls is not None:
        return [e.value for e in cls]
    return list(col.type.enums)


def _editable(table: str, col) -> bool:
    return not (col.primary_key or col.name in READ_ONLY_COLUMNS or (table, col.name) in BLOCKED_COLUMNS or _kind(col) == "other")


def describe_entities(db: Session) -> List[Dict[str, Any]]:
    out = []
    for t, cls in sorted(_models().items()):
        out.append({"entity": t, "columns": len(cls.__table__.columns)})
    return out


def describe_entity(entity: str) -> Dict[str, Any]:
    cls = _model(entity)
    table = cls.__table__
    cols = []
    for c in table.columns:
        fk = next(iter(c.foreign_keys), None)
        cols.append({
            "name": c.name, "kind": _kind(c), "nullable": bool(c.nullable), "editable": _editable(entity, c),
            "primary_key": bool(c.primary_key),
            "max_length": getattr(c.type, "length", None),
            "enum": _enum_values(c) if _kind(c) == "enum" else None,
            "references": f"{fk.column.table.name}.{fk.column.name}" if fk is not None else None,
        })
    return {"entity": entity, "primary_key": next(iter(table.primary_key.columns)).name, "columns": cols}


# ----------------------------------------------------------------------------------------------- values
def _ser(v: Any) -> Any:
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    if isinstance(v, enum.Enum):
        return v.value
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, (_dt.datetime, _dt.date)):
        return v.isoformat()
    if isinstance(v, uuid.UUID):
        return str(v)
    return str(v)


def _row_dict(obj) -> Dict[str, Any]:
    return {c.name: _ser(getattr(obj, c.key if hasattr(obj, c.key) else c.name)) for c in obj.__table__.columns
            if (obj.__table__.name, c.name) not in BLOCKED_COLUMNS}


def _version(values: Dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(values, sort_keys=True, default=str).encode()).hexdigest()[:20]


def _coerce(entity: str, col, raw: Any) -> Any:
    """Type-check one incoming value against its column; returns the Python value to store."""
    name = col.name
    if raw is None or (isinstance(raw, str) and raw.strip() == "" and _kind(col) not in ("str",)):
        if not col.nullable:
            raise _bad(f"{name} cannot be empty.")
        return None
    k = _kind(col)
    try:
        if k == "bool":
            if isinstance(raw, bool):
                return raw
            if str(raw).strip().lower() in ("true", "1", "yes"):
                return True
            if str(raw).strip().lower() in ("false", "0", "no"):
                return False
            raise ValueError
        if k == "int":
            d = Decimal(str(raw))
            if d != d.to_integral_value():
                raise ValueError
            return int(d)
        if k == "float":
            return float(raw)
        if k == "decimal":
            d = Decimal(str(raw))
            if col.type.scale is not None:
                d = d.quantize(Decimal(1).scaleb(-col.type.scale))
            return d
        if k == "datetime":
            s = str(raw).replace("Z", "+00:00")
            return _dt.datetime.fromisoformat(s)
        if k == "date":
            return _dt.date.fromisoformat(str(raw)[:10])
        if k == "uuid":
            return uuid.UUID(str(raw))
        if k == "enum":
            vals = _enum_values(col)
            s = str(raw)
            match = next((v for v in vals if v == s or v.lower() == s.lower()), None)
            if match is None:
                raise _bad(f"{name} must be one of: {', '.join(vals)}.")
            cls = getattr(col.type, "enum_class", None)
            return cls(match) if cls is not None else match
        if k == "str":
            s = str(raw)
            if not col.nullable and s.strip() == "":
                raise _bad(f"{name} cannot be empty.")
            ln = getattr(col.type, "length", None)
            if ln and len(s) > ln:
                raise _bad(f"{name} is too long ({len(s)} > {ln} characters).")
            return s
    except HTTPException:
        raise
    except (ValueError, InvalidOperation, TypeError):
        raise _bad(f"'{raw}' is not a valid {k} value for {name}.")
    raise _bad(f"{name} cannot be edited.")


def _check_references_and_uniques(db: Session, cls: type, obj, changed: List[str]) -> None:
    table = cls.__table__
    pk_col = next(iter(table.primary_key.columns))
    for c in table.columns:
        if c.name not in changed:
            continue
        v = getattr(obj, c.name)
        if v is None:
            continue
        for fk in c.foreign_keys:
            ok = db.execute(select(fk.column).where(fk.column == v).limit(1)).first()
            if ok is None:
                raise _bad(f"{c.name}: no record {_ser(v)} exists in {fk.column.table.name}.")
    # unique columns / unique constraints / unique indexes that include a changed column
    groups: List[List[Any]] = []
    for c in table.columns:
        if c.unique:
            groups.append([c])
    for con in table.constraints:
        if con.__class__.__name__ == "UniqueConstraint":
            groups.append(list(con.columns))
    for ix in table.indexes:
        if ix.unique:
            groups.append(list(ix.columns))
    seen = set()
    for g in groups:
        key = tuple(sorted(c.name for c in g))
        if key in seen or not any(c.name in changed for c in g):
            continue
        seen.add(key)
        vals = [getattr(obj, c.name) for c in g]
        if any(v is None for v in vals):
            continue
        q = select(func.count()).select_from(table).where(pk_col != getattr(obj, pk_col.name))
        for c, v in zip(g, vals):
            q = q.where(c == v)
        if db.execute(q).scalar():
            raise _bad(f"{' + '.join(c.name for c in g)} = {', '.join(str(_ser(v)) for v in vals)} already exists in {table.name}.",
                       status.HTTP_409_CONFLICT)


# ----------------------------------------------------------------------------------------------- invariants
def _wo_of(obj) -> Optional[uuid.UUID]:
    return getattr(obj, "work_order_id", None) or (obj.id if obj.__table__.name == "work_orders" else None)


def _invariants(db: Session, wo_id) -> Dict[str, bool]:
    """Business rules that must stay true for a work order (key -> holds). Only NEWLY false rules block an edit,
    so a record that was already off before the edit can still be corrected."""
    from app.models.dispatch import Dispatch
    from app.models.packing import PackingRecord
    out: Dict[str, bool] = {}
    if wo_id is None:
        return out
    pr = db.query(PackingRecord).filter(PackingRecord.work_order_id == wo_id).first()
    ds = db.query(Dispatch).filter(Dispatch.work_order_id == wo_id).all()
    if pr is not None:
        out["packing: dispatched = sum of dispatches"] = (pr.dispatched_qty or 0) == sum(d.dispatched_qty or 0 for d in ds)
        out["packing: nothing negative"] = min(pr.ready_for_dispatch_qty or 0, pr.pending_qty or 0, pr.dispatched_qty or 0) >= 0
    for d in ds:
        tag = f"dispatch {d.invoice_number or d.id}"
        out[f"{tag}: value = qty x price"] = abs((d.total_invoice_value or 0) - round((d.dispatched_qty or 0) * (d.unit_price or 0), 2)) < 0.01
        paid, tot = d.paid_amount or 0, d.total_invoice_value or 0
        want = "UNPAID" if paid <= 0 else ("PAID" if paid >= tot else "PARTIALLY_PAID")
        out[f"{tag}: payment status matches amount paid"] = (d.payment_status in (want, "OVERDUE")) or (d.payment_status or "") == want
        out[f"{tag}: quantity positive"] = (d.dispatched_qty or 0) > 0
        if getattr(d, "sales_invoice_id", None):
            from app.models.sales_invoice import SalesInvoice
            inv = db.get(SalesInvoice, d.sales_invoice_id)
            out[f"{tag}: same number as its tax invoice"] = inv is not None and inv.invoice_number == d.invoice_number
    return out


# ----------------------------------------------------------------------------------------------- follow-on changes
class Ctx:
    def __init__(self, db: Session, actor: User):
        self.db, self.actor, self.notes, self.touched_wos = db, actor, [], set()

    def note(self, msg: str) -> None:
        self.notes.append(msg)


def _sum_dispatch_value(db: Session, number: str) -> float:
    from app.models.dispatch import Dispatch
    return round(sum(d.total_invoice_value or 0 for d in db.query(Dispatch).filter(Dispatch.invoice_number == number).all()), 2)


def _rename_invoice(ctx: Ctx, old: str, new: str, skip_obj=None) -> None:
    """Invoice number is stored as text in several tables. Move every one of them from `old` to `new`."""
    from app.models.accounts import CustomerInvoice, InvoicePayment
    from app.models.customer_return import CustomerReturn
    from app.models.dispatch import Dispatch
    try:
        from app.models.sales_invoice import SalesInvoice
    except ImportError:            # build without the tax-invoice generator
        SalesInvoice = None
    db = ctx.db
    unique_models = [(m, l) for m, l in ((SalesInvoice, "tax invoice"), (CustomerInvoice, "accounts invoice")) if m is not None]
    renamed_models = [(m, l) for m, l in ((Dispatch, "dispatch"), (CustomerInvoice, "accounts invoice"), (InvoicePayment, "payment"),
                                          (CustomerReturn, "customer return"), (SalesInvoice, "tax invoice")) if m is not None]
    for model, label in unique_models:
        if db.query(model).filter(model.invoice_number == new).first() is not None and not (skip_obj is not None and isinstance(skip_obj, model)):
            raise _bad(f"Invoice number {new} already exists ({label}).", status.HTTP_409_CONFLICT)
    for model, label in renamed_models:
        if skip_obj is not None and isinstance(skip_obj, model):
            for r in db.query(model).filter(model.invoice_number == old, model.id != skip_obj.id).all():
                r.invoice_number = new
            continue
        rows = db.query(model).filter(model.invoice_number == old).all()
        for r in rows:
            r.invoice_number = new
        if rows:
            ctx.note(f"Invoice number {old} -> {new} on {len(rows)} {label} record(s)")


def _refresh_invoice_totals(ctx: Ctx, inv) -> None:
    from app.models.sales_invoice import SalesInvoiceLine
    from app.services.sales_invoice_service import compute_totals
    lines = db_lines = ctx.db.query(SalesInvoiceLine).filter(SalesInvoiceLine.invoice_id == inv.id).all()
    t = compute_totals(lines, inv.seller_state_code, inv.place_of_supply)
    inv.taxable_total, inv.cgst_total, inv.sgst_total, inv.igst_total = t["taxable"], t["cgst"], t["sgst"], t["igst"]
    inv.round_off, inv.grand_total, inv.tax_mode = t["round_off"], t["grand"], t["mode"]
    ctx.note(f"Tax invoice {inv.invoice_number or 'draft'} totals recalculated (grand total {inv.grand_total})")
    if inv.invoice_number:
        from app.models.accounts import CustomerInvoice
        ci = ctx.db.query(CustomerInvoice).filter(CustomerInvoice.invoice_number == inv.invoice_number).first()
        if ci is not None:
            ci.amount = inv.grand_total
            ctx.note(f"Accounts invoice {inv.invoice_number} amount set to {inv.grand_total}")


def _packing_status(pr, wo) -> None:
    from app.models.work_order import WOStatus
    if (pr.ready_for_dispatch_qty or 0) == 0 and (pr.pending_qty or 0) == 0 and (pr.dispatched_qty or 0) > 0:
        pr.status = "Fully-Dispatched"
        wo.status = WOStatus.DISPATCHED
        wo.current_stage = "Completed"
    elif (pr.dispatched_qty or 0) > 0:
        pr.status = "Partially-Dispatched"
        if wo.status == WOStatus.DISPATCHED:
            wo.status = WOStatus.READY
    elif (pr.pending_qty or 0) == 0:
        pr.status = "Ready-for-Dispatch"
    else:
        pr.status = "In-Packing"


def _after_dispatch(ctx: Ctx, obj, before: Dict[str, Any], changed: List[str]) -> None:
    from app.models.packing import PackingRecord
    from app.models.production_movement import StageWIP
    from app.models.work_order import WORoute, WorkOrder
    db = ctx.db
    linked_invoice_id = getattr(obj, "sales_invoice_id", None)
    prev_value = before.get("total_invoice_value") or 0
    old_number = before.get("invoice_number")
    ctx.touched_wos.add(obj.work_order_id)

    # quantity -> Packing record, terminal WIP, Work Order
    if "dispatched_qty" in changed:
        delta = obj.dispatched_qty - int(before["dispatched_qty"])
        if obj.dispatched_qty <= 0:
            raise _bad("Dispatched quantity must be more than 0 (delete is not offered; use Return for a returned shipment).")
        wo = db.query(WorkOrder).filter(WorkOrder.id == obj.work_order_id).with_for_update().first()
        pr = db.query(PackingRecord).filter(PackingRecord.work_order_id == obj.work_order_id).with_for_update().first()
        if pr is not None and delta:
            if delta > (pr.ready_for_dispatch_qty or 0):
                raise _bad(f"Only {pr.ready_for_dispatch_qty or 0} more piece(s) are ready for dispatch on {wo.wo_number}; "
                           f"cannot raise this dispatch by {delta}.")
            pr.ready_for_dispatch_qty -= delta
            pr.dispatched_qty += delta
            _packing_status(pr, wo)
            ctx.note(f"{wo.wo_number}: packing ready-for-dispatch {pr.ready_for_dispatch_qty + delta} -> {pr.ready_for_dispatch_qty}, "
                     f"dispatched {pr.dispatched_qty - delta} -> {pr.dispatched_qty}")
            routes = db.query(WORoute).filter(WORoute.work_order_id == wo.id).order_by(WORoute.sequence).all()
            term = routes[-1].stage if routes else "DISPATCH"
            w = db.query(StageWIP).filter(StageWIP.work_order_id == wo.id, StageWIP.stage == term).with_for_update().first()
            if w is not None:
                w.ent_qty += delta
                w.ok_qty += delta
                w.moved_out_qty += delta
                ctx.note(f"{wo.wo_number}: {term} stage counters moved by {delta}")
        if "total_invoice_value" not in changed:
            obj.total_invoice_value = round(obj.dispatched_qty * (obj.unit_price or 0), 2)
            changed.append("total_invoice_value")
            ctx.note(f"Invoice value recalculated: {obj.dispatched_qty} x {obj.unit_price} = {obj.total_invoice_value}")

    if "unit_price" in changed and "total_invoice_value" not in changed:
        obj.total_invoice_value = round((obj.dispatched_qty or 0) * (obj.unit_price or 0), 2)
        changed.append("total_invoice_value")
        ctx.note(f"Invoice value recalculated: {obj.dispatched_qty} x {obj.unit_price} = {obj.total_invoice_value}")

    # amount paid / value -> payment status
    if ({"paid_amount", "total_invoice_value"} & set(changed)) and "payment_status" not in changed:
        paid, tot = obj.paid_amount or 0, obj.total_invoice_value or 0
        new = "UNPAID" if paid <= 0 else ("PAID" if paid >= tot else "PARTIALLY_PAID")
        if new != obj.payment_status and obj.payment_status != "OVERDUE":
            ctx.note(f"Payment status {obj.payment_status} -> {new}")
            obj.payment_status = new
            changed.append("payment_status")

    # tax invoice line + totals follow qty / price
    if linked_invoice_id and ({"dispatched_qty", "unit_price"} & set(changed)):
        from app.models.sales_invoice import SalesInvoice, SalesInvoiceLine
        line = db.query(SalesInvoiceLine).filter(SalesInvoiceLine.invoice_id == linked_invoice_id,
                                                 SalesInvoiceLine.work_order_id == obj.work_order_id).first()
        inv = db.get(SalesInvoice, linked_invoice_id)
        if line is not None and inv is not None:
            line.qty = obj.dispatched_qty
            line.rate = Decimal(str(obj.unit_price or 0))
            ctx.note(f"Tax invoice line {line.line_no}: qty {line.qty}, rate {line.rate}")
            _refresh_invoice_totals(ctx, inv)

    # invoice number
    if "invoice_number" in changed and old_number != obj.invoice_number:
        new = (obj.invoice_number or "").strip()
        if not new:
            raise _bad("Invoice number cannot be empty.")
        obj.invoice_number = new
        from app.models.dispatch import Dispatch
        siblings = db.query(Dispatch).filter(Dispatch.invoice_number == old_number, Dispatch.id != obj.id).count()
        if linked_invoice_id or siblings == 0:
            # the whole invoice is renamed everywhere (this row already carries the new number)
            _rename_invoice(ctx, old_number, new, skip_obj=obj)
        else:
            # only this shipment moves to another invoice; the old invoice keeps its other shipments
            from app.models.accounts import CustomerInvoice
            old_ci = db.query(CustomerInvoice).filter(CustomerInvoice.invoice_number == old_number).first()
            new_ci = db.query(CustomerInvoice).filter(CustomerInvoice.invoice_number == new).first()
            if new_ci is None:
                db.add(CustomerInvoice(invoice_number=new, amount=obj.total_invoice_value, invoice_date=old_ci.invoice_date if old_ci else None))
                ctx.note(f"Accounts invoice {new} created")
            if old_ci is not None and old_ci.amount is not None:
                db.flush()
                old_ci.amount = _sum_dispatch_value(db, old_number)
                ctx.note(f"Accounts invoice {old_number} amount now {old_ci.amount}")
            ctx.note(f"This shipment moved from invoice {old_number} to {new}")
    # accounts invoice amount follows the dispatch values (only when it was equal to their sum before)
    if {"dispatched_qty", "unit_price", "total_invoice_value"} & set(changed) and "invoice_number" not in changed:
        from app.models.accounts import CustomerInvoice
        ci = db.query(CustomerInvoice).filter(CustomerInvoice.invoice_number == obj.invoice_number).first()
        if ci is not None and ci.amount is not None:
            db.flush()
            now_sum = _sum_dispatch_value(db, obj.invoice_number)
            prev_sum = round(now_sum - (obj.total_invoice_value or 0) + prev_value, 2)
            if abs(float(ci.amount) - prev_sum) < 0.01:
                ci.amount = Decimal(str(now_sum))
                ctx.note(f"Accounts invoice {obj.invoice_number} amount {prev_sum} -> {now_sum}")


def _after_sales_invoice(ctx: Ctx, obj, before: Dict[str, Any], changed: List[str]) -> None:
    if "invoice_number" in changed and before.get("invoice_number") != obj.invoice_number:
        old, new = before.get("invoice_number"), (obj.invoice_number or "").strip() or None
        if old and new:
            obj.invoice_number = old
            _rename_invoice(ctx, old, new, skip_obj=obj)
            obj.invoice_number = new
        elif old and not new:
            raise _bad("An issued tax invoice cannot lose its number.")


def _after_sales_invoice_line(ctx: Ctx, obj, before: Dict[str, Any], changed: List[str]) -> None:
    from app.models.dispatch import Dispatch
    from app.models.sales_invoice import SalesInvoice
    inv = ctx.db.get(SalesInvoice, obj.invoice_id)
    if inv is None:
        return
    ctx.db.flush()
    _refresh_invoice_totals(ctx, inv)
    if {"qty", "rate"} & set(changed):
        for d in ctx.db.query(Dispatch).filter(Dispatch.sales_invoice_id == inv.id, Dispatch.work_order_id == obj.work_order_id).all():
            d.dispatched_qty = obj.qty if "qty" in changed else d.dispatched_qty
            d.unit_price = float(obj.rate)
            d.total_invoice_value = round(d.dispatched_qty * d.unit_price, 2)
            ctx.note(f"Dispatch {d.invoice_number}: qty {d.dispatched_qty}, price {d.unit_price}, value {d.total_invoice_value}")
            ctx.touched_wos.add(d.work_order_id)


def _after_packing(ctx: Ctx, obj, before: Dict[str, Any], changed: List[str]) -> None:
    from app.models.work_order import WorkOrder
    wo = ctx.db.get(WorkOrder, obj.work_order_id)
    if wo is not None and ({"ready_for_dispatch_qty", "dispatched_qty", "pending_qty"} & set(changed)) and "status" not in changed:
        _packing_status(obj, wo)
    ctx.touched_wos.add(obj.work_order_id)


def _after_work_order(ctx: Ctx, obj, before: Dict[str, Any], changed: List[str]) -> None:
    from app.models.work_order import WORoute
    if "physical_wo_qty" in changed:
        for r in ctx.db.query(WORoute).filter(WORoute.work_order_id == obj.id).all():
            r.stage_target_qty = obj.physical_wo_qty
        ctx.note(f"All route stage targets set to {obj.physical_wo_qty}")
    ctx.touched_wos.add(obj.id)


def _after_customer_invoice(ctx: Ctx, obj, before: Dict[str, Any], changed: List[str]) -> None:
    if "invoice_number" in changed and before.get("invoice_number") != obj.invoice_number:
        old, new = before["invoice_number"], (obj.invoice_number or "").strip()
        if not new:
            raise _bad("Invoice number cannot be empty.")
        obj.invoice_number = old
        _rename_invoice(ctx, old, new, skip_obj=obj)
        obj.invoice_number = new


def _after_invoice_payment(ctx: Ctx, obj, before: Dict[str, Any], changed: List[str]) -> None:
    ctx.note("Payment recorded against this invoice changed; Accounts balances are derived from it")


HOOKS: Dict[str, Callable[[Ctx, Any, Dict[str, Any], List[str]], None]] = {
    "dispatches": _after_dispatch,
    "sales_invoices": _after_sales_invoice,
    "sales_invoice_lines": _after_sales_invoice_line,
    "packing_records": _after_packing,
    "work_orders": _after_work_order,
    "customer_invoices": _after_customer_invoice,
    "invoice_payments": _after_invoice_payment,
}
RECOMPUTE_TABLES = {"stage_wips", "wo_routes", "packing_records", "dispatches", "work_orders", "production_updates"}


# ----------------------------------------------------------------------------------------------- public API
def get_record(db: Session, entity: str, record_id: str) -> Dict[str, Any]:
    cls = _model(entity)
    obj = db.get(cls, _pk_value(cls, record_id))
    if obj is None:
        raise _bad(f"No {entity} record {record_id}.", status.HTTP_404_NOT_FOUND)
    values = _row_dict(obj)
    return {"entity": entity, "id": record_id, "values": values, "version": _version(values)}


def _pk_value(cls: type, record_id: str):
    col = next(iter(cls.__table__.primary_key.columns))
    k = _kind(col)
    try:
        if k == "uuid":
            return uuid.UUID(str(record_id))
        if k == "int":
            return int(record_id)
    except ValueError:
        raise _bad(f"'{record_id}' is not a valid id.", status.HTTP_404_NOT_FOUND)
    return record_id


def list_records(db: Session, entity: str, q: Optional[str], limit: int = 50, offset: int = 0) -> Dict[str, Any]:
    cls = _model(entity)
    table = cls.__table__
    query = db.query(cls)
    if q and q.strip():
        like = f"%{q.strip()}%"
        from sqlalchemy import or_, cast
        text_cols = [c for c in table.columns if _kind(c) in ("str", "uuid") and (entity, c.name) not in BLOCKED_COLUMNS]
        if text_cols:
            query = query.filter(or_(*[cast(c, String).ilike(like) for c in text_cols]))
    order = table.c.created_at.desc() if "created_at" in table.c else next(iter(table.primary_key.columns))
    total = query.count()
    rows = query.order_by(order).offset(max(offset, 0)).limit(min(max(limit, 1), 200)).all()
    pk = next(iter(table.primary_key.columns)).name
    return {"entity": entity, "total": total, "rows": [{"id": _ser(getattr(r, pk)), "values": _row_dict(r)} for r in rows]}


def search_all(db: Session, q: str, per_table: int = 5) -> List[Dict[str, Any]]:
    """Search every editable table for the text (names, numbers, ids) and return the best few rows from each table that has a match."""
    from sqlalchemy import or_, cast
    q = (q or "").strip()
    if len(q) < 2:
        raise _bad("Type at least 2 characters to search.")
    like = f"%{q}%"
    is_uuid = False
    try:
        uuid.UUID(q)
        is_uuid = True
    except ValueError:
        pass
    out = []
    for entity, cls in sorted(_models().items()):
        table = cls.__table__
        cols = [c for c in table.columns if (entity, c.name) not in BLOCKED_COLUMNS and (_kind(c) == "str" or (is_uuid and _kind(c) == "uuid"))]
        if not cols:
            continue
        try:
            rows = db.query(cls).filter(or_(*[cast(c, String).ilike(like) for c in cols])).limit(per_table + 1).all()
        except Exception:
            db.rollback()
            continue
        if not rows:
            continue
        pk = next(iter(table.primary_key.columns)).name
        out.append({"entity": entity, "more": len(rows) > per_table,
                    "rows": [{"id": _ser(getattr(r, pk)), "values": _row_dict(r)} for r in rows[:per_table]]})
    return out


def history(db: Session, entity: Optional[str], record_id: Optional[str], limit: int = 100) -> List[Dict[str, Any]]:
    q = db.query(DataCorrection)
    if entity:
        q = q.filter(DataCorrection.entity == entity)
    if record_id:
        q = q.filter(DataCorrection.record_id == record_id)
    return [{
        "id": str(r.id), "entity": r.entity, "record_id": r.record_id, "actor_name": r.actor_name, "reason": r.reason,
        "changes": json.loads(r.changes), "cascades": json.loads(r.cascades or "[]"),
        "created_at": r.created_at.isoformat() if r.created_at else None,
    } for r in q.order_by(DataCorrection.created_at.desc()).limit(min(limit, 500)).all()]


def apply_change(db: Session, entity: str, record_id: str, changes: Dict[str, Any], reason: str,
                 expected_version: str, actor: User, dry_run: bool = False) -> Dict[str, Any]:
    """The one write path. Everything below happens in ONE transaction; any error rolls everything back."""
    reason = (reason or "").strip()
    if len(reason) < 3:
        raise _bad("A reason is required (at least 3 characters).")
    if not changes:
        raise _bad("Nothing to change.")
    cls = _model(entity)
    table = cls.__table__
    cols = {c.name: c for c in table.columns}
    for f in changes:
        c = cols.get(f)
        if c is None:
            raise _bad(f"{entity} has no field '{f}'.")
        if not _editable(entity, c):
            raise _bad(f"{f} cannot be edited.")
    try:
        pk = _pk_value(cls, record_id)
        pk_col = next(iter(table.primary_key.columns))
        obj = db.query(cls).filter(getattr(cls, pk_col.key) == pk).with_for_update().first()
        if obj is None:
            raise _bad(f"No {entity} record {record_id}.", status.HTTP_404_NOT_FOUND)
        before = _row_dict(obj)
        if expected_version != _version(before):
            raise _bad("This record was changed by someone else after you opened it. Reload it and try again.", status.HTTP_409_CONFLICT)

        wo_id = _wo_of(obj)
        # Rules that held BEFORE the edit, for every work order the edit can reach (so old, unrelated problems never block a fix).
        inv_before = {w: _invariants(db, w) for w in _related_wos(db, entity, obj)}

        changed: List[str] = []
        for f, raw in changes.items():
            new = _coerce(entity, cols[f], raw)
            if _ser(new) != before.get(f):
                setattr(obj, f, new)
                changed.append(f)
        if not changed:
            raise _bad("No value is different from what is stored.")
        db.flush()
        _check_references_and_uniques(db, cls, obj, changed)

        ctx = Ctx(db, actor)
        hook = HOOKS.get(entity)
        if hook is not None:
            hook(ctx, obj, before, changed)
        db.flush()

        if entity in RECOMPUTE_TABLES:
            from app.models.work_order import WorkOrder
            from app.services.oms_integration_service import OMSIntegrationService
            if wo_id is not None:
                ctx.touched_wos.add(wo_id)
            for wid in list(ctx.touched_wos):
                wo = db.query(WorkOrder).filter(WorkOrder.id == wid).with_for_update().first()
                if wo is not None:
                    OMSIntegrationService.recompute_work_order(db, wo)
                    ctx.note(f"{wo.wo_number}: stage balances and current stage recalculated")
            db.flush()

        for wid in {w for w in ctx.touched_wos if w is not None}:
            after = _invariants(db, wid)
            was = inv_before.get(wid, {})
            broken = [k for k, ok in after.items() if not ok and was.get(k, True)]
            if broken:
                raise _bad("This change would leave the data inconsistent, so nothing was saved: " + "; ".join(broken) + ".",
                           status.HTTP_409_CONFLICT)

        after_vals = _row_dict(obj)
        diff = {f: {"from": before.get(f), "to": after_vals.get(f)} for f in after_vals if before.get(f) != after_vals.get(f)}
        version_after = _version(after_vals)

        db.add(DataCorrection(entity=entity, record_id=str(record_id), actor_id=actor.id, actor_name=actor.full_name or actor.email,
                              reason=reason, changes=json.dumps(diff, default=str), cascades=json.dumps(ctx.notes),
                              version_before=expected_version, version_after=version_after))
        db.add(AuditLog(user_id=actor.id, user_name=actor.full_name or actor.email, action="SUPERADMIN_DATA_CORRECTION",
                        entity=entity, entity_id=str(record_id),
                        old_value=json.dumps({f: v["from"] for f, v in diff.items()}, default=str)[:900],
                        new_value=json.dumps({f: v["to"] for f, v in diff.items()}, default=str)[:900],
                        details=f"{reason} | adapted: {'; '.join(ctx.notes)[:600]}"))
        db.flush()

        if dry_run:
            db.rollback()
            return {"applied": False, "entity": entity, "id": str(record_id), "changes": diff, "cascades": ctx.notes}

        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except IntegrityError as e:
        db.rollback()
        raise _bad(f"The database refused this change: {str(e.orig).splitlines()[0][:200]}", status.HTTP_409_CONFLICT)
    except DBAPIError as e:
        db.rollback()
        raise _bad(f"The database could not apply this change: {str(e.orig).splitlines()[0][:200]}", status.HTTP_409_CONFLICT)
    except Exception:
        db.rollback()
        raise

    # Durability: read the committed state back from the database and compare.
    db.expire_all()
    saved = get_record(db, entity, str(record_id))
    for f, v in diff.items():
        if saved["values"].get(f) != v["to"]:
            raise HTTPException(status_code=500, detail=f"Committed value of {f} could not be confirmed; contact support.")
    return {"applied": True, "entity": entity, "id": str(record_id), "changes": diff, "cascades": ctx.notes,
            "values": saved["values"], "version": saved["version"]}


def _related_wos(db: Session, entity: str, obj) -> set:
    """Work orders whose data this edit can change, directly or through a follow-on change."""
    from app.models.dispatch import Dispatch
    out = set()
    w = _wo_of(obj)
    if w is not None:
        out.add(w)
    if entity in ("sales_invoices", "sales_invoice_lines"):
        from app.models.sales_invoice import SalesInvoiceLine
        inv_id = obj.id if entity == "sales_invoices" else obj.invoice_id
        out |= {l.work_order_id for l in db.query(SalesInvoiceLine).filter(SalesInvoiceLine.invoice_id == inv_id).all()}
        out |= {d.work_order_id for d in db.query(Dispatch).filter(Dispatch.sales_invoice_id == inv_id).all()}
    if entity in ("customer_invoices", "invoice_payments", "dispatches") and getattr(obj, "invoice_number", None):
        out |= {d.work_order_id for d in db.query(Dispatch).filter(Dispatch.invoice_number == obj.invoice_number).all()}
    return out
