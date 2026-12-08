"""Tax invoice generator, phase 1: draft -> issue (numbered, frozen) -> cancel. See docs/INVOICE_GENERATOR_ARCHITECTURE.md.

Nothing here moves stock or touches dispatch; phase 2 links an issued invoice to the dispatch.
"""
import uuid
from collections import defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Dict, List, Optional

from fastapi import HTTPException, status
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.audit import AuditLog
from app.models.customer_part_mapping import CustomerPartMapping
from app.models.master_data import POLine, POMaster
from app.models.order import Customer, Part
from app.models.packing import PackingRecord
from app.models.sales_invoice import (
    CANCELLED, DRAFT, ISSUED, CompanyProfile, InvoiceSeries, SalesInvoice, SalesInvoiceLine,
)
from app.models.user import User
from app.models.work_order import WorkOrder

TWO = Decimal("0.01")


def _d(v) -> Decimal:
    return Decimal(str(v if v is not None else 0))


def _q(v: Decimal) -> Decimal:
    return v.quantize(TWO, rounding=ROUND_HALF_UP)


def _bad(msg: str, code: int = status.HTTP_400_BAD_REQUEST) -> HTTPException:
    return HTTPException(status_code=code, detail=msg)


# ---------------------------------------------------------------- numbering
def financial_year_label(d: date) -> str:
    """Indian financial year, April to March: 2026-12-05 -> '26-27', 2027-02-01 -> '26-27'."""
    start = d.year if d.month >= 4 else d.year - 1
    return f"{start % 100:02d}-{(start + 1) % 100:02d}"


def next_invoice_number(db: Session, prefix: str, on: date) -> str:
    """Takes the next number of the (prefix, financial year) series. Call inside the issue transaction: the series row is
    locked until commit, so two users cannot receive the same number. The number is consumed with the issue, never before."""
    fy = financial_year_label(on)
    for _ in range(2):
        series = (db.query(InvoiceSeries).filter(InvoiceSeries.prefix == prefix, InvoiceSeries.fy_label == fy)
                  .with_for_update().first())
        if series is not None:
            break
        try:
            with db.begin_nested():
                db.add(InvoiceSeries(prefix=prefix, fy_label=fy, next_no=1, padding=4))
                db.flush()
        except IntegrityError:          # another request created it first: read it again
            pass
    if series is None:
        raise _bad("Could not open the invoice number series. Try again.", status.HTTP_409_CONFLICT)
    no = series.next_no
    series.next_no = no + 1
    return f"{prefix}/{fy}/{no:0{series.padding}d}"


# ---------------------------------------------------------------- tax
def compute_totals(lines: List[SalesInvoiceLine], seller_state: Optional[str], supply_state: Optional[str]) -> Dict:
    """Line amounts, tax split and round-off. Tax is worked per GST-rate group on the taxable value (the way the return
    is filed), so CGST and SGST are always equal and the invoice adds up exactly."""
    taxable = Decimal("0")
    groups: Dict[float, Decimal] = defaultdict(Decimal)
    for ln in lines:
        ln.amount = _q(_d(ln.qty) * _d(ln.rate))
        taxable += ln.amount
        groups[float(ln.gst_rate) if ln.gst_rate is not None else 0.0] += ln.amount

    if seller_state and supply_state:
        mode = "INTRA" if seller_state == supply_state else "INTER"
    else:
        mode = "NONE"

    cgst = sgst = igst = Decimal("0")
    for rate, base in groups.items():
        if mode == "INTRA":
            half = _q(base * _d(rate) / Decimal("200"))
            cgst += half
            sgst += half
        elif mode == "INTER":
            igst += _q(base * _d(rate) / Decimal("100"))
    exact = taxable + cgst + sgst + igst
    grand = exact.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return {"taxable": _q(taxable), "cgst": _q(cgst), "sgst": _q(sgst), "igst": _q(igst),
            "round_off": _q(grand - exact), "grand": _q(grand), "mode": mode}


_ONES = ["", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten", "Eleven", "Twelve",
         "Thirteen", "Fourteen", "Fifteen", "Sixteen", "Seventeen", "Eighteen", "Nineteen"]
_TENS = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]


def _below_thousand(n: int) -> str:
    out = []
    if n >= 100:
        out.append(_ONES[n // 100] + " Hundred")
        n %= 100
    if n >= 20:
        out.append(_TENS[n // 10] + (" " + _ONES[n % 10] if n % 10 else ""))
    elif n > 0:
        out.append(_ONES[n])
    return " ".join(out)


def amount_in_words(amount) -> str:
    """Indian numbering (lakh, crore): 662400 -> 'Rupees Six Lakh Sixty Two Thousand Four Hundred Only'."""
    amt = _q(_d(amount))
    rupees, paise = int(amt), int((amt - int(amt)) * 100)
    if rupees == 0 and paise == 0:
        return "Rupees Zero Only"
    parts = []
    for div, name in ((10_000_000, "Crore"), (100_000, "Lakh"), (1_000, "Thousand")):
        if rupees >= div:
            parts.append(_below_thousand(rupees // div) + " " + name)
            rupees %= div
    if rupees:
        parts.append(_below_thousand(rupees))
    words = "Rupees " + " ".join(parts) if parts else "Rupees Zero"
    if paise:
        words += " and " + _below_thousand(paise) + " Paise"
    return words + " Only"


# ---------------------------------------------------------------- helpers
def _company(db: Session) -> Optional[CompanyProfile]:
    return db.query(CompanyProfile).first()


def _audit(db: Session, user: Optional[User], action: str, inv: SalesInvoice, details: str) -> None:
    db.add(AuditLog(user_id=user.id if user else None, user_name=user.full_name if user else "System",
                    action=action, entity="SalesInvoice", entity_id=inv.invoice_number or str(inv.id), details=details))


def _open_invoiced_qty(db: Session, work_order_id, exclude_invoice_id=None) -> int:
    """Pieces already on DRAFT/ISSUED invoices that have not been dispatched yet."""
    q = (db.query(func.coalesce(func.sum(SalesInvoiceLine.qty), 0))
         .join(SalesInvoice, SalesInvoice.id == SalesInvoiceLine.invoice_id)
         .filter(SalesInvoiceLine.work_order_id == work_order_id,
                 SalesInvoice.status.in_([DRAFT, ISSUED]), SalesInvoiceLine.dispatched.is_(False)))
    if exclude_invoice_id is not None:
        q = q.filter(SalesInvoice.id != exclude_invoice_id)
    return int(q.scalar() or 0)


def _customer_part_no(db: Session, order) -> Optional[str]:
    if order is None:
        return None
    if order.customer_part_number:
        return order.customer_part_number
    if order.po_line is not None and getattr(order.po_line, "customer_part_number", None):
        return order.po_line.customer_part_number
    if order.customer_id and order.part_id:
        cpm = db.query(CustomerPartMapping).filter(CustomerPartMapping.customer_id == order.customer_id,
                                                   CustomerPartMapping.part_id == order.part_id).first()
        if cpm:
            return cpm.customer_part_number
    return None


def _po_rate(db: Session, order) -> float:
    if order is None:
        return 0.0
    if order.po_line is not None and order.po_line.unit_price:
        return float(order.po_line.unit_price)
    if order.customer_id and order.part_id:
        pol = (db.query(POLine).join(POMaster).filter(POMaster.customer_id == order.customer_id, POLine.part_id == order.part_id)
               .order_by(POLine.created_at.desc()).first())
        if pol and pol.unit_price:
            return float(pol.unit_price)
    return 0.0


def _po_matched(order) -> bool:
    return not (order is not None and (order.source_type or "po") == "schedule" and order.po_line_id is None)


def _refresh_line_tax(db: Session, inv: SalesInvoice) -> None:
    """Draft lines pick up HSN/GST edited on the part master since the draft was made."""
    for l in inv.lines:
        wo = db.query(WorkOrder).filter(WorkOrder.id == l.work_order_id).first()
        part = wo.order.part if wo and wo.order else None
        if part is not None:
            l.hsn_code, l.gst_rate = part.hsn_code, part.gst_rate


def _line_po(inv: SalesInvoice, line: SalesInvoiceLine) -> Optional[str]:
    """Customer PO of the OAR the line's work order belongs to (so every line says which PO, OAR and WO it is for)."""
    from sqlalchemy.orm import object_session
    db = object_session(inv)
    if db is None:
        return None
    wo = db.query(WorkOrder).filter(WorkOrder.id == line.work_order_id).first()
    return wo.order.customer_po if wo is not None and wo.order is not None else None


def _by_code_or_id(db: Session, model, code_col, key: str):
    """Masters are addressed by their code (CUST-1, BRZ-SLV-400) or their id."""
    row = db.query(model).filter(code_col == key).first()
    if row is None:
        try:
            row = db.query(model).filter(model.id == uuid.UUID(str(key))).first()
        except ValueError:
            row = None
    return row


def _issues(inv: SalesInvoice) -> List[str]:
    """Everything that stops Issue. Shown on the review step so nothing is guessed."""
    out: List[str] = []
    if not inv.seller_name:
        out.append("Company profile is not set (Accounts > Invoice settings).")
    elif not inv.seller_gstin:
        out.append("Company GSTIN is missing.")
    if not inv.seller_state_code:
        out.append("Company state code is missing.")
    if not inv.bill_to_gstin:
        out.append(f"Customer '{inv.bill_to_name}' has no GSTIN.")
    if not inv.place_of_supply:
        out.append(f"Place of supply is not set: add the state code to customer '{inv.bill_to_name}' or type it on the invoice.")
    if not inv.lines:
        out.append("The invoice has no lines.")
    for ln in inv.lines:
        tag = f"{ln.wo_number or 'line ' + str(ln.line_no)}"
        if not ln.rate or _d(ln.rate) <= 0:
            out.append(f"{tag}: no rate. Set the price on the PO.")
        if not ln.hsn_code:
            out.append(f"{tag}: part {ln.part_number} has no HSN code.")
        if ln.gst_rate is None:
            out.append(f"{tag}: part {ln.part_number} has no GST rate.")
    return out


def _snapshot_parties(db: Session, inv: SalesInvoice, customer: Customer, place_of_supply: Optional[str]) -> None:
    co = _company(db)
    inv.seller_name = co.legal_name if co else None
    inv.seller_gstin = co.gstin if co else None
    inv.seller_address = co.address if co else None
    inv.seller_state_code = co.state_code if co else None
    inv.bill_to_name = customer.name
    inv.bill_to_gstin = customer.gst
    inv.bill_to_address = customer.address
    if not inv.ship_to_address:
        inv.ship_to_address = customer.address
    inv.place_of_supply = (place_of_supply or inv.place_of_supply or customer.state_code or None)


def _build_lines(db: Session, inv: SalesInvoice, items, customer_id=None):
    """Validates the picked WOs/qty and returns new line objects plus the customer they belong to."""
    lines: List[SalesInvoiceLine] = []
    customer = None
    seen = set()
    for no, item in enumerate(items, start=1):
        wo = db.query(WorkOrder).filter(WorkOrder.id == item.work_order_id).first()
        if wo is None:
            raise _bad(f"Work order {item.work_order_id} not found.", status.HTTP_404_NOT_FOUND)
        if wo.id in seen:
            raise _bad(f"{wo.wo_number} is on the invoice twice. Use one line per work order.")
        seen.add(wo.id)
        order = wo.order
        if order is None:
            raise _bad(f"{wo.wo_number} has no order, so it cannot be invoiced.")
        if not _po_matched(order):
            raise _bad(f"{wo.wo_number}: OAR '{order.oar_number}' is schedule-based and not matched to a customer PO yet. Match the PO first.")
        cust = order.customer
        if customer is None:
            customer = cust
        elif cust.id != customer.id:
            raise _bad("One invoice can only cover one customer. Remove the work orders of other customers.")
        pr = db.query(PackingRecord).filter(PackingRecord.work_order_id == wo.id).first()
        ready = int(pr.ready_for_dispatch_qty or 0) if pr else 0
        available = ready - _open_invoiced_qty(db, wo.id, exclude_invoice_id=inv.id)
        if item.qty > available:
            raise _bad(f"{wo.wo_number}: only {max(available, 0)} pcs are free to invoice (ready {ready}, already on other invoices {ready - available}).")
        part = order.part
        rate = item.rate if item.rate is not None else _po_rate(db, order)
        lines.append(SalesInvoiceLine(
            line_no=no, work_order_id=wo.id, wo_number=wo.wo_number, oar_number=order.oar_number,
            part_number=part.part_number if part else None, customer_part_number=_customer_part_no(db, order),
            description=(part.description if part else None), hsn_code=(part.hsn_code if part else None),
            qty=item.qty, unit="NOS", rate=_d(rate), gst_rate=(part.gst_rate if part else None)))
    if customer_id is not None and customer is not None and customer.id != customer_id:
        raise _bad("The work orders belong to a different customer than the invoice.")
    return lines, customer


def _recompute(db: Session, inv: SalesInvoice) -> None:
    t = compute_totals(inv.lines, inv.seller_state_code, inv.place_of_supply)
    inv.taxable_total, inv.cgst_total, inv.sgst_total, inv.igst_total = t["taxable"], t["cgst"], t["sgst"], t["igst"]
    inv.round_off, inv.grand_total, inv.tax_mode = t["round_off"], t["grand"], t["mode"]


def _apply_header(inv: SalesInvoice, p) -> None:
    for f in ("ship_to_address", "transporter", "vehicle_number", "eway_bill_no", "remarks", "invoice_date"):
        v = getattr(p, f, None)
        if v is not None:
            setattr(inv, f, v.strip() if isinstance(v, str) else v)


class SalesInvoiceService:
    # ------------------------------------------------------------ read models
    @staticmethod
    def eligible_wos(db: Session, customer_id: Optional[str] = None) -> List[Dict]:
        out = []
        for pr in db.query(PackingRecord).join(WorkOrder).filter(PackingRecord.ready_for_dispatch_qty > 0).all():
            wo = pr.work_order
            order = wo.order if wo else None
            if order is None or (customer_id and str(order.customer_id) != str(customer_id)):
                continue
            invoiced = _open_invoiced_qty(db, wo.id)
            ready = int(pr.ready_for_dispatch_qty or 0)
            matched = _po_matched(order)
            out.append({
                "work_order_id": str(wo.id), "wo_number": wo.wo_number, "oar_number": order.oar_number,
                "customer_id": str(order.customer_id), "customer_code": order.customer.customer_code if order.customer else None,
                "customer_po": order.customer_po, "part_number": order.part.part_number if order.part else None,
                "customer_part_number": _customer_part_no(db, order), "ready_qty": ready,
                "already_invoiced_qty": invoiced, "available_qty": max(ready - invoiced, 0),
                "unit_price": _po_rate(db, order), "po_matched": matched,
                "blocked_reason": None if matched else "Schedule-based OAR: match the customer PO in PO Matching first.",
            })
        return out

    @staticmethod
    def issued_for_wo(db: Session, wo_number: str) -> List[Dict]:
        """Issued invoices with a not-yet-dispatched line for this work order (what the Dispatch dialog offers)."""
        rows = (db.query(SalesInvoice, SalesInvoiceLine).join(SalesInvoiceLine, SalesInvoiceLine.invoice_id == SalesInvoice.id)
                .filter(SalesInvoice.status == ISSUED, SalesInvoiceLine.wo_number == wo_number.strip(),
                        SalesInvoiceLine.dispatched.is_(False)).order_by(SalesInvoice.issued_at).all())
        return [{"id": str(i.id), "invoice_number": i.invoice_number, "invoice_date": i.invoice_date, "qty": l.qty,
                 "rate": float(l.rate or 0), "grand_total": float(i.grand_total or 0)} for i, l in rows]

    @staticmethod
    def serialize(inv: SalesInvoice) -> Dict:
        return {
            "id": str(inv.id), "invoice_number": inv.invoice_number, "status": inv.status, "invoice_date": inv.invoice_date,
            "customer_id": str(inv.customer_id), "customer_code": inv.customer.customer_code if inv.customer else None,
            "seller_name": inv.seller_name, "seller_gstin": inv.seller_gstin, "seller_address": inv.seller_address,
            "seller_state_code": inv.seller_state_code, "bill_to_name": inv.bill_to_name, "bill_to_gstin": inv.bill_to_gstin,
            "bill_to_address": inv.bill_to_address, "ship_to_address": inv.ship_to_address, "place_of_supply": inv.place_of_supply,
            "customer_po": inv.customer_po, "transporter": inv.transporter, "vehicle_number": inv.vehicle_number,
            "eway_bill_no": inv.eway_bill_no, "remarks": inv.remarks,
            "taxable_total": float(inv.taxable_total or 0), "cgst_total": float(inv.cgst_total or 0),
            "sgst_total": float(inv.sgst_total or 0), "igst_total": float(inv.igst_total or 0),
            "round_off": float(inv.round_off or 0), "grand_total": float(inv.grand_total or 0),
            "amount_in_words": amount_in_words(inv.grand_total or 0), "tax_mode": inv.tax_mode,
            "lines": [{"line_no": l.line_no, "work_order_id": str(l.work_order_id), "wo_number": l.wo_number,
                       "oar_number": l.oar_number, "customer_po": _line_po(inv, l), "part_number": l.part_number, "customer_part_number": l.customer_part_number,
                       "description": l.description, "hsn_code": l.hsn_code, "qty": l.qty, "unit": l.unit,
                       "rate": float(l.rate or 0), "amount": float(l.amount or 0), "gst_rate": l.gst_rate} for l in inv.lines],
            "issues": _issues(inv) if inv.status == DRAFT else [],
            "issued_by_name": inv.issued_by_name, "issued_at": inv.issued_at, "cancelled_at": inv.cancelled_at,
            "cancel_reason": inv.cancel_reason,
        }

    @staticmethod
    def get(db: Session, invoice_id: str) -> SalesInvoice:
        inv = db.query(SalesInvoice).filter(SalesInvoice.id == invoice_id).first()
        if inv is None:
            raise _bad("Invoice not found.", status.HTTP_404_NOT_FOUND)
        return inv

    @staticmethod
    def refresh_draft(db: Session, inv: SalesInvoice) -> SalesInvoice:
        """A draft shows the CURRENT company profile, customer details and part HSN/GST. Without this the draft keeps
        the (often empty) values it was created with and the screen/PDF stay blank after the masters are filled in.
        Issued and cancelled invoices are never touched: they are the snapshot taken at issue."""
        if inv.status != DRAFT:
            return inv
        _snapshot_parties(db, inv, inv.customer, None)
        _refresh_line_tax(db, inv)
        _recompute(db, inv)
        db.commit()
        db.refresh(inv)
        return inv

    @staticmethod
    def pdf_extras(db: Session) -> Dict:
        co = _company(db)
        return {"seller_pan": co.pan if co else None, "bank_details": co.bank_details if co else None,
                "terms": co.terms if co else None}

    @staticmethod
    def list_invoices(db: Session, status_filter: Optional[str] = None, customer_id: Optional[str] = None) -> List[Dict]:
        q = db.query(SalesInvoice)
        if status_filter:
            q = q.filter(SalesInvoice.status == status_filter.upper())
        if customer_id:
            q = q.filter(SalesInvoice.customer_id == customer_id)
        rows = q.order_by(SalesInvoice.created_at.desc()).limit(500).all()
        return [{"id": str(i.id), "invoice_number": i.invoice_number, "status": i.status, "invoice_date": i.invoice_date,
                 "customer_code": i.customer.customer_code if i.customer else None, "bill_to_name": i.bill_to_name,
                 "lines_count": len(i.lines), "grand_total": float(i.grand_total or 0)} for i in rows]

    # ------------------------------------------------------------ write
    @staticmethod
    def create_draft(db: Session, payload, user: Optional[User]) -> SalesInvoice:
        inv = SalesInvoice(status=DRAFT, customer_id=None, created_by=user.id if user else None)
        lines, customer = _build_lines(db, inv, payload.lines)
        inv.customer_id = customer.id
        inv.customer = customer
        _apply_header(inv, payload)
        _snapshot_parties(db, inv, customer, payload.place_of_supply)
        pos = sorted({w.order.customer_po for w in (db.query(WorkOrder).filter(WorkOrder.id == l.work_order_id).first() for l in lines) if w and w.order and w.order.customer_po})
        inv.customer_po = ", ".join(pos) or None
        for l in lines:
            inv.lines.append(l)
        _recompute(db, inv)
        db.add(inv)
        db.flush()
        _audit(db, user, "INVOICE_DRAFT_CREATED", inv, f"customer={customer.customer_code}, lines={len(lines)}, total={inv.grand_total}")
        db.commit()
        db.refresh(inv)
        return inv

    @staticmethod
    def update_draft(db: Session, invoice_id: str, payload, user: Optional[User]) -> SalesInvoice:
        inv = SalesInvoiceService.get(db, invoice_id)
        if inv.status != DRAFT:
            raise _bad(f"Invoice is {inv.status} and can no longer be edited. Cancel it and raise a new one.", status.HTTP_409_CONFLICT)
        _apply_header(inv, payload)
        if payload.lines is not None:
            lines, customer = _build_lines(db, inv, payload.lines, customer_id=inv.customer_id)
            inv.lines.clear()
            db.flush()
            for l in lines:
                inv.lines.append(l)
        _snapshot_parties(db, inv, inv.customer, payload.place_of_supply)
        _refresh_line_tax(db, inv)
        _recompute(db, inv)
        _audit(db, user, "INVOICE_DRAFT_UPDATED", inv, f"lines={len(inv.lines)}, total={inv.grand_total}")
        db.commit()
        db.refresh(inv)
        return inv

    @staticmethod
    def delete_draft(db: Session, invoice_id: str, user: Optional[User]) -> None:
        inv = SalesInvoiceService.get(db, invoice_id)
        if inv.status != DRAFT:
            raise _bad("Only a draft can be deleted. An issued invoice is cancelled instead.", status.HTTP_409_CONFLICT)
        _audit(db, user, "INVOICE_DRAFT_DELETED", inv, f"lines={len(inv.lines)}")
        db.delete(inv)
        db.commit()

    @staticmethod
    def issue(db: Session, invoice_id: str, user: Optional[User]) -> SalesInvoice:
        inv = db.query(SalesInvoice).filter(SalesInvoice.id == invoice_id).with_for_update().first()
        if inv is None:
            raise _bad("Invoice not found.", status.HTTP_404_NOT_FOUND)
        if inv.status == ISSUED:
            return inv                                   # double click / retry: same invoice, same number
        if inv.status != DRAFT:
            raise _bad(f"Invoice is {inv.status} and cannot be issued.", status.HTTP_409_CONFLICT)
        # Pick up master edits made since the draft, then re-check the quantities.
        _snapshot_parties(db, inv, inv.customer, None)
        _refresh_line_tax(db, inv)
        for l in inv.lines:
            pr = db.query(PackingRecord).filter(PackingRecord.work_order_id == l.work_order_id).first()
            ready = int(pr.ready_for_dispatch_qty or 0) if pr else 0
            if l.qty > ready - _open_invoiced_qty(db, l.work_order_id, exclude_invoice_id=inv.id):
                raise _bad(f"{l.wo_number}: the quantity ready for dispatch changed. Edit the draft.", status.HTTP_409_CONFLICT)
        _recompute(db, inv)
        problems = _issues(inv)
        if problems:
            raise _bad("Cannot issue yet: " + " | ".join(problems))
        on = inv.invoice_date or date.today()
        co = _company(db)
        inv.invoice_number = next_invoice_number(db, co.series_prefix or "VSPL", on)
        inv.invoice_date = on
        inv.status = ISSUED
        inv.issued_by = user.id if user else None
        inv.issued_by_name = user.full_name if user else "System"
        inv.issued_at = datetime.now(timezone.utc)
        _audit(db, user, "INVOICE_ISSUED", inv, f"customer={inv.bill_to_name}, lines={len(inv.lines)}, total={inv.grand_total}")
        db.commit()
        db.refresh(inv)
        return inv

    @staticmethod
    def cancel(db: Session, invoice_id: str, reason: str, user: Optional[User]) -> SalesInvoice:
        inv = db.query(SalesInvoice).filter(SalesInvoice.id == invoice_id).with_for_update().first()
        if inv is None:
            raise _bad("Invoice not found.", status.HTTP_404_NOT_FOUND)
        if inv.status != ISSUED:
            raise _bad("Only an issued invoice can be cancelled (a draft can be deleted).", status.HTTP_409_CONFLICT)
        if any(l.dispatched for l in inv.lines):
            raise _bad("Part of this invoice is already dispatched, so it cannot be cancelled.", status.HTTP_409_CONFLICT)
        inv.status = CANCELLED
        inv.cancelled_at = datetime.now(timezone.utc)
        inv.cancelled_by_name = user.full_name if user else "System"
        inv.cancel_reason = reason.strip()
        _audit(db, user, "INVOICE_CANCELLED", inv, f"reason={inv.cancel_reason}")
        db.commit()
        db.refresh(inv)
        return inv

    # ------------------------------------------------------------ company profile
    @staticmethod
    def get_company(db: Session) -> Optional[CompanyProfile]:
        return _company(db)

    @staticmethod
    def save_company(db: Session, payload, user: Optional[User]) -> CompanyProfile:
        co = _company(db)
        if co is None:
            co = CompanyProfile(legal_name=payload.legal_name)
            db.add(co)
        for f, v in payload.model_dump().items():
            setattr(co, f, v.strip() if isinstance(v, str) else v)
        db.add(AuditLog(user_id=user.id if user else None, user_name=user.full_name if user else "System",
                        action="INVOICE_COMPANY_PROFILE_SAVED", entity="CompanyProfile", entity_id=co.legal_name, details="Invoice settings saved"))
        db.commit()
        db.refresh(co)
        return co

    # ------------------------------------------------------------ tax details on the masters
    @staticmethod
    def set_customer_tax(db: Session, customer_id: str, payload, user: Optional[User]) -> Dict:
        c = _by_code_or_id(db, Customer, Customer.customer_code, customer_id)
        if c is None:
            raise _bad("Customer not found.", status.HTTP_404_NOT_FOUND)
        changes = []
        if payload.gst is not None:
            c.gst = payload.gst.strip().upper() or None
            changes.append(f"GSTIN={c.gst}")
        if payload.state_code is not None:
            c.state_code = payload.state_code.strip() or None
            changes.append(f"state={c.state_code}")
        db.add(AuditLog(user_id=user.id if user else None, user_name=user.full_name if user else "System",
                        action="CUSTOMER_TAX_UPDATED", entity="Customer", entity_id=c.customer_code, details="; ".join(changes)))
        db.commit()
        return {"id": str(c.id), "code": c.customer_code, "name": c.name, "gst": c.gst, "state_code": c.state_code}

    @staticmethod
    def set_part_tax(db: Session, part_id: str, payload, user: Optional[User]) -> Dict:
        p = _by_code_or_id(db, Part, Part.part_number, part_id)
        if p is None:
            raise _bad("Part not found.", status.HTTP_404_NOT_FOUND)
        changes = []
        if payload.hsn_code is not None:
            p.hsn_code = payload.hsn_code.strip() or None
            changes.append(f"HSN={p.hsn_code}")
        if payload.gst_rate is not None:
            p.gst_rate = payload.gst_rate
            changes.append(f"GST={p.gst_rate}")
        db.add(AuditLog(user_id=user.id if user else None, user_name=user.full_name if user else "System",
                        action="PART_TAX_UPDATED", entity="Part", entity_id=p.part_number, details="; ".join(changes)))
        db.commit()
        return {"id": str(p.id), "code": p.part_number, "name": p.description, "hsn_code": p.hsn_code, "gst_rate": p.gst_rate}


# ---------------------------------------------------------------- dispatch link (phase 2)
def resolve_for_dispatch(db: Session, sales_invoice_id: str, wo: WorkOrder, qty: int):
    """The issued invoice line a dispatch of `qty` pieces of `wo` is made under. The dispatch must match the invoice
    line exactly: an invoice is a legal document for a quantity, so a different quantity needs a new invoice."""
    inv = db.query(SalesInvoice).filter(SalesInvoice.id == sales_invoice_id).with_for_update().first()
    if inv is None:
        raise _bad("Invoice not found.", status.HTTP_404_NOT_FOUND)
    if inv.status != ISSUED:
        raise _bad(f"Invoice {inv.invoice_number or '(draft)'} is {inv.status}. Only an issued invoice can be dispatched against.", status.HTTP_409_CONFLICT)
    line = next((l for l in inv.lines if l.work_order_id == wo.id), None)
    if line is None:
        raise _bad(f"Invoice {inv.invoice_number} does not cover work order {wo.wo_number}.", status.HTTP_409_CONFLICT)
    if line.dispatched:
        raise _bad(f"{wo.wo_number} on invoice {inv.invoice_number} is already dispatched.", status.HTTP_409_CONFLICT)
    if qty != line.qty:
        raise _bad(f"Invoice {inv.invoice_number} is for {line.qty} pcs of {wo.wo_number}; dispatch exactly that quantity "
                   f"(a different quantity needs a new invoice).", status.HTTP_400_BAD_REQUEST)
    return inv, line


def mark_line_dispatched(db: Session, inv: SalesInvoice, line: SalesInvoiceLine) -> None:
    """Called inside the dispatch transaction: the line is shipped, and Accounts sees the invoice with its full total."""
    from app.models.accounts import CustomerInvoice
    line.dispatched = True
    row = db.query(CustomerInvoice).filter(CustomerInvoice.invoice_number == inv.invoice_number).first()
    if row is None:
        db.add(CustomerInvoice(invoice_number=inv.invoice_number, amount=inv.grand_total, invoice_date=inv.invoice_date))
    elif row.amount is None:
        row.amount = inv.grand_total
