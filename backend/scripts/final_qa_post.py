"""Post the Final QA sheet (one month) into OMS: complete every gate up to FI, record FI, send to Packing.

    python scripts/final_qa_post.py "Final QA - Qty Entry .xlsx"            # DRY RUN: plan + report, writes nothing
    python scripts/final_qa_post.py "Final QA - Qty Entry .xlsx" --apply    # post it

Read scripts/final_qa_check.py first: it shows where each work order is. This script acts on the groups
AT FI and BEHIND FI only. Work orders that are already in Packing, dispatched, missing or marked CHECK are
reported and left alone.

Decisions (taken once, applied the same way to every work order)
  * Final QA is final: OK (FG) and rejected pieces are posted exactly as the sheet shows them (several sheet
    rows of one work order are added together). Rows still marked OPEN are posted too.
  * Gates before FI: the pieces Final QA received are passed through every gate that is still open
    (production entry for the gate, MRB approved by this script, move to the next gate).
  * FI: production entry with OK and rejected pieces, MRB approved, then OK pieces moved to Packing.
    Rejected pieces stay at FI as rejects and never enter Packing. Nothing is dispatched here.
  * MRB: every review this script creates is approved by --approver (default: the first active admin), with the
    note "Backfilled from Final QA sheet".
  * Reject reason: each rejection is classified FD (foundry) or MR (machining) and the original text is kept in
    the remarks. The defect code comes from the 19-type Rejection Master: the sheet's Defect Type or a clear
    word (UT, hardness, sand / slag inclusions, chunky graphite, sand cut); anything else is "Others".
  * Idempotent: every posting has a fixed client_request_id (FQA-<yyyymm>-<WO>-<step>), so a second run adds nothing.
  * On --apply the Rejection Master is first synced to the 19 types (the same sync the app does at start-up).
  * A work order that OMS refuses at any step is stopped there and reported; the others carry on.
"""
import argparse
import datetime as dt
import os
import re
import sys
import time
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import openpyxl  # noqa: E402

import final_qa_check as fq  # noqa: E402

NOTE = "Backfilled from Final QA sheet"
PRE_FI = ("F1", "F2", "F3", "SP")

FD_WORDS = ("FD", "UT", "HARD", "HARNESS", "SAND", "SLAG", "GRAPH", "SHRINK", "POROS", "BLOW", "PIN HOLE", "COLD SHUT", "CRACK",
            "INCLUSION", "EROSION")
MR_WORDS = ("MR", "COATING", "DENT", "SLOT", "NOGO", "NO GO", "GROOVE", "CHATTER", "MIX UP", "CR", "REWORK", "OPERATION", "DIMENSION")


def _has(text: str, words) -> bool:
    t = " " + re.sub(r"[^A-Z0-9 ]", " ", text.upper()) + " "
    return any((" " + w + " ") in t or (len(w) > 3 and w in t) for w in words)


def classify_rejection(reasons: str, defect_types: str):
    """-> (defect_code, 'FD' | 'MR' | 'FD+MR')"""
    text = f"{reasons} {defect_types}".strip()
    fd, mr = _has(text, FD_WORDS), _has(text, MR_WORDS)
    kind = "FD+MR" if fd and mr else ("MR" if mr else "FD")
    t = text.upper()
    specific = []
    for code, keys in (("DEF-INTERNAL-UT", (" UT ", "ULTRASON")), ("DEF-TEST-HARDNESS", ("HARDNESS", "HARNESS")),
                       ("DEF-SAND-INC", ("SAND INCLUSION",)), ("DEF-SLAG-INC", ("SLAG",)), ("DEF-CHUNKY-GRAPH", ("CHUNKY",)),
                       ("DEF-SAND-CUT", ("SAND CUT", "SAND EROSION"))):
        if any(k in f" {t} " for k in keys):
            specific.append(code)
    only_specific = len(specific) == 1 and not mr and not re.search(r"\bFD\b", t)
    return (specific[0] if only_specific else "DEF-OTHERS"), kind


def _wip(db, wo_id, stage):
    from app.models.production_movement import StageWIP
    return db.query(StageWIP).filter(StageWIP.work_order_id == wo_id, StageWIP.stage == stage).first()


def plan_wo(db, qa: dict, c: dict) -> list:
    """Steps for one work order, from today's OMS quantities. Pure: reads, never writes.
    Quantities are simulated step by step, so a gate sees the pieces the gate before it just passed on."""
    from app.models.work_order import WORoute, WorkOrder

    wo = db.query(WorkOrder).filter(WorkOrder.wo_number == qa["wo"]).first()
    routes = [r.stage.upper() for r in db.query(WORoute).filter(WORoute.work_order_id == wo.id).order_by(WORoute.sequence).all()]
    if "FI" not in routes:
        return [{"action": "STOP", "stage": "", "qty": 0, "note": "route has no FI"}]
    dest = "PACKING" if "PACKING" in routes else ("BSR" if "BSR" in routes else None)
    if dest is None:
        return [{"action": "STOP", "stage": "FI", "qty": 0, "note": "route has no Packing / BSR"}]
    received = int(round(qa["received"])) or int(round(qa["fg"] + qa["rejected"]))
    fg, rej = int(round(qa["fg"])), int(round(qa["rejected"]))

    sim = {}
    for s in routes:
        w = _wip(db, wo.id, s)
        sim[s] = {"ent": int(w.ent_qty or 0) if w else 0, "ok": int(w.ok_qty or 0) if w else 0,
                  "rej": int(w.rejected_qty or 0) if w else 0, "inproc": int(w.inproc_qty or 0) if w else 0,
                  "onhand": int(w.onhand_qty or 0) if w else 0}
    steps = []
    fi_at = routes.index("FI")
    for idx in range(fi_at):
        g = routes[idx]
        if g == "DISPATCH":
            continue
        nxt = routes[idx + 1]
        already = max(sim[s]["ent"] for s in routes[idx + 1: fi_at + 1])
        need = max(received - already, 0)
        if need == 0:
            continue
        add = min(max(need - sim[g]["onhand"], 0), sim[g]["inproc"])
        if add > 0:
            steps.append({"action": "PRODUCE", "stage": g, "qty": add, "rej": 0, "note": f"OK pieces at {g}"})
            steps.append({"action": "APPROVE MRB", "stage": g, "qty": 0, "note": NOTE})
            sim[g]["ok"] += add
            sim[g]["inproc"] -= add
            sim[g]["onhand"] += add
        move = min(need, sim[g]["onhand"])
        if move > 0:
            steps.append({"action": "MOVE", "stage": g, "to": nxt, "qty": move, "note": f"{g} -> {nxt}"})
            sim[g]["onhand"] -= move
            sim[nxt]["ent"] += move
            sim[nxt]["inproc"] += move
        if move < need:
            steps.append({"action": "SHORT", "stage": g, "qty": need - move, "note": f"only {move} of {need} can pass {g}"})
            return steps
    add_ok, add_rej = max(fg - sim["FI"]["ok"], 0), max(rej - sim["FI"]["rej"], 0)
    code, kind = classify_rejection("; ".join(dict.fromkeys(qa["reasons"])), "; ".join(sorted(qa.get("defects", ()))))
    if add_ok + add_rej > sim["FI"]["inproc"]:
        steps.append({"action": "SHORT", "stage": "FI", "qty": add_ok + add_rej - sim["FI"]["inproc"],
                      "note": f"FI has {sim['FI']['inproc']} pieces to inspect but the sheet posts {add_ok + add_rej}"})
        return steps
    if add_ok or add_rej:
        steps.append({"action": "PRODUCE", "stage": "FI", "qty": add_ok, "rej": add_rej, "defect": code if add_rej else None,
                      "note": f"FI: {add_ok} ok, {add_rej} rejected" + (f" [{kind}] {code}" if add_rej else "")})
        steps.append({"action": "APPROVE MRB", "stage": "FI", "qty": 0, "note": NOTE})
        sim["FI"]["ok"] += add_ok
        sim["FI"]["onhand"] += add_ok
    to_move = max(fg - sim[dest]["ent"], 0)
    if to_move:
        steps.append({"action": "MOVE", "stage": "FI", "to": dest, "qty": to_move, "note": f"FI -> {dest}"})
    return steps


def apply_wo(db, qa: dict, steps: list, approver) -> list:
    """Run the steps through OMS's own services. Returns one result per step; stops at the first refusal."""
    from fastapi import HTTPException
    from app.schemas.production import MovePartsRequest, RecordStageProductionRequest
    from app.services.mrb_service import MRBService
    from app.services.production_service import ProductionService

    blockers = [x for x in steps if x["action"] in ("SHORT", "STOP")]
    if blockers:  # all or nothing: a work order that cannot be completed is not posted at all
        return [f"SKIPPED, nothing posted: {blockers[0]['note']}"] + [""] * (len(steps) - 1)
    ym = f"{qa['last']:%Y%m}" if qa.get("last") else "x"
    reasons = "; ".join(dict.fromkeys(qa["reasons"]))
    code, kind = classify_rejection(reasons, "; ".join(sorted(qa.get("defects", ()))))
    results = []
    for n, s in enumerate(steps, 1):
        key = f"FQA-{ym}-{qa['wo']}-{n}"
        try:
            if s["action"] == "PRODUCE":
                remarks = f"{NOTE}." + (f" [{kind}] {reasons}"[:1500] if s.get("rej") else "")
                ProductionService.record_stage_production(db, RecordStageProductionRequest(
                    wo_number=qa["wo"], stage=s["stage"], good_qty=s["qty"], rejected_quantity=s.get("rej", 0),
                    defect_code=s.get("defect"), operator_name="Final QA backfill", remarks=remarks, client_request_id=key), approver)
            elif s["action"] == "APPROVE MRB":
                MRBService.approve_stage_reviews(db, qa["wo"], s["stage"], approver, NOTE)
            elif s["action"] == "MOVE":
                # reviews the floor created earlier may still be pending at this gate: pass them too (MRB is passed)
                MRBService.approve_stage_reviews(db, qa["wo"], s["stage"], approver, NOTE)
                ProductionService.move_parts(db, MovePartsRequest(
                    wo_number=qa["wo"], from_stage=s["stage"], to_stage=s["to"], quantity_moved=s["qty"],
                    operator_name="Final QA backfill", remarks=NOTE, client_request_id=key), approver)
            elif s["action"] in ("SHORT", "STOP"):
                results.append("NOT DONE: " + s["note"])
                break
            results.append("DONE")
        except HTTPException as e:
            db.rollback()
            results.append(f"REFUSED: {e.detail}"[:240])
            break
    return results


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file")
    ap.add_argument("--month", default="2026-11")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--i-have-a-backup", action="store_true")
    ap.add_argument("--approver", help="e-mail of the user the MRB approvals are made under (default: first active admin)")
    ap.add_argument("--report", default="final_qa_post.xlsx")
    ap.add_argument("--limit", type=int, help="post only the first N work orders that can be completed (trial run)")
    args = ap.parse_args()
    year, month = (int(x) for x in args.month.split("-"))

    from app.core.config import redact_database_url, settings
    from app.core.database import SessionLocal, engine
    from app.models.user import User, UserRole
    from sqlalchemy.exc import InterfaceError, OperationalError

    sqlite = settings.DATABASE_URL.startswith("sqlite")
    print(f"Database: {redact_database_url(settings.DATABASE_URL)}  ({'SQLite file, NOT Cloud SQL' if sqlite else 'PostgreSQL'})")
    if args.apply and not sqlite and not args.i_have_a_backup:
        print("Refusing to write to a non-SQLite database without --i-have-a-backup (take a backup first).")
        return 2

    qa_all = fq.read_final_qa(args.file, year, month)
    db = SessionLocal()
    rows, groups = [], defaultdict(int)
    try:
        approver = None
        if args.apply:
            q = db.query(User).filter(User.is_active.is_(True))
            approver = (q.filter(User.email == args.approver).first() if args.approver else q.filter(User.role == UserRole.ADMIN).first())
            if approver is None:
                print("No approver user found. Pass --approver <email>.")
                return 2
            from app.services.seed_service import _seed_default_rejection_types
            _seed_default_rejection_types(db)
            db.commit()
            print(f"Rejection Master synced to the 19 types. MRB approvals are made as {approver.email}.")
        taken = 0
        for qa in qa_all.values():
            if args.limit and taken >= args.limit:
                break
            c = steps = results = None
            for attempt in range(1, 5):  # the Cloud SQL connection can drop on a long run: reconnect and plan again
                try:
                    c = fq.classify(db, qa)
                    if c["group"] in ("AT FI", "BEHIND FI"):
                        steps = plan_wo(db, qa, c)
                        results = apply_wo(db, qa, steps, approver) if args.apply else [""] * len(steps)
                    break
                except (OperationalError, InterfaceError):
                    print(f"  connection lost at {qa['wo']} (try {attempt}/4), reconnecting ...")
                    try:
                        db.rollback()
                    except Exception:
                        pass
                    db.close()
                    engine.dispose()
                    time.sleep(5 * attempt)
                    db = SessionLocal()
                    if approver is not None:
                        approver = db.get(User, approver.id)
            else:
                rows.append([qa["wo"], "?", "-", "connection kept failing; run the script again", 0, "NOT DONE: connection"])
                continue
            groups[c["group"]] += 1
            if c["group"] not in ("AT FI", "BEHIND FI"):
                rows.append([qa["wo"], c["group"], "-", c["note"], 0, ""])
                continue
            if steps and not any(x["action"] in ("SHORT", "STOP") for x in steps):
                taken += 1  # a trial run only counts work orders it can really post
            for k, (s, r) in enumerate(zip(steps, results + [""] * (len(steps) - len(results))), 1):
                rows.append([qa["wo"], c["group"], f"{k}. {s['action']} {s.get('stage','')}", s["note"], s.get("qty", 0) + s.get("rej", 0), r])
    finally:
        db.close()

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Steps"
    ws.append(["WO", "Group", "Step", "Detail", "Pieces", "Result"])
    for r in rows:
        ws.append(r)
    done = sum(1 for r in rows if r[5] == "DONE")
    bad = sum(1 for r in rows if str(r[5]).startswith(("REFUSED", "NOT DONE", "SKIPPED")))
    s2 = wb.create_sheet("Summary")
    s2.append(["Mode", "APPLIED" if args.apply else "DRY RUN (nothing written)"])
    for g, n in sorted(groups.items()):
        s2.append([g, n])
    s2.append(["Steps done", done])
    s2.append(["Steps refused / not done", bad])
    fq._save_ok(wb, args.report)
    print(("APPLIED" if args.apply else "DRY RUN") + f": {dict(groups)} | steps planned {sum(1 for r in rows if r[2] != '-')}, done {done}, refused/not done {bad}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
