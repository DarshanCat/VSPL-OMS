"""READ-ONLY check: where is every Final QA work order of one month in OMS?

    python scripts/final_qa_check.py "Final QA - Qty Entry .xlsx"                 # November 2026
    python scripts/final_qa_check.py "Final QA - Qty Entry .xlsx" --month 2026-10

It writes nothing to the database. It reads the "Final QA Data" sheet, keeps the rows of the month, adds the
rows of each work order together, and compares them with OMS (current stage, FI stage quantities, packing).
Every work order lands in one group:

  NOT IN OMS          the WO number is not in this database
  DISPATCHED          nothing left to do
  PACKING DONE        FI quantity is already posted and in packing / BSR: nothing to do
  AT FI               pieces are at FI: needs the FI entry (OK + rejected) and the move to Packing
  BEHIND FI           still at F1 / F2 / F3 / SP although Final QA has them: the earlier gates must be completed first
  CHECK               quantities disagree, or the WO is in a state this script does not know

Output: a short summary on screen and an Excel report with one sheet per group.
"""
import argparse
import datetime as dt
import os
import sys
from collections import OrderedDict, defaultdict

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import openpyxl  # noqa: E402

PRE_FI = ("F1", "F2", "F3", "SP")


def read_final_qa(path: str, year: int, month: int):
    ws = openpyxl.load_workbook(path, data_only=True, read_only=True)["Final QA Data"]
    per_wo = OrderedDict()
    for r in ws.iter_rows(min_row=2, values_only=True):
        r = list(r) + [None] * (14 - len(r))
        ts, oar, wo = r[0], r[1], str(r[2] or "").strip().upper()
        if not isinstance(ts, dt.datetime) or (ts.year, ts.month) != (year, month) or not wo.startswith("WO-"):
            continue
        num = lambda x: float(x) if isinstance(x, (int, float)) else 0.0
        d = per_wo.setdefault(wo, {"wo": wo, "oar": oar, "customer": r[4], "rows": 0, "received": 0.0, "fg": 0.0,
                                   "rejected": 0.0, "reasons": [], "defects": set(), "sheet_status": set(), "last": ts})
        d["rows"] += 1
        d["received"] += num(r[5])
        d["fg"] += num(r[6])
        d["rejected"] += num(r[9])
        if r[10]:
            d["reasons"].append(str(r[10]).strip())
        if r[11]:
            d["defects"].add(str(r[11]).strip())
        if r[7]:
            d["sheet_status"].add(str(r[7]).strip().upper())
        d["last"] = max(d["last"], ts)
    return per_wo


def classify(db, qa: dict) -> dict:
    from app.models.packing import PackingRecord
    from app.models.production_movement import StageWIP
    from app.models.work_order import WORoute, WorkOrder

    out = {"wo": qa["wo"], "oar": qa["oar"], "customer": qa["customer"], "sheet_rows": qa["rows"], "sheet_received": qa["received"],
           "sheet_fg": qa["fg"], "sheet_rejected": qa["rejected"], "sheet_status": "/".join(sorted(qa["sheet_status"])),
           "reasons": "; ".join(dict.fromkeys(qa["reasons"]))[:300], "oms_status": "", "oms_stage": "", "fi_entered": "", "fi_ok": "",
           "fi_rejected": "", "packed": "", "ready": "", "dispatched": "", "route": "", "group": "", "note": ""}
    wo = db.query(WorkOrder).filter(WorkOrder.wo_number == qa["wo"]).first()
    if wo is None:
        out.update(group="NOT IN OMS", note="WO number not found in this database")
        return out
    routes = [r.stage.upper() for r in db.query(WORoute).filter(WORoute.work_order_id == wo.id).order_by(WORoute.sequence).all()]
    wips = {w.stage.upper(): w for w in db.query(StageWIP).filter(StageWIP.work_order_id == wo.id).all()}
    pr = db.query(PackingRecord).filter(PackingRecord.work_order_id == wo.id).first()
    fi = wips.get("FI")
    out.update(oms_status=wo.status.value if wo.status else "", oms_stage=wo.current_stage or "", route=">".join(routes))
    if fi is not None:
        out.update(fi_entered=fi.ent_qty, fi_ok=fi.ok_qty, fi_rejected=fi.rejected_qty)
    if pr is not None:
        out.update(packed=pr.packed_qty, ready=pr.ready_for_dispatch_qty, dispatched=pr.dispatched_qty)

    stage = (wo.current_stage or "").upper()
    if (wo.status.value if wo.status else "") in ("dispatched", "closed") or (pr is not None and pr.status == "Fully-Dispatched"):
        out.update(group="DISPATCHED", note="already dispatched / closed in OMS")
    elif pr is not None and (pr.packed_qty or 0) > 0 and (fi is not None and (fi.ok_qty or 0) >= qa["fg"]):
        out.update(group="PACKING DONE", note="FI quantity already posted and packing has started")
    elif fi is not None and (fi.ent_qty or 0) > 0:
        grp, note = "AT FI", f"FI has {fi.ent_qty} entered, {fi.ok_qty} ok, {fi.rejected_qty} rejected; sheet says {qa['fg']:.0f} ok, {qa['rejected']:.0f} rejected"
        if abs((fi.ent_qty or 0) - qa["received"]) > 0.5:
            grp, note = "CHECK", f"FI received {fi.ent_qty} but the sheet says {qa['received']:.0f} received. " + note
        out.update(group=grp, note=note)
    elif stage in PRE_FI or any((wips.get(s) is not None and (wips[s].ent_qty or 0) > 0) for s in PRE_FI):
        out.update(group="BEHIND FI", note=f"OMS stage {stage or '?'}; Final QA already has {qa['fg']:.0f} ok / {qa['rejected']:.0f} rejected")
    else:
        out.update(group="CHECK", note=f"OMS stage {stage or '?'}, no FI quantity: unknown state")
    if abs(qa["received"] - qa["fg"] - qa["rejected"]) > 0.5 and out["group"] in ("AT FI", "BEHIND FI"):
        out["note"] += f" | sheet received {qa['received']:.0f} != ok + rejected"
    if qa["rows"] > 1:
        out["note"] += f" | {qa['rows']} sheet entries added together"
    return out


COLS = ["wo", "oar", "customer", "group", "note", "oms_status", "oms_stage", "route", "sheet_rows", "sheet_received", "sheet_fg",
        "sheet_rejected", "reasons", "sheet_status", "fi_entered", "fi_ok", "fi_rejected", "packed", "ready", "dispatched"]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file")
    ap.add_argument("--month", default="2026-11", help="YYYY-MM (default 2026-11)")
    ap.add_argument("--report", default="final_qa_check.xlsx")
    args = ap.parse_args()
    year, month = (int(x) for x in args.month.split("-"))

    from app.core.config import redact_database_url, settings
    from app.core.database import SessionLocal

    qa = read_final_qa(args.file, year, month)
    sqlite = settings.DATABASE_URL.startswith("sqlite")
    print(f"Database: {redact_database_url(settings.DATABASE_URL)}  ({'SQLite file, NOT Cloud SQL' if sqlite else 'PostgreSQL'})")
    print(f"Final QA rows of {args.month}: {sum(d['rows'] for d in qa.values())} on {len(qa)} work orders")
    db = SessionLocal()
    try:
        results = [classify(db, d) for d in qa.values()]
    finally:
        db.close()

    groups = defaultdict(list)
    for r in results:
        groups[r["group"]].append(r)
    wb = openpyxl.Workbook()
    summ = wb.active
    summ.title = "Summary"
    summ.append(["Group", "Work orders", "Sheet FG pcs", "Sheet rejected pcs"])
    for g in ("AT FI", "BEHIND FI", "PACKING DONE", "DISPATCHED", "CHECK", "NOT IN OMS"):
        rs = groups.get(g, [])
        summ.append([g, len(rs), sum(x["sheet_fg"] for x in rs), sum(x["sheet_rejected"] for x in rs)])
        ws = wb.create_sheet(g)
        ws.append(COLS)
        for x in rs:
            ws.append([x[c] for c in COLS])
        print(f"  {g:<13} {len(rs):>4} work orders")
    _save_ok(wb, args.report)
    if sqlite or len(groups.get("NOT IN OMS", [])) > len(results) / 2:
        print("WARNING: most work orders are not in this database. Check DATABASE_URL points at the right one.")
    return 0


def _save_ok(wb, path) -> None:
    try:
        wb.save(path)
        print(f"Report: {path}")
    except PermissionError:
        alt = os.path.splitext(path)[0] + f"_{dt.datetime.now():%H%M%S}.xlsx"
        wb.save(alt)
        print(f"The report file was open in Excel, so it was saved as {alt}")


if __name__ == "__main__":
    sys.exit(main())
