from datetime import date, datetime
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field


class InvoiceLineIn(BaseModel):
    work_order_id: str
    qty: int = Field(..., gt=0)
    rate: Optional[float] = Field(None, ge=0, description="Per piece. Empty = taken from the PO line.")


class InvoiceHeaderIn(BaseModel):
    place_of_supply: Optional[str] = Field(None, max_length=2, description="GST state code the tax is based on")
    ship_to_address: Optional[str] = Field(None, max_length=1000)
    transporter: Optional[str] = Field(None, max_length=200)
    vehicle_number: Optional[str] = Field(None, max_length=100)
    eway_bill_no: Optional[str] = Field(None, max_length=100)
    remarks: Optional[str] = Field(None, max_length=1000)
    invoice_date: Optional[date] = None


class InvoiceDraftCreate(InvoiceHeaderIn):
    lines: List[InvoiceLineIn] = Field(..., min_length=1)


class InvoiceDraftUpdate(InvoiceHeaderIn):
    lines: Optional[List[InvoiceLineIn]] = Field(None, min_length=1)


class InvoiceCancelRequest(BaseModel):
    reason: str = Field(..., min_length=3, max_length=500)


class CompanyProfileIn(BaseModel):
    legal_name: str = Field(..., min_length=2, max_length=300)
    gstin: Optional[str] = Field(None, max_length=20)
    address: Optional[str] = Field(None, max_length=1000)
    state_code: Optional[str] = Field(None, max_length=2)
    pan: Optional[str] = Field(None, max_length=20)
    bank_details: Optional[str] = Field(None, max_length=1000)
    terms: Optional[str] = Field(None, max_length=2000)
    series_prefix: str = Field("VSPL", min_length=1, max_length=12)


class CompanyProfileOut(CompanyProfileIn):
    model_config = ConfigDict(from_attributes=True)


class InvoiceLineOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    line_no: int
    work_order_id: str
    wo_number: Optional[str] = None
    oar_number: Optional[str] = None
    customer_po: Optional[str] = None        # the customer PO this line was raised against (via the work order's OAR)
    part_number: Optional[str] = None
    customer_part_number: Optional[str] = None
    description: Optional[str] = None
    hsn_code: Optional[str] = None
    qty: int
    unit: str
    rate: float
    amount: float
    gst_rate: Optional[float] = None


class InvoiceOut(BaseModel):
    id: str
    invoice_number: Optional[str] = None
    status: str
    invoice_date: Optional[date] = None
    customer_id: str
    customer_code: Optional[str] = None
    seller_name: Optional[str] = None
    seller_gstin: Optional[str] = None
    seller_address: Optional[str] = None
    seller_state_code: Optional[str] = None
    bill_to_name: Optional[str] = None
    bill_to_gstin: Optional[str] = None
    bill_to_address: Optional[str] = None
    ship_to_address: Optional[str] = None
    place_of_supply: Optional[str] = None
    customer_po: Optional[str] = None
    transporter: Optional[str] = None
    vehicle_number: Optional[str] = None
    eway_bill_no: Optional[str] = None
    remarks: Optional[str] = None
    taxable_total: float
    cgst_total: float
    sgst_total: float
    igst_total: float
    round_off: float
    grand_total: float
    amount_in_words: str
    tax_mode: Optional[str] = None
    lines: List[InvoiceLineOut]
    issues: List[str] = Field(default_factory=list, description="What blocks Issue right now")
    issued_by_name: Optional[str] = None
    issued_at: Optional[datetime] = None
    cancelled_at: Optional[datetime] = None
    cancel_reason: Optional[str] = None


class InvoiceListItem(BaseModel):
    id: str
    invoice_number: Optional[str] = None
    status: str
    invoice_date: Optional[date] = None
    customer_code: Optional[str] = None
    bill_to_name: Optional[str] = None
    lines_count: int
    grand_total: float


class EligibleWO(BaseModel):
    work_order_id: str
    wo_number: str
    oar_number: Optional[str] = None
    customer_id: Optional[str] = None
    customer_code: Optional[str] = None
    customer_po: Optional[str] = None
    part_number: Optional[str] = None
    customer_part_number: Optional[str] = None
    ready_qty: int
    already_invoiced_qty: int
    available_qty: int
    unit_price: float
    po_matched: bool
    blocked_reason: Optional[str] = None


class CustomerTaxIn(BaseModel):
    gst: Optional[str] = Field(None, max_length=50, description="Customer GSTIN")
    state_code: Optional[str] = Field(None, min_length=2, max_length=2, description="GST state code, e.g. 29")


class PartTaxIn(BaseModel):
    hsn_code: Optional[str] = Field(None, max_length=20)
    gst_rate: Optional[float] = Field(None, ge=0, le=100, description="Percent")


class TaxDetailsOut(BaseModel):
    id: str
    code: str
    name: Optional[str] = None
    gst: Optional[str] = None
    state_code: Optional[str] = None
    hsn_code: Optional[str] = None
    gst_rate: Optional[float] = None
