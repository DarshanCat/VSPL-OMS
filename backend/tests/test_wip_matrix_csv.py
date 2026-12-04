"""Stage-wise WIP matrix CSV: where the material is, OK pieces per stage, and vendor tracking."""
import csv
import io

from tests.test_setup_planning import env, mkwo  # noqa: F401
from app.models.vendor import VendorDispatch
from app.services.report_service import ReportService


def _rows(text):
    return list(csv.DictReader(io.StringIO(text)))


def test_wip_csv_shows_location_ok_qty_and_vendor_tracking(env):
    wo = mkwo(env, "WO-W1", qty=50, wip={"F1": (50, 30, 0, 0, 0), "F2": (20, 0, 0, 0, 20)})
    env.db.add(VendorDispatch(work_order_id=wo.id, dispatch_stage="F1", vendor_name="Acme Machining", dc_number="DC-2026-000777",
                              dispatched_qty=20, received_qty=5, scrap_qty=0, status="PARTIALLY_RECEIVED", source_state="UNPROCESSED",
                              target_return_stage="FI", process_name="Milling"))
    env.db.commit()
    r = next(x for x in _rows(ReportService.generate_wip_csv(env.db)) if x["WO Number"] == "WO-W1")
    assert r["F2"] == "20" and r["OK Qty F1"] == "30" and r["Total OK Qty"] == "30"
    assert "F2: 20 pcs" in r["Where is the material"] and "AT VENDOR Acme Machining (DC DC-2026-000777): 15 pcs" in r["Where is the material"]
    assert r["At Vendor (pcs)"] == "15" and r["Vendor"] == "Acme Machining" and r["Vendor DC No"] == "DC-2026-000777"
    assert r["Received Back (pcs)"] == "5" and r["Return Gate"] == "FI" and r["Vendor Process"] == "Milling"
    assert r["Part Description"] == "Flanged liner" and r["Customer"]


def test_wip_csv_row_without_vendor_has_empty_vendor_columns(env):
    mkwo(env, "WO-W2", qty=10, wip={"F1": (10, 0, 0, 10, 0)})
    r = next(x for x in _rows(ReportService.generate_wip_csv(env.db)) if x["WO Number"] == "WO-W2")
    assert r["At Vendor (pcs)"] == "0" and r["Vendor"] == "" and r["Days at Vendor"] == ""
