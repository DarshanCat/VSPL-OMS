"""Sales order status dashboard: buckets, sources never double-counted, value, access, export."""
import io
from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from tests.test_setup_planning import env, T, mkwo  # noqa: F401
from app.models.dispatch import Dispatch
from app.models.master_data import POLine, POMaster, ScheduleMaster, ScheduleStatus
from app.models.order import Order, OrderStatus
from app.services import sales_report_service as svc


def _order(env, po, qty, due, price_line=None, status=OrderStatus.ACCEPT, ref=None):
    o = Order(oar_number=ref or f"OAR-{po}", customer_id=env.cust.id, part_id=env.part.id, customer_po=po, po_qty=qty,
              delivery_date=due, status=status)
    env.db.add(o)
    env.db.commit()
    return o


def _po(env, number, qty, price, req):
    p = POMaster(po_number=number, customer_id=env.cust.id)
    env.db.add(p)
    env.db.flush()
    l = POLine(po_id=p.id, part_id=env.part.id, po_qty=qty, unit_price=price, line_total=qty * price, required_date=req)
    env.db.add(l)
    env.db.commit()
    return l


def test_buckets_follow_today_and_inr_grouping():
    b = svc.buckets_for(date(2026, 11, 26))
    assert [x["label"] for x in b] == ["Due up to Nov-2026", "Dec-2026 Delivery", "Jan-2027 Delivery", "Feb-2027 Delivery", "Beyond Feb-2027"]
    assert svc._inr(103509629) == "10,35,09,629" and svc._inr(999) == "999" and svc._inr(1536) == "1,536"
    assert svc._bucket_key(date(2026, 10, 1), b) == "DUE" and svc._bucket_key(date(2026, 11, 30), b) == "DUE"
    assert svc._bucket_key(date(2026, 12, 1), b) == "M1" and svc._bucket_key(date(2027, 3, 1), b) == "BEYOND"
    assert svc._bucket_key(None, b) == "NODATE"


def test_oar_pending_value_dispatch_and_po_price_matching(env):
    _po(env, "PO-A", 100, 50.0, date(2026, 12, 5))
    _order(env, "PO-A", 100, date(2026, 12, 10))                       # price found by PO number + customer + part
    o2 = _order(env, "PO-B", 10, date(2026, 11, 1))                    # no price anywhere
    _order(env, "PO-R", 10, date(2026, 11, 1), status=OrderStatus.REJECT)
    rep = svc.build_report(env.db, today=date(2026, 11, 26))
    by = {b["key"]: b for b in rep["buckets"]}
    assert by["M1"]["count"] == 1 and by["M1"]["value"] == 5000.0
    assert by["DUE"]["count"] == 1 and by["DUE"]["value"] == 0.0 and rep["no_price_count"] == 1
    assert rep["overdue"]["count"] == 1                                 # PO-B is past due; the rejected order is not counted
    # dispatch reduces pending
    wo = mkwo(env, "WO-D1", qty=100)
    wo.order_id = env.db.query(Order).filter(Order.customer_po == "PO-A").one().id
    env.db.add(Dispatch(work_order_id=wo.id, dispatched_qty=40, customer_po="PO-A"))
    env.db.commit()
    rep = svc.build_report(env.db, today=date(2026, 11, 26))
    assert {b["key"]: b for b in rep["buckets"]}["M1"]["value"] == 3000.0


def test_dispatch_of_a_merged_work_order_is_split_across_its_oars(env):
    from app.models.work_order import WorkOrderOARAllocation
    _po(env, "PO-M", 100, 10.0, date(2026, 12, 5))
    first = _order(env, "PO-M", 30, date(2026, 12, 1), ref="OAR-M1")      # due first
    second = _order(env, "PO-M", 70, date(2026, 12, 20), ref="OAR-M2")
    wo = mkwo(env, "WO-MERGED", qty=100)
    wo.order_id = second.id                                               # primary OAR is the later one
    env.db.add_all([WorkOrderOARAllocation(work_order_id=wo.id, order_id=first.id, allocated_qty=30),
                    WorkOrderOARAllocation(work_order_id=wo.id, order_id=second.id, allocated_qty=70)])
    env.db.add(Dispatch(work_order_id=wo.id, dispatched_qty=30, customer_po="PO-M"))
    env.db.commit()
    rep = svc.build_report(env.db, include=["OAR"], today=date(2026, 11, 26))
    m1 = {b["key"]: b for b in rep["buckets"]}["M1"]
    # 30 dispatched go to the OAR due first (30 pcs): it is fully dispatched and drops out; the 70-pc OAR is untouched
    assert (m1["count"], m1["value"]) == (1, 700.0), m1


def test_sources_are_never_double_counted(env):
    line = _po(env, "PO-C", 100, 10.0, date(2027, 1, 15))
    # nothing ordered yet: the PO line is the pending item
    rep = svc.build_report(env.db, today=date(2026, 11, 26))
    assert rep["by_source"]["PO_LINE"]["count"] == 1 and rep["by_source"]["OAR"]["count"] == 0
    _order(env, "PO-C", 60, date(2027, 1, 15))                          # now 60 are an OAR; 40 remain on the PO line
    rep = svc.build_report(env.db, today=date(2026, 11, 26))
    items = {i["source"]: i for i in rep["items"]}
    assert items["OAR"]["pending_qty"] == 60 and items["PO_LINE"]["pending_qty"] == 40
    assert rep["total"]["value"] == 1000.0
    _order(env, "PO-C", 40, date(2027, 1, 15), ref="OAR-PO-C2")
    rep = svc.build_report(env.db, today=date(2026, 11, 26))
    assert rep["by_source"]["PO_LINE"]["count"] == 0 and rep["total"]["value"] == 1000.0
    only = svc.build_report(env.db, include=["OAR"], today=date(2026, 11, 26))
    assert only["by_source"]["PO_LINE"]["count"] == 0


def test_schedules_without_oar_count_and_matched_ones_do_not(env):
    s1 = ScheduleMaster(schedule_number="SCH-1", customer_id=env.cust.id, part_id=env.part.id, scheduled_qty=20, unit_price=5.0,
                        total_value=100.0, required_date=date(2026, 12, 20), po_status=ScheduleStatus.AWAITING_PO)
    s2 = ScheduleMaster(schedule_number="SCH-2", customer_id=env.cust.id, part_id=env.part.id, scheduled_qty=20, unit_price=5.0,
                        total_value=100.0, required_date=date(2026, 12, 20), po_status=ScheduleStatus.MATCHED)
    env.db.add_all([s1, s2])
    env.db.commit()
    rep = svc.build_report(env.db, today=date(2026, 11, 26))
    assert rep["by_source"]["SCHEDULE"]["count"] == 1 and rep["total"]["value"] == 100.0


def test_export_workbook_has_dashboard_and_detail(env):
    _po(env, "PO-X", 10, 100.0, date(2026, 12, 5))
    wb = load_workbook(io.BytesIO(svc.export_report(env.db, today=date(2026, 11, 26))))
    ws = wb["Dashboard"]
    assert ws["A1"].value == "Sales Order Status" and "26 Nov 2026" in ws["A2"].value
    assert any(c.value == "TOTAL" for row in ws.iter_rows() for c in row)
    assert wb["Details"].max_row >= 2 and ws._charts


def test_bucket_split_by_source(env):
    _po(env, "PO-S", 10, 100.0, date(2026, 12, 5))
    rep = svc.build_report(env.db, today=date(2026, 11, 26))
    m1 = {b["key"]: b for b in rep["buckets"]}["M1"]
    assert m1["by_source"]["PO_LINE"] == {"count": 1, "value": 1000.0} and m1["by_source"]["OAR"]["count"] == 0


def test_schedule_report_and_export(env):
    def sch(no, status, qty, price, req):
        env.db.add(ScheduleMaster(schedule_number=no, customer_id=env.cust.id, part_id=env.part.id, scheduled_qty=qty, unit_price=price,
                                  total_value=qty * price, required_date=req, po_status=status))
    sch("S-1", ScheduleStatus.AWAITING_PO, 10, 100.0, date(2026, 11, 10))      # overdue
    sch("S-2", ScheduleStatus.SCHEDULED, 20, 50.0, date(2026, 12, 20))
    sch("S-3", ScheduleStatus.MATCHED, 99, 99.0, date(2026, 12, 20))           # converted: not open
    sch("S-4", ScheduleStatus.CANCELLED, 99, 99.0, date(2026, 12, 20))
    env.db.commit()
    r = svc.build_schedule_report(env.db, today=date(2026, 11, 26))
    assert r["total"] == {"count": 2, "value": 2000.0, "qty": 30}
    assert r["awaiting_po"] == {"count": 1, "value": 1000.0} and r["overdue"]["count"] == 1
    assert {x["status"]: x["count"] for x in r["status_split"]}["matched"] == 1
    wb = load_workbook(io.BytesIO(svc.export_schedule_report(env.db, today=date(2026, 11, 26))))
    assert wb["Dashboard"]["A1"].value == "Customer Schedule Status"


def test_part_description_is_in_the_report_and_the_excel(env):
    _po(env, "PO-D", 10, 100.0, date(2026, 12, 5))
    _order(env, "PO-E", 5, date(2026, 12, 6))
    rep = svc.build_report(env.db, today=date(2026, 11, 26))
    assert rep["items"] and all(i["description"] == "Flanged liner" for i in rep["items"])
    ws = load_workbook(io.BytesIO(svc.export_report(env.db, today=date(2026, 11, 26))))["Details"]
    heads = [c.value for c in ws[1]]
    assert heads[heads.index("Part") + 1] == "Part Description"
    assert ws.cell(2, heads.index("Part Description") + 1).value == "Flanged liner"


def test_customer_filter_and_one_sheet_per_customer(env):
    from app.models.order import Customer
    other = Customer(name="Other: Co/Ltd", customer_code="C2")
    env.db.add(other)
    env.db.commit()
    _order(env, "PO-1", 10, date(2026, 12, 6))
    o2 = _order(env, "PO-2", 7, date(2026, 12, 7))
    o2.customer_id = other.id
    env.db.commit()
    today = date(2026, 11, 26)
    full = svc.build_report(env.db, today=today)
    assert {c["customer"] for c in full["customers"]} == {"Cust", "Other: Co/Ltd"} and full["total"]["count"] == 2
    one = svc.build_report(env.db, today=today, customer="cust")      # case-insensitive
    assert one["total"]["count"] == 1 and one["customer"] == "cust" and len(one["customers"]) == 2   # the picker keeps every customer
    ws = load_workbook(io.BytesIO(svc.export_report(env.db, today=today, customer="Cust")))["Details"]
    assert ws.max_row == 2
    wb = load_workbook(io.BytesIO(svc.export_by_customer(env.db, today=today)))
    assert wb.sheetnames[:3] == ["Summary", "By month", "All open lines"] and len(wb.sheetnames) == 5
    assert "Other Co" in " ".join(wb.sheetnames).replace("Other CoLtd", "Other Co")   # unsafe sheet characters are dropped
    assert wb["Summary"].max_row == 7                      # header on row 4, two customers, then the all-customers total


def test_oar_flow_shows_generated_delivered_and_still_to_deliver(env):
    _po(env, "PO-F", 100, 50.0, date(2026, 12, 5))
    _order(env, "PO-F", 100, date(2026, 12, 10))
    f = svc.build_report(env.db, today=date(2026, 11, 26))["oar_flow"]
    assert f["generated"]["qty"] == 100 and f["generated"]["value"] == 5000.0
    assert f["delivered"]["qty"] == 0 and f["to_deliver"]["qty"] == 100
    other = 100    # the helper that makes a work order also makes its own 100-pc OAR (no price), which stays untouched below
    # a dispatch moves pieces and value from "still to deliver" to "delivered"; "generated" does not change
    wo = mkwo(env, "WO-F1", qty=100)
    wo.order_id = env.db.query(Order).filter(Order.customer_po == "PO-F").one().id
    env.db.add(Dispatch(work_order_id=wo.id, dispatched_qty=40, customer_po="PO-F"))
    env.db.commit()
    f = svc.build_report(env.db, today=date(2026, 11, 26))["oar_flow"]
    assert (f["generated"]["qty"], f["generated"]["value"]) == (100 + other, 5000.0)
    assert (f["delivered"]["qty"], f["delivered"]["value"]) == (40, 2000.0)
    assert (f["to_deliver"]["qty"], f["to_deliver"]["value"]) == (60 + other, 3000.0)
    # a fully delivered OAR leaves the pending list but still counts as generated and delivered
    env.db.add(Dispatch(work_order_id=wo.id, dispatched_qty=60, customer_po="PO-F"))
    env.db.commit()
    rep = svc.build_report(env.db, today=date(2026, 11, 26))
    assert rep["oar_flow"]["delivered"]["qty"] == 100 and rep["oar_flow"]["to_deliver"]["qty"] == other and rep["total"]["count"] == 1


def test_bda_oar_breakdown_per_customer_and_excel(env):
    """OAR done = accepted order still to dispatch; OAR pending = PO line / schedule pieces without an OAR. Same split as the OAR column."""
    from app.models.order import Customer
    today = date(2026, 11, 26)
    other = Customer(name="Beta Ltd", customer_code="C2")
    env.db.add(other)
    env.db.commit()
    _po(env, "PO-1", 100, 10.0, date(2026, 11, 1))                      # overdue line; 60 pcs go into an OAR, 40 stay on the line
    _order(env, "PO-1", 60, date(2026, 12, 20), ref="OAR-1")
    _po(env, "PO-2", 50, 20.0, date(2026, 12, 30))                      # no OAR at all
    p3 = POMaster(po_number="PO-3", customer_id=other.id)
    env.db.add(p3)
    env.db.flush()
    env.db.add(POLine(po_id=p3.id, part_id=env.part.id, po_qty=10, unit_price=100.0, line_total=1000.0, required_date=date(2026, 12, 1)))
    env.db.commit()
    rep = svc.build_report(env.db, today=today)
    rows = {r["customer"]: r for r in rep["oar_by_customer"]["rows"]}
    c = rows["Cust"]
    assert c["done"] == {"count": 1, "qty": 60, "value": 600.0, "overdue_count": 0, "overdue_value": 0.0, "pct_value": c["done"]["pct_value"]}
    # not done: 40 pcs left on PO-1 (400, overdue) + 50 pcs of PO-2 (1000)
    assert (c["not_done"]["count"], c["not_done"]["qty"], c["not_done"]["value"]) == (2, 90, 1400.0)
    assert (c["not_done"]["overdue_count"], c["not_done"]["overdue_value"]) == (1, 400.0)
    assert c["total"]["value"] == 2000.0 and c["done"]["pct_value"] == 30.0 and c["not_done"]["pct_value"] == 70.0
    assert c["oar_count"] == 1
    b = rows["Beta Ltd"]
    assert b["done"]["count"] == 0 and b["not_done"]["pct_value"] == 100.0 and b["not_done"]["value"] == 1000.0
    t = rep["oar_by_customer"]["total"]
    assert t["total"]["value"] == 3000.0 and t["done"]["value"] == 600.0 and t["not_done"]["value"] == 2400.0
    assert t["done"]["pct_value"] + t["not_done"]["pct_value"] == 100.0
    # totals agree with the existing OAR cards
    assert t["done"]["value"] == rep["oar"]["done"]["value"] and t["not_done"]["value"] == rep["oar"]["not_done"]["value"]
    # the detail rows carry the drill-down fields
    done = [i for i in rep["items"] if i["oar_done"]]
    assert [i["oar_number"] for i in done] == ["OAR-1"] and done[0]["oar_status"] == "Done"
    nd = [i for i in rep["items"] if not i["oar_done"] and i["customer"] == "Cust"]
    assert {i["po"]: (i["overdue"], i["oar_status"], i["oar_number"], i["line_no"]) for i in nd} == {
        "PO-1": (True, "Partly (60 of 100 pcs)", "", 1), "PO-2": (False, "Not done", "", 1)}
    # the source filter and the customer filter carry through
    assert svc.build_report(env.db, ["OAR"], today)["oar_by_customer"]["total"]["not_done"]["count"] == 0
    assert [r["customer"] for r in svc.build_report(env.db, today=today, customer="beta ltd")["oar_by_customer"]["rows"]] == ["Beta Ltd"]
    # Excel: same numbers as the screen
    wb = load_workbook(io.BytesIO(svc.export_by_customer(env.db, today=today)))
    sm = wb["Summary"]
    hdr = [x.value for x in sm[4]]
    assert hdr[4] == "OARs done (orders)" and hdr[7] == "OAR pending (lines)"
    cust = next(r for r in sm.iter_rows(min_row=5, values_only=True) if r[0] == "Cust")
    assert cust[3:10] == (2000.0, 1, 600.0, 0.3, 2, 1400.0, 0.7)
    tot = [x.value for x in sm[sm.max_row]]
    assert tot[0] == "All customers" and tot[3] == 3000.0 and tot[5] == 600.0 and tot[8] == 2400.0
    det = wb["All open lines"]
    assert det.max_row == 1 + len(rep["items"])
    dh = [x.value for x in det[1]]
    assert dh[:3] == ["Customer", "PO", "PO line"] and "OAR No." in dh and "Overdue" in dh
    rows_x = list(det.iter_rows(min_row=2, values_only=True))
    assert any(r[12] == "OAR-1" and r[13] == "Done" for r in rows_x)
    assert any(r[1] == "PO-1" and r[14] == "Overdue" and r[13].startswith("Partly") for r in rows_x)


def test_bda_oar_by_plan_month(env):
    """Month-wise split uses the revised commitment date, else the commitment date, else the delivery / required date."""
    today = date(2026, 11, 26)
    _po(env, "PO-1", 100, 10.0, date(2026, 11, 1))
    o1 = _order(env, "PO-1", 60, date(2026, 12, 20), ref="OAR-1")          # commitment Dec -> revised to Jan
    o1.commitment_date, o1.revised_commitment_date = date(2026, 12, 15), date(2027, 1, 10)
    _po(env, "PO-2", 50, 20.0, date(2026, 12, 30))
    _po(env, "PO-3", 30, 5.0, date(2027, 1, 5))
    o3 = _order(env, "PO-3", 30, date(2027, 3, 1), ref="OAR-3")             # commitment Dec, delivery date is later
    o3.commitment_date = date(2026, 12, 20)
    env.db.commit()
    rep = svc.build_report(env.db, today=today)
    cells = {(c["customer"], c["month"]): c for c in rep["oar_by_month"]}
    dec, jan, nov = cells[("Cust", "2026-12")], cells[("Cust", "2027-01")], cells[("Cust", "2026-11")]
    assert (dec["done"]["count"], dec["done"]["qty"], dec["done"]["value"]) == (1, 30, 150.0)        # OAR-3 by commitment date
    assert (dec["not_done"]["count"], dec["not_done"]["value"]) == (1, 1000.0)                          # PO-2 line, no OAR
    assert (jan["done"]["count"], jan["done"]["value"]) == (1, 600.0) and jan["not_done"]["count"] == 0  # OAR-1 by revised date
    assert (nov["done"]["count"], nov["not_done"]["count"], nov["not_done"]["value"]) == (0, 1, 400.0)   # PO-1 remainder
    allc = {c["month"]: c for c in rep["oar_by_month"] if c["customer"] is None}
    assert allc["2026-12"]["total"]["value"] == dec["total"]["value"] and set(allc) >= {"2026-11", "2026-12", "2027-01"}
    assert dec["done"]["pct_value"] + dec["not_done"]["pct_value"] == 100.0
    row = next(i for i in rep["items"] if i["oar_number"] == "OAR-1")
    assert (row["commitment_date"], row["revised_commitment_date"], row["plan_month"], row["plan_month_label"]) == ("2026-12-15", "2027-01-10", "2027-01", "Jan-2027")
    wb = load_workbook(io.BytesIO(svc.export_by_customer(env.db, today=today)))
    rows = [r for r in wb["By month"].iter_rows(min_row=3, values_only=True) if r[0] == "Cust"]
    assert [r[1] for r in rows] == ["Nov-2026", "Dec-2026", "Jan-2027"] and rows[2][5] == 1 and rows[2][7] == 600.0


def test_single_customer_excel_has_dates_beside_the_month(env):
    _po(env, "PO-1", 100, 10.0, date(2026, 11, 1))
    o = _order(env, "PO-1", 60, date(2026, 12, 20), ref="OAR-1")
    o.commitment_date, o.revised_commitment_date = date(2026, 12, 15), date(2027, 1, 10)
    env.db.commit()
    ws = load_workbook(io.BytesIO(svc.export_report(env.db, today=date(2026, 11, 26), customer="Cust")))["Details"]
    heads = [c.value for c in ws[1]]
    for h in ("Delivery Date", "Commitment Date", "Revised Commitment", "Plan Month", "Overdue", "PO line"):
        assert h in heads, h
    rows = {r[heads.index("Reference")]: r for r in ws.iter_rows(min_row=2, values_only=True)}
    r = rows["OAR-1"]
    assert r[heads.index("Commitment Date")].date() == date(2026, 12, 15) and r[heads.index("Revised Commitment")].date() == date(2027, 1, 10)
    assert r[heads.index("Plan Month")] == "Jan-2027" and r[heads.index("OAR")] == "Done"
    po = rows["PO-1"]
    assert po[heads.index("Commitment Date")] is None and po[heads.index("Overdue")] == "Overdue" and po[heads.index("Plan Month")] == "Nov-2026"
    assert ws.cell(2, heads.index("Commitment Date") + 1).number_format == "DD-MMM-YYYY"
