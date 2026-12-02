"""Pack every piece still waiting in Packing for the work orders of one Final QA month.

    python scripts/pack_pending.py "Final QA - Qty Entry .xlsx"                         # DRY RUN: lists what would be packed
    python scripts/pack_pending.py "Final QA - Qty Entry .xlsx" --apply --i-have-a-backup

Uses OMS's own packing step (PackingService.update_packing): pending pieces become ready for dispatch.
Nothing is dispatched. Each packing has a fixed client_request_id, so a second run packs nothing twice.
"""
import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import openpyxl  # noqa: E402

import final_qa_check as fq  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file")
    ap.add_argument("--month", default="2026-11")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--i-have-a-backup", action="store_true")
    ap.add_argument("--report", default="pack_pending.xlsx")
    args = ap.parse_args()
    year, month = (int(x) for x in args.month.split("-"))

    from fastapi import HTTPException
    from sqlalchemy.exc import InterfaceError, OperationalError
    from app.core.config import redact_database_url, settings
    from app.core.database import SessionLocal, engine
    from app.models.packing import PackingRecord
    from app.models.work_order import WorkOrder
    from app.schemas.packing import PackingUpdateRequest
    from app.services.packing_service import PackingService

    sqlite = settings.DATABASE_URL.startswith("sqlite")
    print(f"Database: {redact_database_url(settings.DATABASE_URL)}  ({'SQLite file, NOT Cloud SQL' if sqlite else 'PostgreSQL'})")
    if args.apply and not sqlite and not args.i_have_a_backup:
        print("Refusing to write to a non-SQLite database without --i-have-a-backup (take a backup first).")
        return 2

    wos = list(fq.read_final_qa(args.file, year, month).keys())
    db = SessionLocal()
    rows, total_wo, total_pcs = [], 0, 0
    try:
        for wo_no in wos:
            for attempt in range(1, 5):
                try:
                    pr = (db.query(PackingRecord).join(WorkOrder).filter(WorkOrder.wo_number == wo_no).first())
                    pending = int(pr.pending_qty or 0) if pr else 0
                    if pending <= 0:
                        break
                    key = f"FQAPACK-{wo_no}-{int(pr.fi_approved_qty or 0)}"
                    status = "WOULD PACK"
                    if args.apply:
                        try:
                            PackingService.update_packing(db, PackingUpdateRequest(
                                wo_number=wo_no, packed_quantity=pending, remarks="Packed after Final QA backfill",
                                client_request_id=key), None)
                            status = "PACKED"
                        except HTTPException as e:
                            db.rollback()
                            status = f"REFUSED: {e.detail}"[:200]
                    rows.append([wo_no, pending, status])
                    if status in ("WOULD PACK", "PACKED"):
                        total_wo += 1
                        total_pcs += pending
                    break
                except (OperationalError, InterfaceError):
                    print(f"  connection lost at {wo_no} (try {attempt}/4), reconnecting ...")
                    try:
                        db.rollback()
                    except Exception:
                        pass
                    db.close()
                    engine.dispose()
                    time.sleep(5 * attempt)
                    db = SessionLocal()
    finally:
        db.close()

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["WO", "Pieces", "Result"])
    for r in rows:
        ws.append(r)
    fq._save_ok(wb, args.report)
    refused = sum(1 for r in rows if str(r[2]).startswith("REFUSED"))
    print(("APPLIED" if args.apply else "DRY RUN") + f": {total_wo} work orders, {total_pcs} pcs {'packed' if args.apply else 'to pack'}, {refused} refused")
    return 0


if __name__ == "__main__":
    sys.exit(main())
