"""Tax invoices raised before dispatch (see docs/INVOICE_GENERATOR_ARCHITECTURE.md).

A DRAFT can be edited and has no number. ISSUE assigns the next number from the series and freezes the
document; every master value on it is a snapshot, so later master edits never change an issued invoice.
A CANCELLED invoice keeps its number in the register and the number is never reused.
"""
import uuid

from sqlalchemy import Boolean, Column, Date, DateTime, Float, ForeignKey, Integer, Numeric, String, UniqueConstraint
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from app.core.database import Base, GUID

DRAFT, ISSUED, CANCELLED = "DRAFT", "ISSUED", "CANCELLED"


class CompanyProfile(Base):
    """The selling company (single row)."""
    __tablename__ = "company_profile"
    id = Column(GUID, primary_key=True, default=uuid.uuid4)
    legal_name = Column(String, nullable=False)
    gstin = Column(String, nullable=True)
    address = Column(String, nullable=True)
    state_code = Column(String(2), nullable=True)      # GST state code, e.g. "29"
    pan = Column(String, nullable=True)
    bank_details = Column(String, nullable=True)
    terms = Column(String, nullable=True)
    series_prefix = Column(String, nullable=False, default="VSPL")
    updated_at = Column(DateTime(timezone=True), onupdate=func.now(), server_default=func.now())


class InvoiceSeries(Base):
    """One counter per (prefix, financial year). Locked while a number is taken."""
    __tablename__ = "invoice_series"
    __table_args__ = (UniqueConstraint("prefix", "fy_label", name="uq_invoice_series"),)
    id = Column(GUID, primary_key=True, default=uuid.uuid4)
    prefix = Column(String, nullable=False)
    fy_label = Column(String, nullable=False)           # "26-27"
    next_no = Column(Integer, nullable=False, default=1)
    padding = Column(Integer, nullable=False, default=4)


class SalesInvoice(Base):
    __tablename__ = "sales_invoices"
    id = Column(GUID, primary_key=True, default=uuid.uuid4)
    invoice_number = Column(String, unique=True, nullable=True, index=True)   # null while DRAFT
    status = Column(String, nullable=False, default=DRAFT, index=True)
    invoice_date = Column(Date, nullable=True)
    customer_id = Column(GUID, ForeignKey("customers.id"), nullable=False)

    # Snapshots (refreshed until issue, frozen after)
    seller_name = Column(String, nullable=True)
    seller_gstin = Column(String, nullable=True)
    seller_address = Column(String, nullable=True)
    seller_state_code = Column(String(2), nullable=True)
    bill_to_name = Column(String, nullable=True)
    bill_to_gstin = Column(String, nullable=True)
    bill_to_address = Column(String, nullable=True)
    ship_to_address = Column(String, nullable=True)
    place_of_supply = Column(String(2), nullable=True)   # state code the tax is based on
    customer_po = Column(String, nullable=True)
    transporter = Column(String, nullable=True)
    vehicle_number = Column(String, nullable=True)
    eway_bill_no = Column(String, nullable=True)
    remarks = Column(String, nullable=True)

    taxable_total = Column(Numeric(14, 2), nullable=False, default=0)
    cgst_total = Column(Numeric(14, 2), nullable=False, default=0)
    sgst_total = Column(Numeric(14, 2), nullable=False, default=0)
    igst_total = Column(Numeric(14, 2), nullable=False, default=0)
    round_off = Column(Numeric(6, 2), nullable=False, default=0)
    grand_total = Column(Numeric(14, 2), nullable=False, default=0)
    tax_mode = Column(String, nullable=True)             # INTRA (CGST+SGST) | INTER (IGST) | NONE (state unknown)

    irn = Column(String, nullable=True)                  # reserved for e-invoice (phase 3)
    created_by = Column(GUID, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    issued_by = Column(GUID, ForeignKey("users.id"), nullable=True)
    issued_by_name = Column(String, nullable=True)
    issued_at = Column(DateTime(timezone=True), nullable=True)
    cancelled_by_name = Column(String, nullable=True)
    cancelled_at = Column(DateTime(timezone=True), nullable=True)
    cancel_reason = Column(String, nullable=True)

    customer = relationship("Customer")
    lines = relationship("SalesInvoiceLine", back_populates="invoice", cascade="all, delete-orphan",
                         order_by="SalesInvoiceLine.line_no")


class SalesInvoiceLine(Base):
    __tablename__ = "sales_invoice_lines"
    id = Column(GUID, primary_key=True, default=uuid.uuid4)
    invoice_id = Column(GUID, ForeignKey("sales_invoices.id"), nullable=False, index=True)
    line_no = Column(Integer, nullable=False, default=1)
    work_order_id = Column(GUID, ForeignKey("work_orders.id"), nullable=False, index=True)
    wo_number = Column(String, nullable=True)
    oar_number = Column(String, nullable=True)
    part_number = Column(String, nullable=True)
    customer_part_number = Column(String, nullable=True)
    description = Column(String, nullable=True)
    hsn_code = Column(String, nullable=True)
    qty = Column(Integer, nullable=False)
    unit = Column(String, nullable=False, default="NOS")
    rate = Column(Numeric(14, 4), nullable=False, default=0)
    amount = Column(Numeric(14, 2), nullable=False, default=0)       # qty * rate
    gst_rate = Column(Float, nullable=True)                           # percent, None = not set
    dispatched = Column(Boolean, nullable=False, default=False)      # set by dispatch (phase 2)

    invoice = relationship("SalesInvoice", back_populates="lines")
