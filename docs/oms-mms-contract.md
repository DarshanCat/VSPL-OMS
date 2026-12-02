# OMS <-> MMS rejected material (contract, steps 1 and 2)

Status: built and tested locally, not deployed. Both sides are OFF by default.
Systems: OMS (project `vspl-oms-510015`) calls MMS (project `vspl-mms-prod`). Narrow message, no shared database, no shared password.

## What it does
When the MRB (material review board) decides a ticket in OMS and it has **rejected pieces**, OMS sends one notice to MMS.
MMS stores it as **AWAITING_GRN** in an inbox. A notice never changes stock. (Step 2, below: Stores books a rejection GRN and OMS is told.
Later steps: Conversion stock, Planner decision, issue.)

Which tickets count: a final decision (APPROVED, ADJUSTED, REJECTED) with rejected pieces above zero. Scrapped or rejected pieces are
sent (they are material to melt or convert). Pieces with disposition REWORK, CONCESSION, RECLASSIFY_OK or RETURN_TO_SUPPLIER
are not sent (VERIFIED_OK does not hide rejected pieces: the MRB form saves it by default), and neither are system-generated vendor-return tickets. A fully REJECTED ticket sends all its pieces (ok + reject reported).

## Call
`POST {MMS}/api/v1/oms-notices`   `Authorization: Bearer <Google ID token>`   JSON body:

| field | type | notes |
|---|---|---|
| mrb_id | string | OMS MRB ticket id. **Idempotency key.** |
| mrb_number | string | e.g. MRB-00042 |
| work_order_number, part_number, part_name, heat_number | string, optional | the lot |
| pieces | integer > 0 | rejected pieces |
| reason, defect_code | string, optional | from the MRB review |
| reviewed_by, reviewed_at | string / ISO time, optional | who decided and when |

Answers: **201** stored; **200** already stored (same lot, safe to resend); **409** same `mrb_id` with different details (nothing changed,
raise with Stores); **401** bad or missing token; **503** MMS side not configured; **422** invalid body.

## Sign-in (service account, Google ID token)
OMS runs as `vspl-oms-runner@vspl-oms-510015.iam.gserviceaccount.com` and asks Google for an ID token whose audience is the MMS URL.
MMS accepts it only if: signature verifies, audience matches, not expired, issuer is Google, e-mail verified and equal to the one configured caller.

## Switches
OMS: `MMS_INTEGRATION_ENABLED=true`, `MMS_API_URL=https://mms.vijayspheroidals.in`, optional `MMS_API_AUDIENCE` (defaults to the URL).
MMS: `OMS_NOTICE_ENABLED=true`, `OMS_NOTICE_CALLER_EMAIL=<OMS service account e-mail>`, `OMS_NOTICE_AUDIENCE=<MMS URL>`.
One more step for go-live: the OMS service account is only a caller of MMS if the MMS service accepts its token (MMS Cloud Run must allow the call
to reach the app, e.g. invoker permission for that account if the service is not public).

## Delivery
OMS queues the notice with the commit of the MRB decision's follow-up (a session event after the commit, on its own session) and sends it on a
background thread. A failed send stays queued (`mms_rejection_notices`, status PENDING, last_error) and is retried by
`POST /api/v1/mms-link/notices/retry` (Admin, Quality, Planner). An MMS outage or a link error can never block or change an MRB decision.

## Database
MMS: migration `017_oms_rejection_notices` (one new table, nothing existing touched).
OMS: table `mms_rejection_notices`, created by the normal startup `create_all` (additive).

---

# Step 2: rejection GRN (MMS) and Rejection Stock (OMS)

## Flow
1. OMS sends the notice (step 1). MMS lists it under **OMS Rejections** as AWAITING_GRN.
2. **Stores** counts the lot and types in, by hand, the **pieces counted** and the **weight (kg)** (nothing is pre-filled), then presses **Create GRN**.
3. MMS stores one **rejection GRN** per lot (number `RGRN-YYYYMMDD-NNNN`) and marks the lot GRN_DONE.
4. MMS tells OMS (`POST {OMS}/api/v1/integrations/mms/rejection-grn`). OMS shows the lot as **GRN done** in **Rejection Stock**
   (menu OPERATIONS & PLANNING, Admin / Planner / CEO).

## The GRN is a record only
It does **not** post to the stock ledger or to costing and does not touch the normal GRN table. The separate Conversion stock bucket is a later step.

## Rules (MMS, each refused with a clear message and nothing saved)
* Only **Stores** can create it (not even Admin). The server enforces this; the button is shown to Stores only.
* One GRN per lot. A second attempt answers 409.
* Pieces counted must be at least 1 and **not more than OMS reported** (422).
* Weight must be more than 0 (422).
* If the count differs from what OMS reported, **Remarks must explain** (422).

## MMS -> OMS call
`POST {OMS}/api/v1/integrations/mms/rejection-grn`   `Authorization: Bearer <Google ID token of the MMS service account>`

| field | type | notes |
|---|---|---|
| mrb_id | UUID | the lot (same id OMS sent in step 1) |
| mrb_number | string, optional | informational |
| grn_number | string | e.g. RGRN-20261202-0001 |
| pieces_notified | integer, optional | informational |
| pieces_received | integer > 0 | counted by Stores |
| weight_kg | number > 0 | typed by Stores |
| remarks, created_by, created_at | optional | |

Answers: **201** stored; **200** already stored (same lot and same GRN number, safe to resend); **409** the lot already has a different GRN, or the GRN number
belongs to another lot; **404** OMS has no such lot; **422** invalid numbers, or more pieces counted than OMS reported; **401** bad token; **503** not configured.
OMS never edits a GRN and never touches MRB, production or stock when one arrives.

## Delivery from MMS
Each GRN is its own outbox row (`oms_sync_status` PENDING -> SENT, with attempts and the last error). It is sent on a background thread right after the GRN is saved.
If OMS is unreachable the GRN stays PENDING (shown as "Not yet sent to OMS" in MMS) and Stores can press **Resend to OMS**
(`POST /api/v1/oms-notices/grn-sync/retry`). An OMS outage never blocks or undoes the GRN.

## Sign-in (MMS to OMS)
Same method as step 1, other direction: MMS runs as its own Google service account and sends an ID token whose audience is OMS. OMS accepts it only if the signature,
audience and expiry are valid, the issuer is Google, and the verified e-mail equals the one configured MMS caller.

## Switches
OMS (in addition to step 1): `MMS_CALLER_EMAIL=<MMS service account e-mail>`, `MMS_INBOUND_AUDIENCE=<OMS public URL>`.
MMS (in addition to step 1): `OMS_API_URL=https://oms.vijayspheroidals.in`, optional `OMS_API_AUDIENCE` (defaults to the URL).
Nothing is sent from MMS unless `OMS_NOTICE_ENABLED` and `OMS_API_URL` are set. For go-live the OMS service must also accept the call from the MMS account
(Cloud Run invoker permission if OMS is not public).

## Database
MMS: migration `018_oms_rejection_grns` (one new table, `oms_rejection_grns`, with its own check constraints; no existing table touched).
OMS: new table `mms_rejection_grns`, created by the normal startup `create_all`. No existing OMS table or column is altered.

## Screens
MMS **OMS Rejections**: summary cards, filter (All / Awaiting GRN / GRN done), search, a row per lot with work order, part, heat, pieces OMS rejected, defect and reason, status,
GRN number, counted pieces and weight, whether OMS has been told, and a **Create GRN** button for Stores.
OMS **Rejection Stock**: read-only list with the same lots, "Sent to MMS", "Awaiting GRN / GRN done", GRN number, counted pieces (and how many short), weight and date.
Refreshes itself every 30 seconds.
