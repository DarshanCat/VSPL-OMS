"""Routing Master: strict workbook checks, review -> apply -> undo, hand mapping, lookups. Information only."""
import io
import os

import pytest
from fastapi import HTTPException
from openpyxl import Workbook
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
import app.models  # noqa: F401
from app.models.audit import AuditLog
from app.models.routing_master import RoutingFamilyStage, RoutingPartFamily, RoutingStage
from app.services import routing_master_service as svc

REAL = "/Users/Balu/Downloads/Routing_Master (1) (2).xlsx"


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    s = sessionmaker(bind=engine)()
    yield s
    s.close()


def book(mut=None, responsible=True):
    """A small consistent workbook. mut(sheets) may break it."""
    sh = {
        "Gate": [["Gate", "Gate Name", "Standard Order"], ["F1", "Casting", 1], ["F2", "Stage", 2], ["FI", "Final", 3], ["PACK", "Packing", 4], ["DISP", "Dispatch", 5]],
        "Family": [["Family Code", "Family", "Stage Count", "Gate Path"], ["FAM-001", "BLOCK", 5, "F1 > F2 >FI > PACK > DISP"], ["FAM-002", "REPEAT", 6, "F1 > FI > FI > PACK > DISP"]],
        "Stage": [["Stage Code", "Stage", "Default Responsible", "Default Mode", "Used In Routes", "Special Process", "Closes Gate"],
                  ["STG-001", "Casting", "Somebody", "IN-HOUSE", "Y", "N", None], ["STG-002", "Machining", "Somebody", None, "Y", "N", "F2"],
                  ["STG-003", "Final QA", "Somebody", "IN-HOUSE", "Y", "N", "FI"], ["STG-004", "Packing", "Somebody", "IN-HOUSE", "Y", "N", "PACK"],
                  ["STG-005", "Dispatch", "Somebody", "IN-HOUSE", "Y", "N", "DISP"]],
        "Family_Gate": [["Family Code", "Family", "Gate Seq", "Gate", "Occurrence", "Closing Stage", "Closing Seq"],
                        ["FAM-001", "BLOCK", 1, "F1", 1, "Casting", 1], ["FAM-001", "BLOCK", 2, "F2", 1, "Machining", 2], ["FAM-001", "BLOCK", 3, "FI", 1, "Final QA", 3],
                        ["FAM-001", "BLOCK", 4, "PACK", 1, "Packing", 4], ["FAM-001", "BLOCK", 5, "DISP", 1, "Dispatch", 5],
                        ["FAM-002", "REPEAT", 1, "F1", 1, "Casting", 1], ["FAM-002", "REPEAT", 2, "FI", 1, "Final QA", 2], ["FAM-002", "REPEAT", 3, "FI", 2, "Final QA", 3],
                        ["FAM-002", "REPEAT", 4, "PACK", 1, "Packing", 4], ["FAM-002", "REPEAT", 5, "DISP", 1, "Dispatch", 6]],
        "Family_Stage": [["Family Code", "Family", "Seq", "Stage Code", "Stage", "Gate Seq", "Gate", "Default Responsible", "Default Mode"],
                         ["FAM-001", "BLOCK", 1, "STG-001", "Casting", 1, "F1", "Somebody", "IN-HOUSE"], ["FAM-001", "BLOCK", 2, "STG-002", "Machining", 2, "F2", "Somebody", None],
                         ["FAM-001", "BLOCK", 3, "STG-003", "Final QA", 3, "FI", "Somebody", "IN-HOUSE"], ["FAM-001", "BLOCK", 4, "STG-004", "Packing", 4, "PACK", "Somebody", "IN-HOUSE"],
                         ["FAM-001", "BLOCK", 5, "STG-005", "Dispatch", 5, "DISP", "Somebody", "IN-HOUSE"],
                         ["FAM-002", "REPEAT", 1, "STG-001", "Casting", 1, "F1", "Somebody", "IN-HOUSE"], ["FAM-002", "REPEAT", 2, "STG-003", "Final QA", 2, "FI", "Somebody", "IN-HOUSE"],
                         ["FAM-002", "REPEAT", 3, "STG-003", "Final QA", 3, "FI", "Somebody", "IN-HOUSE"], ["FAM-002", "REPEAT", 4, "STG-004", "Packing", 4, "PACK", "Somebody", "IN-HOUSE"],
                         ["FAM-002", "REPEAT", 5, "STG-005", "Dispatch", 5, "DISP", "Somebody", "IN-HOUSE"], ["FAM-002", "REPEAT", 6, "STG-005", "Dispatch", 5, "DISP", "Somebody", "IN-HOUSE"]],
        "Part_Family": [["VSPL Part Unique Code", "Internal ID", "Customer Code", "Customer", "Customer Part Number", "Tool Assembly Code", "Part Status", "Family", "Family Code",
                         "Suggested Family", "Suggestion Basis", "Confidence", "Mapping Status"],
                        ["ACC1T5", "ACC1", "ACC", "Accutech", "H1", "T5", "Active", "BLOCK", "FAM-001", None, None, None, "MAPPED"],
                        ["ACC2T5", "ACC2", "ACC", "Accutech", "H2", "T5", "Active", None, None, "BLOCK", "similar name", "LOW", "SUGGESTED"]],
        "Exceptions": [["Type", "Key", "Detail", "Action Needed"], ["GATE_REPEATED", "REPEAT", "FI closes 2 times", "Confirm"]],
    }
    if mut:
        mut(sh)
    wb = Workbook(); wb.remove(wb.active)
    for name, rows in sh.items():
        ws = wb.create_sheet(name)
        for r in rows:
            if not responsible and name in ("Stage", "Family_Stage"):
                pass
            ws.append(r)
    out = io.BytesIO(); wb.save(out)
    return out.getvalue()


def test_good_file_checks_clean_and_applies(db):
    r = svc.check_upload(db, book(), "m.xlsx", None)
    assert r["errors"] == 0 and r["can_apply"] and r["status"] == "REVIEW"
    assert r["rows"]["Family_Stage"] == 11 and r["mapping_status"] == {"MAPPED": 1, "SUGGESTED": 1}
    assert any(i["level"] == "WARNING" and "closes 2 times" in i["message"] for i in r["issues"])      # repeated gate is explicit
    assert any(i["level"] == "INFO" and "Default Responsible" in i["message"] for i in r["issues"])
    assert db.query(RoutingStage).count() == 0                                                         # nothing saved before Apply
    a = svc.apply_import(db, r["id"], None)
    assert a["status"] == "APPLIED" and db.query(RoutingStage).count() == 5 and db.query(RoutingPartFamily).count() == 2


def test_default_responsible_and_default_mode_are_never_stored(db):
    for model in (RoutingStage, RoutingFamilyStage):
        assert not any("respons" in c.name or "mode" in c.name for c in model.__table__.columns)
    r = svc.check_upload(db, book(), "m.xlsx", None)
    assert any(i["level"] == "INFO" and "Default Mode" in i["message"] for i in r["issues"])
    svc.apply_import(db, svc.check_upload(db, book(), "m.xlsx", None)["id"], None)
    stored = str([vars(s) for s in db.query(RoutingStage).all()] + [vars(s) for s in db.query(RoutingFamilyStage).all()])
    assert "Somebody" not in stored and "IN-HOUSE" not in stored


def test_errors_block_apply(db):
    def mut(sh):
        sh["Family_Stage"][2][3] = "STG-999"                    # unknown stage code
        sh["Family"][1][2] = 9                                  # stage count mismatch
        sh["Part_Family"][1][12] = "MAPPED"; sh["Part_Family"][2][12] = "MAPPED"   # MAPPED without a family
    r = svc.check_upload(db, book(mut), "m.xlsx", None)
    msgs = " | ".join(i["message"] for i in r["issues"] if i["level"] == "ERROR")
    assert r["errors"] >= 3 and not r["can_apply"]
    assert "STG-999" in msgs and "Stage Count is 9" in msgs and "MAPPED but Family Code is empty" in msgs
    with pytest.raises(HTTPException) as e:
        svc.apply_import(db, r["id"], None)
    assert e.value.status_code == 409 and db.query(RoutingStage).count() == 0


def test_missing_sheet_and_column_are_reported(db):
    def mut(sh):
        del sh["Exceptions"]
        sh["Gate"][0][1] = "Name"
    r = svc.check_upload(db, book(mut), "m.xlsx", None)
    msgs = " | ".join(i["message"] for i in r["issues"] if i["level"] == "ERROR")
    assert "Sheet 'Exceptions' is missing" in msgs and "missing column(s): Gate Name" in msgs


def test_apply_once_undo_and_discard(db):
    r1 = svc.check_upload(db, book(), "one.xlsx", None)
    svc.apply_import(db, r1["id"], None)
    with pytest.raises(HTTPException):
        svc.apply_import(db, r1["id"], None)                    # already applied
    def mut(sh): sh["Part_Family"].append(["NEW1T1", "NEW1", "N", "New", "X", "T1", "Active", "BLOCK", "FAM-001", None, None, None, "MAPPED"])
    r2 = svc.check_upload(db, book(mut), "two.xlsx", None)
    svc.apply_import(db, r2["id"], None)
    assert db.query(RoutingPartFamily).count() == 3
    with pytest.raises(HTTPException):
        svc.undo_import(db, r1["id"], None)                     # only the latest can be undone
    svc.undo_import(db, r2["id"], None)
    assert db.query(RoutingPartFamily).count() == 2 and db.query(RoutingStage).count() == 5
    r3 = svc.check_upload(db, book(), "three.xlsx", None)
    d = svc.discard_import(db, r3["id"], None)
    assert d["status"] == "DISCARDED"


def test_map_part_by_hand_is_audited_and_warned_on_reimport(db):
    svc.apply_import(db, svc.check_upload(db, book(), "m.xlsx", None)["id"], None)
    out = svc.map_part(db, "ACC2T5", "FAM-001", None)
    assert out["mapping_status"] == "MAPPED"
    assert db.query(AuditLog).filter(AuditLog.action == "ROUTING_PART_MAPPED").count() == 1
    with pytest.raises(HTTPException):
        svc.map_part(db, "ACC2T5", "FAM-999", None)
    r = svc.check_upload(db, book(), "again.xlsx", None)
    assert any("mapped to a family by hand" in i["message"] for i in r["issues"])


def test_family_route_and_part_lookup(db):
    svc.apply_import(db, svc.check_upload(db, book(), "m.xlsx", None)["id"], None)
    fams = {f["family_code"]: f for f in svc.list_families(db)}
    assert fams["FAM-001"]["oms_route"] == ["F1", "F2", "FI", "PACKING", "DISPATCH"] and fams["FAM-001"]["usable_as_oms_route"]
    assert fams["FAM-002"]["oms_route"] is None and "more than once" in fams["FAM-002"]["route_issues"][0]
    route = svc.part_route(db, "ACC1")
    assert route["families"][0]["family_code"] == "FAM-001" and [s["stage"] for s in route["families"][0]["stages"]][0] == "Casting"
    assert svc.part_route(db, "ACC2")["unmapped_codes"] == []              # its Low suggestion was mapped automatically on Apply
    assert svc.part_route(db, "ACC2")["families"][0]["family_code"] == "FAM-001"


@pytest.mark.skipif(not os.path.exists(REAL), reason="the real Routing Master workbook is not on this machine")
def test_the_real_workbook_checks_clean_and_loads(db):
    r = svc.check_upload(db, open(REAL, "rb").read(), "Routing_Master.xlsx", None)
    assert r["errors"] == 0, [i for i in r["issues"] if i["level"] == "ERROR"][:5]
    assert r["rows"] == {"Gate": 7, "Family": 29, "Stage": 57, "Family_Gate": 171, "Family_Stage": 356, "Part_Family": 6059, "Exceptions": 25}
    svc.apply_import(db, r["id"], None)
    s = svc.summary(db)
    assert (s["gates"], s["stages"], s["families"], s["parts"], s["exceptions"]) == (7, 57, 29, 6059, 25)
    ms = s["mapping_status"]
    assert ms["MAPPED"] >= 3119 + 891 + 136 + 287 + 1400                       # file-mapped + every suggestion + the customer pattern
    assert ms.get("SUGGESTED", 0) == 0 and ms["NEEDS_REVIEW"] == 3 and ms["CONFLICT"] == 1   # flagged by the file: never automatic
    assert ms["UNMAPPED"] <= 135 and sum(ms.values()) == 6059                  # only parts of customers with no mapped part (or a tie) are left
    fams = {f["family_code"]: f for f in svc.list_families(db)}
    assert fams["FAM-001"]["oms_route"] == ["F1", "F2", "FI", "PACKING", "DISPATCH"]
    assert svc.part_route(db, "ACC1")["families"][0]["family_code"] == "FAM-001"


def _with_suggestions(sh):
    pf = sh["Part_Family"]
    pf.append(["HI1T1", "HI1", "H", "Hi", "X", "T1", "Active", None, None, "BLOCK", "Tool T1 shape = BLOCK", "High", "SUGGESTED"])
    pf.append(["ME1T1", "ME1", "H", "Hi", "X", "T1", "Active", None, None, "REPEAT", "Customer pattern: 8/8 of customer's mapped parts", "Medium", "SUGGESTED"])
    pf.append(["NOT1T1", "NOT1", "H", "Hi", "X", "T1", "Active", None, None, "NO SUCH FAMILY", "Tool", "High", "SUGGESTED"])
    pf.append(["OPEN1T1", "OPEN1", "Z", "Zed Customer", "X", "0", "Active", None, None, None, None, None, "UNMAPPED"])
    pf.append(["OPEN2T1", "OPEN2", "Z", "Zed Customer", "Y", "0", "Active", None, None, None, None, None, "UNMAPPED"])


def test_every_suggestion_is_mapped_on_apply_and_labelled(db):
    r = svc.check_upload(db, book(_with_suggestions), "m.xlsx", None)
    assert r["auto_map_preview"]["High"] == 1 and r["auto_map_preview"]["Medium"] == 1 and r["auto_map_preview"]["Low"] == 1
    assert any("not (or not uniquely)" in i["message"] for i in r["issues"])          # the unknown family is reported, not guessed
    a = svc.apply_import(db, r["id"], None)
    assert a["auto_mapped"]["suggestions"]["mapped"] == {"High": 1, "Medium": 1, "Low": 1} and a["auto_mapped"]["suggestions"]["skipped_no_unique_family"] == 1
    st = {p.part_code: p for p in db.query(RoutingPartFamily).all()}
    assert (st["HI1T1"].mapping_status, st["HI1T1"].family_code) == ("MAPPED", "FAM-001") and st["HI1T1"].mapped_by.startswith("Auto (High)")
    assert (st["ME1T1"].mapping_status, st["ME1T1"].family_code) == ("MAPPED", "FAM-002")
    assert st["ACC2T5"].mapping_status == "MAPPED" and st["ACC2T5"].mapped_by.startswith("Auto (Low)")
    assert st["NOT1T1"].mapping_status == "SUGGESTED"                                  # suggestion names no such family: not guessed
    assert st["OPEN1T1"].mapping_status == "UNMAPPED"                                  # its customer has no mapped part: nothing to go on
    r2 = svc.check_upload(db, book(), "again.xlsx", None)
    assert not any("mapped to a family by hand" in i["message"] for i in r2["issues"])  # auto mapping is not 'by hand'


def _customer_book(n_mapped, other=0):
    def mut(sh):
        pf = sh["Part_Family"]
        pf[:] = pf[:1]
        for i in range(n_mapped):
            pf.append([f"CU{i}T1", f"CU{i}", "C", "Cust", "X", "T1", "Active", "BLOCK", "FAM-001", None, None, None, "MAPPED"])
        for i in range(other):
            pf.append([f"OT{i}T1", f"OT{i}", "C", "Cust", "X", "T1", "Active", "REPEAT", "FAM-002", None, None, None, "MAPPED"])
        pf.append(["NEW1T1", "NEW1", "C", "Cust", "X", "0", "Active", None, None, None, None, None, "UNMAPPED"])
        pf.append(["FLAG1T1", "FLAG1", "C", "Cust", "X", "0", "Active", None, None, None, None, None, "NEEDS_REVIEW"])
    return mut


def test_customer_pattern_maps_parts_that_have_no_suggestion(db):
    svc.apply_import(db, svc.check_upload(db, book(_customer_book(6)), "m.xlsx", None)["id"], None)
    p = {x.part_code: x for x in db.query(RoutingPartFamily).all()}
    assert (p["NEW1T1"].mapping_status, p["NEW1T1"].family_code) == ("MAPPED", "FAM-001")
    assert p["NEW1T1"].mapped_by.startswith("Auto (Customer pattern):") and "6 of 6" in p["NEW1T1"].mapped_by
    assert p["FLAG1T1"].mapping_status == "NEEDS_REVIEW"                               # flagged by the file: never automatic
    assert {r["how"] for r in svc.list_parts(db, "NEW1", None, None, 10, 0)["rows"]} == {"AUTO_CUSTOMER"}
    assert svc.run_auto_map(db, ["High", "Medium", "Low"], None)["total"] == 0          # running it again changes nothing


def test_customer_pattern_weaker_and_ties(db):
    svc.apply_import(db, svc.check_upload(db, book(_customer_book(2)), "m.xlsx", None)["id"], None)    # 2 mapped parts: majority, but weaker
    p = {x.part_code: x for x in db.query(RoutingPartFamily).all()}
    assert p["NEW1T1"].mapped_by.startswith("Auto (Customer pattern, weaker)") and p["NEW1T1"].confidence == "Low"
    assert {r["how"] for r in svc.list_parts(db, "NEW1", None, None, 10, 0)["rows"]} == {"AUTO_CUSTOMER_WEAKER"}
    svc.apply_import(db, svc.check_upload(db, book(_customer_book(3, other=3)), "m2.xlsx", None)["id"], None)   # 3 vs 3: a tie
    assert db.query(RoutingPartFamily).filter(RoutingPartFamily.part_code == "NEW1T1").first().mapping_status == "UNMAPPED"


def test_bulk_map_is_guarded(db):
    svc.apply_import(db, svc.check_upload(db, book(_with_suggestions), "m.xlsx", None)["id"], None)
    with pytest.raises(HTTPException):
        svc.bulk_map(db, "FAM-001", None, None, 2, None)                                # nothing to search for
    assert svc.open_parts_count(db, "Zed", None) == 2
    with pytest.raises(HTTPException) as e:
        svc.bulk_map(db, "FAM-001", "Zed", None, 5, None)                               # wrong confirmed count
    assert e.value.status_code == 409 and db.query(RoutingPartFamily).filter(RoutingPartFamily.mapping_status == "MAPPED").count() == 4
    out = svc.bulk_map(db, "FAM-001", "Zed", None, 2, None)
    assert out["mapped"] == 2 and svc.open_parts_count(db, "Zed", None) == 0
    assert db.query(AuditLog).filter(AuditLog.action == "ROUTING_BULK_MAP").count() == 1


def test_stages_show_their_gate_from_the_family_routes(db):
    svc.apply_import(db, svc.check_upload(db, book(), "m.xlsx", None)["id"], None)
    st = {s["stage_code"]: s for s in svc.list_stages(db)}
    assert (st["STG-001"]["gate"], st["STG-002"]["gate"], st["STG-003"]["gate"], st["STG-004"]["gate"]) == ("F1", "F2", "FI", "PACK")
    assert st["STG-003"]["gates"] == [{"gate": "FI", "family_routes": 3}] and st["STG-003"]["mixed_gates"] is False
    assert [s["stage_code"] for s in svc.list_stages(db, gate="F2")] == ["STG-002"]
    assert svc.list_stages(db, gate="DISP")[0]["stage_code"] == "STG-005"


@pytest.mark.skipif(not os.path.exists(REAL), reason="the real Routing Master workbook is not on this machine")
def test_every_real_stage_that_is_used_has_a_gate(db):
    svc.apply_import(db, svc.check_upload(db, open(REAL, "rb").read(), "Routing_Master.xlsx", None)["id"], None)
    rows = svc.list_stages(db)
    used = [s for s in rows if s["family_routes"] > 0]
    assert len(rows) == 57 and all(s["gate"] for s in used) and all(s["gate"] is None for s in rows if s["family_routes"] == 0)
    by_code = {s["stage_code"]: s for s in rows}
    assert by_code["STG-001"]["gate"] == "F1" and by_code["STG-004"]["gate"] == "F1" and by_code["STG-010"]["gate"] == "F2"


def test_gates_list_shows_stage_and_family_counts(db):
    svc.apply_import(db, svc.check_upload(db, book(), "m.xlsx", None)["id"], None)
    g = {x["code"]: x for x in svc.list_gates(db)}
    assert [x["code"] for x in svc.list_gates(db)] == ["F1", "F2", "FI", "PACK", "DISP"]
    assert g["F1"]["stages"] == 1 and g["F1"]["family_routes"] == 2 and g["F2"]["family_routes"] == 1
    assert g["PACK"]["oms_stage"] == "PACKING" and g["DISP"]["oms_stage"] == "DISPATCH"
