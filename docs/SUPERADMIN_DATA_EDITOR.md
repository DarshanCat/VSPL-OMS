# Super Admin Data Editor

Lets ONE kind of user (an ADMIN account with `users.is_super_admin = true`) correct any OMS record, safely.

## Who
`is_super_admin` is granted only directly in the database by an operator, e.g.
`UPDATE users SET is_super_admin = TRUE WHERE email = '...';` No API can set or clear it, and its field is not editable
in the editor. Plain admins, the CEO and every other role get 403 on every `/api/v1/superadmin/*` route.

## What
- Menu: **Data Editor (Super Admin)** (`/admin/data-editor`): any table, search, edit, correction log.
- **Edit** button on each row of Dispatch Center > Invoices & Payment Realization.
- API: `GET /api/v1/superadmin/entities | {entity}/schema | {entity}?q= | {entity}/{id} | history`,
  `PATCH /api/v1/superadmin/{entity}/{id}` with `{changes, reason, expected_version, dry_run}`.
- Not editable: `audit_logs`, `data_corrections` (ledgers), `users.hashed_password`, `users.is_super_admin`, primary keys, `created_at`.

## Guarantees (one transaction per edit)
- **Atomic**: the edit, every automatic follow-on change, the `data_corrections` row and an `audit_logs` row commit together or not at all.
- **Consistent**: type, NOT NULL, length, enum, unique and foreign-key checks run first; after follow-on changes, business
  invariants (packing dispatched = sum of dispatches, nothing negative, value = qty x price, payment status matches amount paid,
  dispatch number = its tax invoice number) are re-checked and the edit is refused if one that held before is now false.
- **Isolated**: `SELECT ... FOR UPDATE` on the row and on the rows the follow-on changes touch; the caller must send the
  `version` it saw, otherwise 409 (someone else changed it).
- **Durable**: the response is sent only after COMMIT, and the committed values are read back and compared.
- **Preview**: `dry_run` runs everything and rolls back, returning exactly what would change and adapt.

## What adapts automatically
- Invoice number (dispatch / tax invoice / accounts invoice): renamed in dispatches, accounts invoices, payments, customer returns
  and tax invoices. Moving ONE shipment of a multi-shipment invoice moves just that shipment; both invoices' amounts are recomputed
  (only when the stored amount equalled the sum of their shipments).
- Dispatch quantity: Packing record (ready / dispatched / status), terminal stage counters, Work Order status and stage balances,
  invoice value, tax invoice line and totals, accounts invoice amount.
- Unit price / value / amount paid: invoice value, payment status, tax invoice line and totals.
- Tax invoice lines: line amounts, tax split, grand total, accounts invoice amount, linked dispatch qty and price.
- Work Order quantity: all route stage targets. Stage WIP / route / packing edits: Work Order recomputed.
Edits to other tables are validated and audited; follow-on logic exists only for the tables above.
