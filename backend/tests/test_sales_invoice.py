"""Invoice generator phase 1: numbering, GST split, draft -> issue -> cancel, quantity cap, immutability, PDF."""
from datetime import date

import pytest
from fastapi import HTTPException

from tests.test_setup_planning import env, mkwo  # noqa: F401
from app.models.audit import AuditLog
from app.models.master_data import POLine, POMaster
from app.models.packing import PackingRecord
from app.models.sales_invoice import CompanyProfile, SalesInvoice
from app.schemas.sales_invoice import CompanyProfileIn, InvoiceDraftCreate, InvoiceDraftUpdate, InvoiceLineIn
from app.services import sales_invoice_service as svc
from app.services.invoice_pdf_service import render_invoice_pdf

S = svc.SalesInvoiceService


def _setup(env, state="29", gstin="29AAAAA0000A1Z5"):
    """Company + customer + part tax details, as Accounts/Sales would have entered them."""
    env.db.add(CompanyProfile(legal_name="Vijay Spheroidals", gstin="29BBBBB1111B1Z6", address="Plant 1", state_code="29",
                              series_prefix="VSPL"))
    env.cust.gst, env.cust.state_code, env.cust.address = gstin, state, "Customer address"
    env.part.hsn_code, env.part.gst_rate = "7325", 18.0
    env.db.commit()


def _ready(env, qty=100, price=50.0, number=None):
    """A work order with `qty` packed pieces ready for dispatch and a priced PO line."""
    wo = mkwo(env, number=number, qty=qty)
    pol = POLine(po_id=_po(env, wo).id, part_id=env.part.id, po_qty=qty, unit_price=price, line_total=qty * price)
    env.db.add(pol)
    env.db.flush()
    wo.order.po_line_id = pol.id
    env.db.add(PackingRecord(work_order_id=wo.id, packed_qty=qty, ready_for_dispatch_qty=qty, pending_qty=0))
    env.db.commit()
    return wo


def _po(env, wo):
    po = POMaster(po_number=wo.order.customer_po, customer_id=env.cust.id)
    env.db.add(po)
    env.db.flush()
    return po


def _draft(env, wo, qty=10, **kw):
    return S.create_draft(env.db, InvoiceDraftCreate(lines=[InvoiceLineIn(work_order_id=str(wo.id), qty=qty)], **kw), env.admin)


def _code(fn):
    with pytest.raises(HTTPException) as ei:
        fn()
    return ei.value.status_code, str(ei.value.detail)


def test_financial_year_and_amount_in_words():
    assert svc.financial_year_label(date(2026, 4, 1)) == "26-27"
    assert svc.financial_year_label(date(2027, 3, 31)) == "26-27"
    assert svc.financial_year_label(date(2027, 4, 1)) == "27-28"
    assert svc.amount_in_words(662400) == "Rupees Six Lakh Sixty Two Thousand Four Hundred Only"
    assert svc.amount_in_words(10_000_001.5) == "Rupees One Crore One and Fifty Paise Only"
    assert svc.amount_in_words(0) == "Rupees Zero Only"


def test_tax_split_intra_inter_and_roundoff(env):
    _setup(env)
    wo = _ready(env, qty=100, price=33.33)
    inv = _draft(env, wo, qty=7)                     # 7 x 33.33 = 233.31, same state -> CGST + SGST
    assert inv.tax_mode == "INTRA"
    assert float(inv.taxable_total) == 233.31
    assert float(inv.cgst_total) == float(inv.sgst_total) == 21.0           # 233.31 * 9% = 20.9979
    assert float(inv.igst_total) == 0
    assert float(inv.grand_total) == 275.0 and float(inv.round_off) == -0.31      # 233.31 + 42.00 = 275.31
    inv2 = S.update_draft(env.db, str(inv.id), InvoiceDraftUpdate(place_of_supply="27"), env.admin)
    assert inv2.tax_mode == "INTER" and float(inv2.igst_total) == 42.0 and float(inv2.grand_total) == 275.0 and float(inv2.cgst_total) == 0   # 233.31 * 18% = 41.9958


def test_issue_is_blocked_until_masters_are_complete(env):
    env.db.add(CompanyProfile(legal_name="Vijay Spheroidals", gstin="29BBBBB1111B1Z6", state_code="29"))
    env.db.commit()
    wo = _ready(env)
    inv = _draft(env, wo)
    out = S.serialize(inv)
    assert any("HSN" in i for i in out["issues"]) and any("GST rate" in i for i in out["issues"])
    assert any("GSTIN" in i for i in out["issues"]) and any("Place of supply" in i for i in out["issues"])
    code, detail = _code(lambda: S.issue(env.db, str(inv.id), env.admin))
    assert code == 400 and "Cannot issue yet" in detail
    assert inv.invoice_number is None
    _setup(env)                                                       # master data completed -> the draft picks it up at issue
    env.db.query(CompanyProfile).filter(CompanyProfile.legal_name == "Vijay Spheroidals").delete()
    env.db.add(CompanyProfile(legal_name="Vijay Spheroidals", gstin="29BBBBB1111B1Z6", state_code="29", series_prefix="VSPL"))
    env.db.commit()
    issued = S.issue(env.db, str(inv.id), env.admin)
    assert issued.status == "ISSUED" and issued.invoice_number.startswith("VSPL/") and issued.invoice_number.endswith("/0001")


def test_numbers_are_sequential_idempotent_and_never_reused(env):
    _setup(env)
    wo = _ready(env, qty=100)
    a = S.issue(env.db, str(_draft(env, wo, 10).id), env.admin)
    again = S.issue(env.db, str(a.id), env.admin)                   # double click
    assert again.invoice_number == a.invoice_number
    b = S.issue(env.db, str(_draft(env, wo, 10).id), env.admin)
    assert a.invoice_number.endswith("/0001") and b.invoice_number.endswith("/0002")
    S.cancel(env.db, str(b.id), "wrong rate", env.admin)
    c = S.issue(env.db, str(_draft(env, wo, 10).id), env.admin)
    assert c.invoice_number.endswith("/0003")                       # the cancelled number stays in the register
    assert env.db.query(SalesInvoice).filter(SalesInvoice.status == "CANCELLED").one().invoice_number == b.invoice_number


def test_quantity_cap_covers_other_invoices_and_cancel_frees_it(env):
    _setup(env)
    wo = _ready(env, qty=100)
    first = _draft(env, wo, 70)
    code, detail = _code(lambda: _draft(env, wo, 40))
    assert code == 400 and "only 30 pcs are free" in detail
    second = _draft(env, wo, 30)                                    # exactly the rest
    assert [e["available_qty"] for e in S.eligible_wos(env.db)] == [0]
    S.delete_draft(env.db, str(first.id), env.admin)
    assert [e["available_qty"] for e in S.eligible_wos(env.db)] == [70]
    assert second.status == "DRAFT"


def test_unmatched_schedule_oar_and_mixed_customers_are_refused(env):
    from app.models.order import Customer
    _setup(env)
    sched = _ready(env, number="WO-S1")
    sched.order.source_type, sched.order.po_line_id = "schedule", None
    env.db.commit()
    code, detail = _code(lambda: _draft(env, sched))
    assert code == 400 and "not matched to a customer PO" in detail
    assert S.eligible_wos(env.db)[0]["po_matched"] is False

    other = Customer(name="Other", customer_code="C2")
    env.db.add(other)
    env.db.commit()
    w1, w2 = _ready(env, number="WO-A"), _ready(env, number="WO-B")
    w2.order.customer_id = other.id
    env.db.commit()
    code, detail = _code(lambda: S.create_draft(env.db, InvoiceDraftCreate(lines=[
        InvoiceLineIn(work_order_id=str(w1.id), qty=1), InvoiceLineIn(work_order_id=str(w2.id), qty=1)]), env.admin))
    assert code == 400 and "only cover one customer" in detail


def test_issued_invoice_is_frozen_and_cancel_rules(env):
    _setup(env)
    wo = _ready(env, qty=100, price=50.0)
    inv = S.issue(env.db, str(_draft(env, wo, 10).id), env.admin)
    total = float(inv.grand_total)
    code, _ = _code(lambda: S.update_draft(env.db, str(inv.id), InvoiceDraftUpdate(remarks="x"), env.admin))
    assert code == 409
    code, _ = _code(lambda: S.delete_draft(env.db, str(inv.id), env.admin))
    assert code == 409
    env.part.gst_rate = 5.0                                         # later master edit must not touch the issued invoice
    env.cust.name = "Renamed"
    env.db.commit()
    env.db.refresh(inv)
    assert float(inv.grand_total) == total and inv.bill_to_name == "Cust" and inv.lines[0].gst_rate == 18.0

    inv.lines[0].dispatched = True                                  # phase 2 sets this
    env.db.commit()
    code, detail = _code(lambda: S.cancel(env.db, str(inv.id), "oops", env.admin))
    assert code == 409 and "already dispatched" in detail
    inv.lines[0].dispatched = False
    env.db.commit()
    done = S.cancel(env.db, str(inv.id), "wrong customer PO", env.admin)
    assert done.status == "CANCELLED" and done.cancel_reason == "wrong customer PO"
    actions = [a.action for a in env.db.query(AuditLog).filter(AuditLog.entity == "SalesInvoice").all()]
    assert {"INVOICE_DRAFT_CREATED", "INVOICE_ISSUED", "INVOICE_CANCELLED"} <= set(actions)


def test_pdf_renders_for_draft_and_issued(env):
    _setup(env)
    wo = _ready(env, qty=100, price=1800.0)
    draft = _draft(env, wo, 20)
    pdf = render_invoice_pdf(S.serialize(draft))
    assert pdf.startswith(b"%PDF") and len(pdf) > 1500
    issued = S.issue(env.db, str(draft.id), env.admin)
    data = S.serialize(issued)
    assert data["amount_in_words"].startswith("Rupees") and data["grand_total"] == 42480.0     # 36,000 + 18% GST
    assert render_invoice_pdf(data).startswith(b"%PDF")


def test_company_profile_save_and_prefix(env):
    S.save_company(env.db, CompanyProfileIn(legal_name="VSPL", gstin="29X", state_code="29", series_prefix="VSP"), env.admin)
    env.cust.gst, env.cust.state_code = "29G", "29"
    env.part.hsn_code, env.part.gst_rate = "7325", 18.0
    env.db.commit()
    wo = _ready(env)
    issued = S.issue(env.db, str(_draft(env, wo, 5).id), env.admin)
    assert issued.invoice_number.startswith("VSP/")


def test_tax_details_can_be_set_on_customer_and_part(env):
    from app.schemas.sales_invoice import CustomerTaxIn, PartTaxIn
    c = S.set_customer_tax(env.db, str(env.cust.id), CustomerTaxIn(gst="29aaaaa0000a1z5", state_code="29"), env.admin)
    p = S.set_part_tax(env.db, str(env.part.id), PartTaxIn(hsn_code="7325", gst_rate=18), env.admin)
    assert c["gst"] == "29AAAAA0000A1Z5" and c["state_code"] == "29" and p["hsn_code"] == "7325" and p["gst_rate"] == 18


# ------------------------------------------------------------------ phase 2: dispatch against an issued invoice
def _dispatch_ready(env, qty=100, price=50.0, number=None):
    wo = mkwo(env, number=number, qty=qty, stages=["FI", "PACKING"])
    pol = POLine(po_id=_po(env, wo).id, part_id=env.part.id, po_qty=qty, unit_price=price, line_total=qty * price)
    env.db.add(pol)
    env.db.flush()
    wo.order.po_line_id = pol.id
    env.db.add(PackingRecord(work_order_id=wo.id, packed_qty=qty, ready_for_dispatch_qty=qty, pending_qty=0))
    env.db.commit()
    return wo


def _dispatch(env, wo, qty, **kw):
    from app.schemas.dispatch import DispatchRequest
    from app.services.dispatch_service import DispatchService
    return DispatchService.execute_dispatch(env.db, DispatchRequest(wo_number=wo.wo_number, dispatched_quantity=qty, **kw), env.admin)


def test_dispatch_against_issued_invoice_uses_its_number_rate_and_marks_the_line(env):
    from app.models.accounts import CustomerInvoice
    from app.models.dispatch import Dispatch
    _setup(env)
    wo = _dispatch_ready(env, qty=100, price=50.0)
    inv = S.issue(env.db, str(S.create_draft(env.db, InvoiceDraftCreate(lines=[InvoiceLineIn(work_order_id=str(wo.id), qty=40, rate=60.0)]), env.admin).id), env.admin)
    res = _dispatch(env, wo, 40, sales_invoice_id=str(inv.id))
    assert res.invoice_number == inv.invoice_number and res.unit_price == 60.0 and res.total_invoice_value == 2400.0
    d = env.db.query(Dispatch).one()
    assert d.sales_invoice_id == inv.id and d.invoice_number == inv.invoice_number
    env.db.refresh(inv)
    assert inv.lines[0].dispatched is True
    assert float(env.db.query(CustomerInvoice).one().amount) == float(inv.grand_total) == 2832.0       # 2,400 + 18% GST
    assert env.db.query(PackingRecord).one().ready_for_dispatch_qty == 60


def test_dispatch_against_invoice_is_checked(env):
    _setup(env)
    wo = _dispatch_ready(env, qty=100, number="WO-D1")
    other = _dispatch_ready(env, qty=100, number="WO-D2")
    draft = S.create_draft(env.db, InvoiceDraftCreate(lines=[InvoiceLineIn(work_order_id=str(wo.id), qty=40)]), env.admin)
    code, detail = _code(lambda: _dispatch(env, wo, 40, sales_invoice_id=str(draft.id)))
    assert code == 409 and "Only an issued invoice" in detail
    inv = S.issue(env.db, str(draft.id), env.admin)
    code, detail = _code(lambda: _dispatch(env, wo, 30, sales_invoice_id=str(inv.id)))
    assert code == 400 and "dispatch exactly that quantity" in detail
    code, detail = _code(lambda: _dispatch(env, other, 40, sales_invoice_id=str(inv.id)))
    assert code == 409 and "does not cover" in detail
    _dispatch(env, wo, 40, sales_invoice_id=str(inv.id))
    code, detail = _code(lambda: _dispatch(env, wo, 40, sales_invoice_id=str(inv.id)))
    assert code == 409 and "already dispatched" in detail
    S.cancel  # an invoice with a dispatched line can no longer be cancelled (covered above)
    code, _ = _code(lambda: S.cancel(env.db, str(inv.id), "too late", env.admin))
    assert code == 409


def test_invoice_required_flag_blocks_typed_numbers_but_default_keeps_them(env):
    from app.core.config import settings
    _setup(env)
    wo = _dispatch_ready(env, qty=100, number="WO-F1")
    res = _dispatch(env, wo, 10, invoice_number="INV-MANUAL-1")                  # default: today's behaviour
    assert res.invoice_number == "INV-MANUAL-1"
    env.mp.setattr(settings, "INVOICE_REQUIRED_BEFORE_DISPATCH", True)
    code, detail = _code(lambda: _dispatch(env, wo, 10, invoice_number="INV-MANUAL-2"))
    assert code == 400 and "issue the tax invoice first" in detail
    code, detail = _code(lambda: _dispatch(env, wo, 10))
    assert code == 400


def test_issued_for_wo_and_tax_details_by_code(env):
    from app.schemas.sales_invoice import CustomerTaxIn, PartTaxIn
    _setup(env)
    wo = _dispatch_ready(env, qty=100, number="WO-IW")
    assert S.issued_for_wo(env.db, "WO-IW") == []
    draft = S.create_draft(env.db, InvoiceDraftCreate(lines=[InvoiceLineIn(work_order_id=str(wo.id), qty=25)]), env.admin)
    assert S.issued_for_wo(env.db, "WO-IW") == []                          # a draft is not offered for dispatch
    inv = S.issue(env.db, str(draft.id), env.admin)
    got = S.issued_for_wo(env.db, "WO-IW")
    assert [(g["invoice_number"], g["qty"], g["rate"]) for g in got] == [(inv.invoice_number, 25, 50.0)]
    _dispatch(env, wo, 25, sales_invoice_id=str(inv.id))
    assert S.issued_for_wo(env.db, "WO-IW") == []                          # gone once shipped
    assert S.set_customer_tax(env.db, "C1", CustomerTaxIn(state_code="27"), env.admin)["state_code"] == "27"
    assert S.set_part_tax(env.db, "P-1", PartTaxIn(gst_rate=12), env.admin)["gst_rate"] == 12


def test_draft_refresh_picks_up_tax_details_entered_after_the_draft(env):
    from app.schemas.sales_invoice import CustomerTaxIn, PartTaxIn
    env.db.add(CompanyProfile(legal_name="VSPL", gstin="29B", state_code="29", series_prefix="VSPL"))
    env.db.commit()
    wo = _ready(env)
    inv = _draft(env, wo, 5)
    assert S.serialize(inv)["issues"]
    S.set_customer_tax(env.db, "C1", CustomerTaxIn(gst="29G", state_code="29"), env.admin)
    S.set_part_tax(env.db, "P-1", PartTaxIn(hsn_code="7325", gst_rate=18), env.admin)
    inv = S.update_draft(env.db, str(inv.id), InvoiceDraftUpdate(), env.admin)
    assert S.serialize(inv)["issues"] == [] and inv.tax_mode == "INTRA" and float(inv.cgst_total) == 22.5


def test_draft_picks_up_company_hsn_and_gst_filled_in_after_it_was_created(env):
    """The reported bug: a draft made while the masters were empty stayed blank (no company, HSN, GST) after they were filled."""
    wo = _ready(env, qty=100, price=1000.0)
    draft = _draft(env, wo, 10)
    assert draft.seller_name is None and draft.lines[0].hsn_code is None and draft.lines[0].gst_rate is None
    assert S.serialize(draft)["issues"]                                            # tells the user what is missing

    _setup(env)                                                                    # company profile + customer + part tax entered
    fresh = S.refresh_draft(env.db, S.get(env.db, str(draft.id)))
    data = S.serialize(fresh)
    assert data["seller_name"] == "Vijay Spheroidals" and data["seller_gstin"] == "29BBBBB1111B1Z6"
    assert data["lines"][0]["hsn_code"] == "7325" and data["lines"][0]["gst_rate"] == 18.0
    assert data["tax_mode"] == "INTRA" and data["cgst_total"] == 900.0 and data["sgst_total"] == 900.0 and data["grand_total"] == 11800.0
    assert data["issues"] == []
    assert data["lines"][0]["customer_po"] == wo.order.customer_po and data["lines"][0]["oar_number"] == wo.order.oar_number         and data["lines"][0]["wo_number"] == wo.wo_number                                  # every line names its PO, OAR and WO
    pdf = render_invoice_pdf({**data, "seller_pan": "AAAAA0000A", "bank_details": "Bank X\nA/c 123", "terms": "Subject to Bangalore jurisdiction"})
    assert pdf.startswith(b"%PDF")
    S.issue(env.db, str(draft.id), env.admin)
    snap = S.refresh_draft(env.db, S.get(env.db, str(draft.id)))                  # issued invoices are never refreshed
    assert snap.status == "ISSUED"
