"""Post a Tally Sales Register to OMS as dispatches.

    python scripts/tally_dispatch.py "Sales Nov.xlsx"                 # DRY RUN (default): plan + report, writes nothing
    python scripts/tally_dispatch.py "Sales Nov.xlsx" --apply         # post the plan

The database is whatever DATABASE_URL points at (see app/core/config.py). A real run against a
PostgreSQL / Cloud SQL database also needs --i-have-a-backup.

Rules (decided once, applied the same way every time)
  * A voucher whose narration lists "WO-16994-10" dispatches 10 pcs of WO-16994 (the number after the last
    hyphen is the quantity). Several pairs per voucher are fine: "WO-14458-4,WO-17283-2".
  * A voucher with no WO in the narration is matched by customer name + part (customer part no, part no or
    description inside the Tally item text). Matching work orders are used oldest WO number first, only
    work orders that still have pieces ready for dispatch.
  * If Tally shows more than OMS has ready, dispatch what OMS has and report the shortfall. Nothing is forced.
  * If a no-WO line fits work orders of more than one part, it is NOT guessed: it goes to the report.
  * Each posting goes through DispatchService.execute_dispatch, so all dispatch rules, the BSR gate,
    work order status, audit log and PO auto-close apply exactly as on the Dispatch screen.
  * Idempotent: every posting carries client_request_id TALLY-<yyyy-mm>-<voucher>-<WO>, so running the file
    again never dispatches the same voucher twice.
  * Tally voucher number is the invoice number; the dispatch date is the Tally date; the price per piece is
    taken from the matching Tally line (value / qty) when there is one, else OMS resolves it from the PO.
"""
import argparse
import datetime as dt
import os
import re
import sys
from collections import defaultdict
from typing import Dict, List, Optional, Tuple

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import openpyxl  # noqa: E402

WO_PAIR = re.compile(r"(WO-\d+)-(\d+)", re.I)
WO_BARE = re.compile(r"(WO-\d+)(?!\d|-\d)", re.I)  # a WO named without a quantity, e.g. "WO-18032"
CUSTOMER_STOP = {"ltd", "limited", "pvt", "private", "the", "co", "company", "india", "indian", "bangalore", "bengaluru",
                 "blore", "b", "lore", "and", "of", "division", "unit", "plant", "works", "inc", "llp", "p"}


# ---- parsing -------------------------------------------------------------------------------

def parse_register(path: str) -> List[dict]:
    ws = openpyxl.load_workbook(path, data_only=True).active
    vouchers: List[dict] = []
    cur = None
    header_seen = False
    for r in ws.iter_rows(values_only=True):
        if not header_seen:
            header_seen = (r[0] == "Date" and r[3] == "Voucher No.")
            continue
        date, particulars, vtype, vno, narration, order, _t, _o, _d, qty, value = (list(r) + [None] * 11)[:11]
        if particulars == "Grand Total":
            break
        if date is not None or vno:
            cur = {
                "date": date.date() if isinstance(date, dt.datetime) else None,
                "customer": (particulars or "").strip(), "type": vtype or "", "voucher": str(vno).strip(),
                "narration": (narration or "").strip(), "order": str(order or "").strip(), "qty": qty or 0, "value": value or 0, "lines": [],
            }
            vouchers.append(cur)
        elif cur is not None and (particulars or qty):
            cur["lines"].append({"item": str(particulars or "").strip(), "qty": int(qty or 0), "value": float(value or 0)})
    return [v for v in vouchers if v["voucher"]]


# ---- matching helpers ----------------------------------------------------------------------

def _alnum(s: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (s or "").upper())


def _tokens(s: str) -> set:
    return {t for t in re.findall(r"[a-z0-9]+", (s or "").lower()) if t not in CUSTOMER_STOP and len(t) > 1}


def customer_matches(tally_name: str, oms_name: str) -> bool:
    a, b = _tokens(tally_name), _tokens(oms_name)
    if not a or not b:
        return False
    return len(a & b) / min(len(a), len(b)) >= 0.5


def part_matches(item_text: str, queue_item) -> bool:
    item = _alnum(item_text)
    for cand in (queue_item.customer_part_number, queue_item.part_number, queue_item.part_name):
        c = _alnum(cand or "")
        if len(c) >= 5 and (c in item or item in c):
            return True
        first = re.split(r"[\s(]", (cand or "").strip(), maxsplit=1)[0]
        f = _alnum(first)
        if len(f) >= 6 and any(ch.isdigit() for ch in f) and f in item:  # a code like 1235013 or KM901142400285, not a word like BARREL
            return True
    return False


def po_matches(order_text: str, queue_item) -> bool:
    """Customer PO of the work order appears in the Tally 'Order No. & Date' text (e.g. '1000155839 dt.2-Nov-26')."""
    po = _alnum(getattr(queue_item, "customer_po", "") or "")
    text = _alnum(order_text or "")
    if len(po) < 5 or not text:
        return False
    parts = [_alnum(x) for x in re.split(r"[,;]", getattr(queue_item, "customer_po", "") or "") if len(_alnum(x)) >= 5]
    return any(x in text for x in (parts or [po]))


def _wo_sort_key(wo: str) -> int:
    m = re.search(r"(\d+)", wo)
    return int(m.group(1)) if m else 0


# ---- planning (pure: reads the queue, writes nothing) --------------------------------------

def build_plan(vouchers: List[dict], queue, posted_vouchers=frozenset()) -> Tuple[List[dict], List[dict]]:
    """posted_vouchers: voucher numbers this tool already posted. They are skipped whole, so a re-run can never
    dispatch the rest of a voucher a second time."""
    ready: Dict[str, int] = {q.wo_number: q.ready_for_dispatch_qty for q in queue}
    by_wo = {q.wo_number: q for q in queue}
    plan: List[dict] = []
    issues: List[dict] = []

    def price_for(v, q) -> Optional[float]:
        if q is None:
            return None
        hits = [l for l in v["lines"] if l["qty"] and part_matches(l["item"], q)]
        if hits:
            return round(sum(l["value"] for l in hits) / sum(l["qty"] for l in hits), 4)
        return round(v["lines"][0]["value"] / v["lines"][0]["qty"], 4) if len(v["lines"]) == 1 and v["lines"][0]["qty"] else None

    def post(v, wo, want, how, seq, price):
        have = ready.get(wo, 0)
        qty = max(min(want, have), 0)
        ready[wo] = have - qty
        plan.append({"voucher": v["voucher"], "date": v["date"], "customer": v["customer"], "wo": wo, "matched_by": how,
                     "tally_qty": want, "ready_qty": have, "dispatch_qty": qty, "shortfall": want - qty,
                     "unit_price": price, "client_request_id": f"TALLY-{v['date']:%Y-%m}-{v['voucher']}-{wo}-{seq}",
                     "status": "PLANNED" if qty else ("NOT IN DISPATCH QUEUE" if wo not in by_wo else "NOTHING READY")})

    for v in vouchers:
        if v["voucher"] in posted_vouchers:
            plan.append({"voucher": v["voucher"], "date": v["date"], "customer": v["customer"], "wo": "", "matched_by": "",
                         "tally_qty": v["qty"], "ready_qty": 0, "dispatch_qty": 0, "shortfall": 0, "unit_price": None,
                         "client_request_id": "", "status": "ALREADY POSTED"})
            continue
        if v["date"] is None:
            issues.append({"voucher": v["voucher"], "customer": v["customer"], "item": "", "qty": v["qty"], "why": "voucher has no date"})
            continue
        pairs = [(m.group(1).upper(), int(m.group(2))) for m in WO_PAIR.finditer(v["narration"])]
        if pairs:
            for i, (wo, qty) in enumerate(pairs, 1):
                post(v, wo, qty, "WO in narration", i, price_for(v, by_wo.get(wo)))
            continue
        bare = {m.group(1).upper() for m in WO_BARE.finditer(v["narration"])}
        for li, line in enumerate(v["lines"], 1):
            if bare:  # the narration names the WO(s) but not the quantity: use them, the line gives the quantity
                cands = [q for q in queue if q.wo_number in bare and ready.get(q.wo_number, 0) > 0
                         and (part_matches(line["item"], q) or len(bare) == 1)]
            else:
                cands = [q for q in queue if ready.get(q.wo_number, 0) > 0 and part_matches(line["item"], q)
                         and (customer_matches(v["customer"], q.customer_name) or po_matches(v.get("order", ""), q))]
                by_po = [q for q in cands if po_matches(v.get("order", ""), q)]
                if by_po:  # the PO on the voucher names these work orders: use only them
                    cands = by_po
            if not cands:
                issues.append({"voucher": v["voucher"], "customer": v["customer"], "item": line["item"], "qty": line["qty"],
                               "why": "no work order with pieces ready for this customer and part"})
                continue
            if len({q.part_number for q in cands}) > 1:
                issues.append({"voucher": v["voucher"], "customer": v["customer"], "item": line["item"], "qty": line["qty"],
                               "why": "fits more than one part (" + ", ".join(sorted({q.part_number for q in cands})) + "), not guessed"})
                continue
            need = line["qty"]
            price = round(line["value"] / line["qty"], 4) if line["qty"] else None
            for seq, q in enumerate(sorted(cands, key=lambda c: _wo_sort_key(c.wo_number)), 1):
                if need <= 0:
                    break
                take = min(need, ready[q.wo_number])
                post(v, q.wo_number, take, "WO in narration, qty from line" if bare else ("PO + part" if po_matches(v.get("order", ""), q) else "customer + part"), f"{li}{seq}", price)
                need -= take
            if need > 0:
                issues.append({"voucher": v["voucher"], "customer": v["customer"], "item": line["item"], "qty": need,
                               "why": "Tally shows more than OMS has ready; the rest was left out"})
    return plan, issues


def packable_queue(db):
    """Dispatch queue plus work orders whose pieces are still waiting to be packed (--pack).
    ready_for_dispatch_qty = ready + pending, so the plan can use pieces that packing will release."""
    from types import SimpleNamespace
    from app.models.packing import PackingRecord
    from app.services.dispatch_service import DispatchService

    base = {q.wo_number: q for q in DispatchService.get_dispatch_queue(db)}
    out = []
    for pr in db.query(PackingRecord).all():
        wo = pr.work_order
        if wo is None or ((pr.ready_for_dispatch_qty or 0) + (pr.pending_qty or 0)) <= 0:
            continue
        b = base.get(wo.wo_number)
        if b is None:
            order = wo.order
            b = SimpleNamespace(wo_number=wo.wo_number, customer_name=order.customer.name if order and order.customer else "",
                                part_number=order.part.part_number if order and order.part else "",
                                part_name=order.part.description if order and order.part else None,
                                customer_part_number=(order.customer_part_number if order else None) or None)
        pos = []
        try:
            from app.services.work_order_service import get_wo_oar_allocations
            allocs = get_wo_oar_allocations(db, wo)
            pos = [a.order.customer_po for a in allocs if a.order is not None and a.order.customer_po] or []
        except Exception:
            pos = []
        if not pos and wo.order is not None and wo.order.customer_po:
            pos = [wo.order.customer_po]
        out.append(SimpleNamespace(wo_number=b.wo_number, customer_name=b.customer_name, part_number=b.part_number,
                                   customer_po=", ".join(dict.fromkeys(pos)),
                                   part_name=b.part_name, customer_part_number=b.customer_part_number,
                                   ready_for_dispatch_qty=(pr.ready_for_dispatch_qty or 0) + (pr.pending_qty or 0),
                                   real_ready=pr.ready_for_dispatch_qty or 0))
    return out


# ---- apply ---------------------------------------------------------------------------------

def apply_plan(db, plan: List[dict], pack: bool = False) -> None:
    from fastapi import HTTPException
    from app.models.dispatch import Dispatch
    from app.schemas.dispatch import DispatchRequest
    from app.services.dispatch_service import DispatchService

    for p in plan:
        if p["status"] != "PLANNED":
            continue
        if db.query(Dispatch).filter(Dispatch.client_request_id == p["client_request_id"]).first():
            p["status"] = "ALREADY DISPATCHED"
            continue
        qty = p["dispatch_qty"]
        if pack:  # release the pieces that are still waiting to be packed (Packing / BSR) before dispatching
            from app.models.packing import PackingRecord
            from app.models.work_order import WorkOrder
            from app.schemas.packing import PackingUpdateRequest
            from app.services.packing_service import PackingService
            pr = db.query(PackingRecord).join(WorkOrder).filter(WorkOrder.wo_number == p["wo"]).first()
            need_pack = min(max(qty - (pr.ready_for_dispatch_qty or 0), 0), (pr.pending_qty or 0)) if pr else 0
            if need_pack > 0:
                try:
                    PackingService.update_packing(db, PackingUpdateRequest(
                        wo_number=p["wo"], packed_quantity=need_pack, remarks=f"Packed for Tally voucher {p['voucher']}",
                        client_request_id=f"TALLYPACK-{p['client_request_id']}"), None)
                    p["packed_first"] = need_pack
                except HTTPException as e:
                    db.rollback()
                    p["status"], p["dispatch_qty"] = f"PACKING REFUSED: {e.detail}"[:200], 0
                    p["shortfall"] = p["tally_qty"]
                    continue
        for _ in range(2):  # a second try only if the BSR gate allows fewer pieces than "ready"
            try:
                DispatchService.execute_dispatch(db, DispatchRequest(
                    wo_number=p["wo"], invoice_number=p["voucher"], dispatched_quantity=qty,
                    unit_price=p["unit_price"], payment_status="UNPAID", client_request_id=p["client_request_id"],
                    remarks=f"Tally sales voucher {p['voucher']} dated {p['date']:%d-%b-%Y} ({p['customer']})",
                ))
                d = db.query(Dispatch).filter(Dispatch.client_request_id == p["client_request_id"]).first()
                if d is not None:
                    d.dispatch_date = dt.datetime.combine(p["date"], dt.time(12, 0))
                    db.commit()
                p["dispatch_qty"], p["status"] = qty, ("PACKED + DISPATCHED" if p.get("packed_first") else "DISPATCHED")
                break
            except HTTPException as e:
                db.rollback()
                m = re.search(r"Only (\d+) pieces", str(e.detail))
                if m and 0 < int(m.group(1)) < qty:
                    qty = int(m.group(1))
                    continue
                p["status"], p["dispatch_qty"] = f"REFUSED: {e.detail}"[:200], 0
                break
        p["shortfall"] = p["tally_qty"] - p["dispatch_qty"]


# ---- report --------------------------------------------------------------------------------

def write_report(path: str, plan: List[dict], issues: List[dict], applied: bool) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Dispatches"
    ws.append(["Voucher", "Date", "Customer", "WO", "Matched by", "Tally qty", "Ready in OMS", "Dispatch qty", "Shortfall",
               "Unit price", "Status"])
    for p in plan:
        ws.append([p["voucher"], p["date"], p["customer"], p["wo"], p["matched_by"], p["tally_qty"], p["ready_qty"],
                   p["dispatch_qty"], p["shortfall"], p["unit_price"], p["status"]])
    w2 = wb.create_sheet("Not dispatched")
    w2.append(["Voucher", "Customer", "Item / WO", "Qty", "Why"])
    for i in issues:
        w2.append([i["voucher"], i["customer"], i["item"], i["qty"], i["why"]])
    for p in plan:
        if p["shortfall"] > 0:
            w2.append([p["voucher"], p["customer"], p["wo"], p["shortfall"], f"Tally {p['tally_qty']} vs ready {p['ready_qty']}: {p['status']}"])
    w3 = wb.create_sheet("Summary")
    n = sum(1 for p in plan if p["dispatch_qty"] > 0)
    w3.append(["Mode", "APPLIED" if applied else "DRY RUN (nothing written)"])
    w3.append(["Postings", n])
    w3.append(["Pieces dispatched" if applied else "Pieces to dispatch", sum(p["dispatch_qty"] for p in plan)])
    w3.append(["Pieces left out (shortfall)", sum(p["shortfall"] for p in plan)])
    w3.append(["Lines not matched", len(issues)])
    try:
        wb.save(path)
    except PermissionError:  # the old report is still open in Excel: save next to it under a new name
        base, ext = os.path.splitext(path)
        path = f"{base}_{dt.datetime.now():%H%M%S}{ext}"
        wb.save(path)
        print(f"The report file was open in Excel, so it was saved as {path}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file")
    ap.add_argument("--apply", action="store_true", help="really post the dispatches (default is a dry run)")
    ap.add_argument("--i-have-a-backup", action="store_true", help="required with --apply on a non-SQLite database")
    ap.add_argument("--pack", action="store_true", help="also pack pieces that are still waiting in Packing, then dispatch them")
    ap.add_argument("--report", default="tally_dispatch_report.xlsx")
    args = ap.parse_args()

    from app.core.config import redact_database_url, settings
    from app.core.database import SessionLocal
    from app.services.dispatch_service import DispatchService

    sqlite = settings.DATABASE_URL.startswith("sqlite")
    if args.apply and not sqlite and not args.i_have_a_backup:
        print("Refusing to write to a non-SQLite database without --i-have-a-backup (take a backup first).")
        return 2

    from app.models.dispatch import Dispatch
    from app.models.work_order import WorkOrder

    vouchers = parse_register(args.file)
    print(f"Database: {redact_database_url(settings.DATABASE_URL)}  ({'SQLite file, NOT Cloud SQL' if sqlite else 'PostgreSQL'})")
    db = SessionLocal()
    try:
        posted = {r[0] for r in db.query(Dispatch.invoice_number).filter(Dispatch.client_request_id.like("TALLY-%")).all()}
        queue = packable_queue(db) if args.pack else DispatchService.get_dispatch_queue(db)
        wo_in_db = {r[0] for r in db.query(WorkOrder.wo_number).all()}
        asked = {m.group(1).upper() for v in vouchers for m in WO_BARE.finditer(v["narration"]) } | {m.group(1).upper() for v in vouchers for m in WO_PAIR.finditer(v["narration"])}
        print(f"Dispatch queue: {len(queue)} work orders with pieces ready. Tally names {len(asked)} work orders, {len(asked & wo_in_db)} exist in this database.")
        if asked and len(asked & wo_in_db) < len(asked) / 2:
            print("WARNING: most work orders in the Tally file are not in this database. Check DATABASE_URL points at the right one.")
        plan, issues = build_plan(vouchers, queue, posted)
        if args.apply:
            apply_plan(db, plan, args.pack)
        write_report(args.report, plan, issues, args.apply)
    finally:
        db.close()

    done = sum(p["dispatch_qty"] for p in plan)
    print(f"{'APPLIED' if args.apply else 'DRY RUN'}: {len(vouchers)} vouchers, {sum(1 for p in plan if p['dispatch_qty'])} postings, "
          f"{done} pcs, {sum(p['shortfall'] for p in plan)} pcs short, {len(issues)} lines not matched. Report: {args.report}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
