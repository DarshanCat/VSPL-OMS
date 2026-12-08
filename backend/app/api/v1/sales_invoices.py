from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.api.deps import require_roles
from app.core.database import get_db
from app.core.roles import INVOICE_CANCEL_ROLES, INVOICE_ISSUE_ROLES, INVOICE_VIEW_ROLES, ACCOUNTS_ROLES
from app.models.user import User, UserRole
from app.schemas.sales_invoice import (
    CompanyProfileIn, CompanyProfileOut, EligibleWO, InvoiceCancelRequest, InvoiceDraftCreate, InvoiceDraftUpdate,
    InvoiceListItem, InvoiceOut, CustomerTaxIn, PartTaxIn, TaxDetailsOut,
)
from app.services.invoice_pdf_service import render_invoice_pdf
from app.services.sales_invoice_service import SalesInvoiceService as S

router = APIRouter(prefix="/api/v1/invoices", tags=["invoices"])


def _out(inv):
    return S.serialize(inv)


@router.get("/eligible-wos", response_model=List[EligibleWO])
def eligible_wos(customer_id: Optional[str] = Query(None), db: Session = Depends(get_db),
                 user: User = Depends(require_roles(*INVOICE_VIEW_ROLES))):
    """Work orders with packed pieces that are not yet on an invoice."""
    return S.eligible_wos(db, customer_id)


@router.get("/issued-for-wo")
def issued_for_wo(wo_number: str = Query(...), db: Session = Depends(get_db),
                  user: User = Depends(require_roles(*INVOICE_VIEW_ROLES))):
    """Issued, not yet dispatched invoices that cover this work order (for the Dispatch dialog)."""
    return S.issued_for_wo(db, wo_number)


@router.get("", response_model=List[InvoiceListItem])
def list_invoices(status_filter: Optional[str] = Query(None, description="DRAFT | ISSUED | CANCELLED"),
                  customer_id: Optional[str] = Query(None), db: Session = Depends(get_db),
                  user: User = Depends(require_roles(*INVOICE_VIEW_ROLES))):
    return S.list_invoices(db, status_filter, customer_id)


@router.post("/drafts", response_model=InvoiceOut, status_code=status.HTTP_201_CREATED)
def create_draft(payload: InvoiceDraftCreate, db: Session = Depends(get_db),
                 user: User = Depends(require_roles(*INVOICE_ISSUE_ROLES))):
    return _out(S.create_draft(db, payload, user))


@router.get("/company", response_model=Optional[CompanyProfileOut])
def get_company(db: Session = Depends(get_db), user: User = Depends(require_roles(*INVOICE_VIEW_ROLES))):
    return S.get_company(db)


@router.put("/company", response_model=CompanyProfileOut)
def save_company(payload: CompanyProfileIn, db: Session = Depends(get_db), user: User = Depends(require_roles(*ACCOUNTS_ROLES))):
    """Seller details printed on every invoice (name, GSTIN, address, bank, number prefix)."""
    return S.save_company(db, payload, user)


TAX_EDIT_ROLES = ACCOUNTS_ROLES + (UserRole.SALES,)


@router.put("/tax-details/customers/{customer_id}", response_model=TaxDetailsOut)
def set_customer_tax(customer_id: str, payload: CustomerTaxIn, db: Session = Depends(get_db),
                     user: User = Depends(require_roles(*TAX_EDIT_ROLES))):
    """Customer GSTIN and GST state code (decides CGST+SGST vs IGST)."""
    return S.set_customer_tax(db, customer_id, payload, user)


@router.put("/tax-details/parts/{part_id}", response_model=TaxDetailsOut)
def set_part_tax(part_id: str, payload: PartTaxIn, db: Session = Depends(get_db),
                 user: User = Depends(require_roles(*TAX_EDIT_ROLES))):
    """Part HSN code and GST rate."""
    return S.set_part_tax(db, part_id, payload, user)


@router.get("/{invoice_id}", response_model=InvoiceOut)
def get_invoice(invoice_id: str, db: Session = Depends(get_db), user: User = Depends(require_roles(*INVOICE_VIEW_ROLES))):
    return _out(S.refresh_draft(db, S.get(db, invoice_id)))


@router.put("/{invoice_id}", response_model=InvoiceOut)
def update_draft(invoice_id: str, payload: InvoiceDraftUpdate, db: Session = Depends(get_db),
                 user: User = Depends(require_roles(*INVOICE_ISSUE_ROLES))):
    return _out(S.update_draft(db, invoice_id, payload, user))


@router.delete("/{invoice_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_draft(invoice_id: str, db: Session = Depends(get_db), user: User = Depends(require_roles(*INVOICE_ISSUE_ROLES))):
    S.delete_draft(db, invoice_id, user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{invoice_id}/issue", response_model=InvoiceOut)
def issue_invoice(invoice_id: str, db: Session = Depends(get_db), user: User = Depends(require_roles(*INVOICE_ISSUE_ROLES))):
    """Assigns the next invoice number and freezes the invoice."""
    return _out(S.issue(db, invoice_id, user))


@router.post("/{invoice_id}/cancel", response_model=InvoiceOut)
def cancel_invoice(invoice_id: str, payload: InvoiceCancelRequest, db: Session = Depends(get_db),
                   user: User = Depends(require_roles(*INVOICE_CANCEL_ROLES))):
    return _out(S.cancel(db, invoice_id, payload.reason, user))


@router.get("/{invoice_id}/pdf")
def invoice_pdf(invoice_id: str, db: Session = Depends(get_db), user: User = Depends(require_roles(*INVOICE_VIEW_ROLES))):
    inv = S.refresh_draft(db, S.get(db, invoice_id))
    data = render_invoice_pdf({**_out(inv), **S.pdf_extras(db)})
    name = (inv.invoice_number or f"draft-{str(inv.id)[:8]}").replace("/", "-")
    return Response(content=data, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{name}.pdf"'})
