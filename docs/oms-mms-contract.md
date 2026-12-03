# OMS <-> MMS rejected material (contract, steps 1 to 3)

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

---

# Step 3: Planner decision (conversion or melting) and melting stock

## Flow
1. OMS notice -> Stores books the rejection GRN in MMS (counted pieces and weight) -> OMS shows "GRN done" (step 2).
2. In OMS **Rejection Stock** the **Planner** (Admin, Planner or CEO) presses **Decide** on a lot whose GRN is done. One decision per lot; it is final.
   - **Conversion:** the counted pieces become a new work order in OMS. The Planner enters the conversion type (different part / same part), the
     destination part (only parts approved in **Conversion Part Mapping**), the destination OAR, the entry stage, the conversion work order name and a reason.
   - **Melting:** nothing to enter. The lot goes to MMS stock.
3. OMS sends the decision to MMS (`POST {MMS}/api/v1/oms-notices/decision`, outbox with Resend). MMS shows it on **OMS Rejections**.
4. **Melting** only: MMS adds the lot's weight to stock (below). Stores sees it in **Live Inventory Ledger** and issues it to a department with a normal
   **Material Issue** slip (direct issue), which writes the matching negative entry.

## Conversion (OMS)
Uses the EXISTING Rejection Tracking disposition (`RejectionService.create_disposition`, action CONVERT_PART or SAME_PART). That is the one place that records what
happened to rejected pieces, so nothing is counted twice:
* the new work order is created WITHOUT touching live WIP (rejected pieces are never WIP);
* the destination part must have an ACTIVE Conversion Part Mapping from the source part;
* the pieces (the counted quantity) are consumed from the lot's Rejection Tracking record; if that record does not have that many pieces left the decision is refused;
* decision + work order + consumed pieces are saved together or not at all.

## Melting (OMS and MMS)
* OMS also records a SCRAP disposition marked SENT_FOR_MELTING (destination "MMS Stores - rejected castings for melting") on the matching Rejection Tracking record, and closes it when no
  pieces are left. If no record has the pieces left, only the decision is saved (the screen says so).
* MMS adds ONE positive stock ledger entry (movement INTERNAL_INWARD, source document type `OMS_REJECTION`, in KG, strictly the weight Stores booked) to the item named by
  `OMS_MELTING_ITEM_CODE`, exactly like Return to Store does. A lot is posted at most once (unique per GRN). The ledger reason carries OMS lot, work order, part, heat and pieces.
* All or nothing: if the item is not configured / inactive / not in KG, MMS refuses the decision (503 / 409), saves nothing, and OMS keeps it queued until fixed.
* The item (default name "Rejected Castings for Melting", Foundry, Raw Material, KG) must be created through the normal item master process; its permanent code goes in
  `OMS_MELTING_ITEM_CODE`. For a demo database: `python -m app.maintenance.ensure_melting_item` (follows the Nomenclature Standard).

## MMS decision call
`POST {MMS}/api/v1/oms-notices/decision` (OMS service account). Body: `mrb_id`, `decision` (CONVERSION | MELTING), `decided_by`, `decided_at`, optional `conversion_wo_number`,
`destination_part_number`, `remarks`. Answers: 201 stored, 200 already stored (safe to resend), 404 unknown lot, 409 GRN not booked yet / a different decision already stored,
503 melting item not configured (nothing saved), 401 bad token.

## OMS endpoints (Admin, Planner, CEO)
`GET /api/v1/rejection-stock` (now with decision fields and `can_decide`), `GET /api/v1/rejection-stock/{mrb_id}/options`, `POST /api/v1/rejection-stock/{mrb_id}/decision`,
`POST /api/v1/rejection-stock/resend`.

## Screens
OMS Rejection Stock has three tabs: **Rejected Lots** (with the Decision column and dialog), **Work Order Conversion** (the former Conversion Module, unchanged) and
**Conversion Part Mapping** (the former Part Mapping screen, unchanged). The two old menu entries are gone; their old addresses open the matching tab.
MMS OMS Rejections shows each lot's decision, and for melting lots the kg now in stock with the item and ledger entry number.

## Database
OMS: new table `rejection_lot_decisions` (create_all). MMS: migration `019_oms_rejection_decisions` (tables `oms_rejection_decisions`, `oms_melting_stock`). No existing table or column is altered.


---

# Conversion material (bought-in blocks / profiles, counted in pieces)

Not rejected material. Stores receives it on a normal GRN in MMS (quantity in pieces, optional weight in kg on the line). Management marks the
item as **conversion material** in Item Master and types the **OMS part number** (the link between the two systems). Only flagged items are visible to OMS.

## How the Planner links the OAR and the work order
1. In OMS **Conversion Material** the Planner types an existing **work order number**. OMS shows its **OAR** (taken from the work order's order; a clubbed work order lists all its OARs). The OAR is never typed.
2. The Planner enters pieces against one or more GRN lots (pieces available = in stock minus other reservations).
3. OMS sends one reservation to MMS carrying the work order id and number, the OAR, the part and lot, and the pieces. MMS holds the pieces; the ledger does not change.
4. Stores sees it in MMS **Conversion Reservations** and issues exactly those pieces from that GRN (a normal issue slip; remarks carry WO, OAR and GRN). The reservation becomes ISSUED.
5. OMS pulls the status (on opening the screen / Sync) and shows "Issued" with the slip number. OMS can cancel with a reason until Stores has issued.

## Calls (OMS -> MMS, Google ID token as for rejected material; MMS switch `OMS_NOTICE_ENABLED`)
| call | purpose |
|---|---|
| `GET  /api/v1/integration/oms/conversion-stock` | pieces per item and GRN lot: in stock, reserved, available, weight on the GRN, rate |
| `POST /api/v1/integration/oms/reservations` | body `oms_wo_id`, `oms_wo_number`, `oar_reference`, `lines[{oms_part_number, lot_entry_id, pieces}]`. 201 stored, 200 same reservation resent, 404 unknown part/lot, 409 not enough pieces or a different quantity for the same WO + lot |
| `GET  /api/v1/integration/oms/reservations?oms_wo_id=` | status RESERVED / ISSUED / CANCELLED, issue slip number |
| `POST /api/v1/integration/oms/reservations/{id}/cancel` | body `reason`; 409 once issued |

MMS (Stores): `GET /api/v1/conversion-reservations`, `POST /api/v1/conversion-reservations/{id}/issue` (permission issue:create).
OMS (Admin / CEO / Planner): `GET /api/v1/conversion-material/stock | work-order/{wo} | reservations`, `POST .../reservations`, `POST .../reservations/{id}/cancel`, `POST .../sync`.

## Database
MMS: migration `021_conversion_material` (`material_items.is_conversion_material`, `grn_line_items.weight_kg`, tables `oms_part_links`, `oms_conversion_reservations`; no existing row changes).
OMS: table `mms_conversion_reservations` (create_all, additive). Both sides stay off until the MMS link is switched on.
