# Invoice Generator (before Dispatch) — Architecture Draft

Status: DRAFT for review. Nothing is built or deployed. Test locally first (sqlite demo copy), never against production.

## 1. What exists today (read from the code)

| Area | Today |
|---|---|
| Invoice number | Typed by hand in the Dispatch dialog (`DispatchRequest.invoice_number`). |
| Dispatch row | `dispatches` has `invoice_number`, `unit_price`, `total_invoice_value`, payment fields. One row per WO shipped. |
| Invoice record | `customer_invoices` (number, amount, date) is created at dispatch and corrected by Accounts. `invoice_payments` holds receipts. |
| Price | Looked up from the PO line at dispatch (`lookup_product_pricing`). |
| Guard | Schedule-based OAR not matched to a PO cannot be dispatched. |
| Customer | `customers` has name, address, `gst`. No state code, no ship-to. |
| Part | No HSN code. |
| Company (VSPL) | No company profile (GSTIN, address, bank, logo). |
| PDF | No PDF library in `requirements.txt` (only openpyxl). |

Consequence: today an invoice is only a number plus an amount. There is no printable document, no tax split, no controlled numbering.

## 2. Target flow

```
Packing: Ready for Dispatch
        |
        v
1. Prepare Invoice (DRAFT)   - pick customer + ready WOs, qty, rate from PO line, ship-to, transporter
        |   editable, no number yet
        v
2. Review                    - totals, GST split, checks (PO matched, qty <= ready, price present)
        |
        v
3. Issue                     - assigns invoice number from the series, locks the document, stores snapshot
        |
        v
4. Print / Download PDF      - tax invoice, plus delivery copy for the gate
        |
        v
5. Dispatch                  - references the ISSUED invoice; no manual number; moves stock out
        |
        v
6. Accounts                  - existing receivables and payments, fed from the issued invoice
```

Rules:
- Dispatch cannot start without an ISSUED invoice that covers that WO and qty.
- An ISSUED invoice is immutable. Mistakes are handled by Cancel (with reason) and re-issue, never by editing.
- One invoice can cover several WOs of the same customer (as today).
- Invoice qty per WO is capped by packed-and-not-yet-invoiced qty.

## 3. Data model (new tables, additive only)

- `company_profile` (single row): legal name, GSTIN, address, state code, bank details, logo path, default terms.
- `invoice_series`: prefix, financial year, `next_no`, padding. Example `VSPL/26-27/0001`.
- `sales_invoices`: id, invoice_number (unique, null while DRAFT), invoice_date, status (DRAFT / ISSUED / CANCELLED), customer_id, bill-to snapshot (name, GSTIN, address, state), ship-to snapshot, place of supply, customer PO ref, transporter, vehicle, e-way no (optional), taxable total, CGST, SGST, IGST, round-off, grand total, amount in words, issued_by/at, cancelled_by/at/reason, irn / ack no (nullable, phase 3).
- `sales_invoice_lines`: invoice_id, work_order_id, oar_number, part snapshot (internal no, customer part no, description), HSN, qty, unit, rate, amount, tax rate.
- Link: `dispatches.sales_invoice_id` (nullable FK). `invoice_number` stays on `dispatches` and `customer_invoices` so Accounts and old data keep working; both are filled from the issued invoice.
- Master additions: `parts.hsn_code`, `parts.gst_rate`, `customers.state_code`, optional `customers.ship_to_address`.

Everything is a snapshot at issue time, so later master edits never change an issued invoice.

## 4. Backend components

- `InvoiceService`: `create_draft`, `update_draft`, `issue`, `cancel`, `get`, `list`, `eligible_wos(customer)`.
- `NumberingService`: next number inside the issue transaction with a row lock on `invoice_series`, so two users cannot get the same number and numbers are gap-free for issued invoices.
- `TaxService`: intra-state (CGST + SGST) vs inter-state (IGST) from company state vs place of supply; rate from the part; rounding rule in one place.
- `InvoicePdfService`: HTML template to PDF (A4, header, items, tax summary, amount in words, bank, signatory). Library choice below.
- API under `/api/v1/invoices`: `POST /drafts`, `PUT /{id}`, `POST /{id}/issue`, `POST /{id}/cancel`, `GET /{id}`, `GET /{id}/pdf`, `GET /eligible-wos`.
- Dispatch change: `execute_dispatch` accepts `sales_invoice_id` instead of a typed number, checks the invoice is ISSUED and covers the WO/qty, then reuses the existing stock and PO logic. The manual invoice-number path is kept behind a flag for the transition.
- Audit log entry on draft, issue, cancel, print.

## 5. Frontend

- Dispatch Center: "Create Invoice" replaces the free-text invoice number. Step 1 pick customer and ready WOs, step 2 review totals, step 3 Issue, then Download PDF and "Proceed to Dispatch".
- New page `Accounts > Sales Invoices`: list, filter, view, reprint, cancel.
- Roles: Sales/Accounts create and issue; Dispatch can view and print; Admin can cancel.

## 6. Decisions needed from you

1. **Scope of GST**: printable GST tax invoice only (recommended for phase 1), or also government e-invoice (IRN/QR) and e-way bill through a GSP? The second needs an external provider account and credentials, so I would leave it for phase 3.
2. **Numbering**: format and reset. Proposal: `VSPL/26-27/0001`, reset each financial year (April), one series for all plants. Confirm or give your existing series.
3. **Master data**: do you have HSN code and GST rate per part, and customer state code, in a sheet I can import? Without them the tax columns stay blank.
4. **Layout**: do you have your current invoice format (PDF, Excel or photo)? I will match it.
5. **PDF library**: ReportLab (pure Python, easy on Cloud Run) is my recommendation over HTML-to-PDF engines that need system packages.

## 7. Build phases (each tested locally on the sqlite demo copy)

1. Models, numbering, tax calc, draft/issue/cancel, PDF. Unit tests for numbering concurrency, GST split, immutability.
2. Dispatch integration and the Dispatch Center UI. Local end-to-end test with the same demo flow: customer, part, PO, OAR, WO, pack, invoice, dispatch.
3. Optional: e-invoice and e-way bill.

Deploy only after local sign-off, using the existing safe deploy process (backup, rollback tag, diff against production).

## 8. Risks

- Existing dispatch rows have manual invoice numbers; they stay valid and are not migrated.
- Missing HSN/state data blocks tax calculation; the review step must show it clearly rather than guess.
- Numbering must never be reused after cancel; cancelled numbers stay in the register.
