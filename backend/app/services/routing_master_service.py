"""Routing Master service (docs/ROUTING_MASTER.md).

Flow, as in setup planning: upload the workbook -> CHECK (nothing is saved except the review record) -> REVIEW the result ->
APPLY (one transaction, the whole master is replaced or nothing is) -> optionally UNDO the latest applied import.
Information only: no other module reads these tables."""
import base64
import hashlib
import io
import json
import re
import zlib
from collections import Counter, defaultdict
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from fastapi import HTTPException, status
from openpyxl import load_workbook
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.audit import AuditLog
from app.models.routing_master import (
    RoutingException, RoutingFamily, RoutingFamilyGate, RoutingFamilyStage, RoutingGate, RoutingImport, RoutingPartFamily, RoutingStage,
)
from app.models.user import User

# ---------------------------------------------------------------------------------------------- the file format (explicit)
REQUIRED_HEADERS: Dict[str, List[str]] = {
    "Gate": ["Gate", "Gate Name", "Standard Order"],
    "Family": ["Family Code", "Family", "Stage Count", "Gate Path"],
    "Stage": ["Stage Code", "Stage", "Used In Routes", "Special Process", "Closes Gate"],
    "Family_Gate": ["Family Code", "Gate Seq", "Gate", "Occurrence", "Closing Stage", "Closing Seq"],
    "Family_Stage": ["Family Code", "Seq", "Stage Code", "Stage", "Gate Seq", "Gate"],
    "Part_Family": ["VSPL Part Unique Code", "Internal ID", "Customer Code", "Customer", "Customer Part Number", "Tool Assembly Code",
                    "Part Status", "Family", "Family Code", "Suggested Family", "Suggestion Basis", "Confidence", "Mapping Status"],
    "Exceptions": ["Type", "Key", "Detail", "Action Needed"],
}
# Columns that are deliberately never read or stored, even when the file has them (the mode is typed in by people when needed).
IGNORED_COLUMNS: Dict[str, List[str]] = {"Stage": ["Default Responsible", "Default Mode"], "Family_Stage": ["Default Responsible", "Default Mode"]}
MAPPING_STATUSES = {"MAPPED", "UNMAPPED", "SUGGESTED", "NEEDS_REVIEW", "CONFLICT"}
# How a master gate code maps to the stage code OMS work orders use. A gate with no entry here cannot be used as an OMS route.
# Automatic mapping on Apply, in this order (every automatically mapped part is labelled 'Auto (...)' and Undo restores everything):
#  1. the workbook's own suggestions: High (tool shape = BLOCK / CYLINDER from the Control Plan), Medium (customer pattern), Low;
#  2. for parts with no suggestion: the family most of the same customer's already-mapped parts are in (leave-one-out accuracy on the
#     workbook's mapped parts: 93.5% overall, 96.9% when the customer has 5+ mapped parts and 80%+ of them share the family).
# Never mapped automatically: parts flagged NEEDS_REVIEW or CONFLICT, ties, and customers with no mapped part at all.
AUTO_MAP_LEVELS = ("HIGH", "MEDIUM", "LOW")
CP_STRONG_SHARE, CP_STRONG_MIN = 0.8, 5
OMS_GATE_MAP = {"F1": "F1", "F2": "F2", "F3": "F3", "SP": "SP", "FI": "FI", "PACK": "PACKING", "DISP": "DISPATCH"}


def _bad(detail: str, code: int = status.HTTP_400_BAD_REQUEST) -> HTTPException:
    return HTTPException(status_code=code, detail=detail)


def _s(v: Any) -> Optional[str]:
    if v is None:
        return None
    t = re.sub(r"\s+", " ", str(v)).strip()
    return t or None


def _path(v: Any) -> Optional[str]:
    t = _s(v)
    return re.sub(r"\s*>\s*", " > ", t) if t else None


def _i(v: Any) -> Optional[int]:
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    try:
        f = float(v)
        return int(f) if f == int(f) else None
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------------------------- reading the workbook
def _read(content: bytes) -> Tuple[Dict[str, List[Dict[str, Any]]], List[Dict[str, Any]]]:
    """Returns ({sheet: [row dicts with '_row']}, file-level issues)."""
    issues: List[Dict[str, Any]] = []
    try:
        wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception:
        raise _bad("This is not a readable .xlsx workbook.")
    data: Dict[str, List[Dict[str, Any]]] = {}
    for sheet, headers in REQUIRED_HEADERS.items():
        if sheet not in wb.sheetnames:
            issues.append({"level": "ERROR", "sheet": sheet, "row": None, "key": None, "message": f"Sheet '{sheet}' is missing."})
            continue
        it = wb[sheet].iter_rows(values_only=True)
        head = next(it, None)
        names = [_s(c) for c in (head or [])]
        missing = [h for h in headers if h not in names]
        if missing:
            issues.append({"level": "ERROR", "sheet": sheet, "row": 1, "key": None,
                           "message": f"Sheet '{sheet}' is missing column(s): {', '.join(missing)}."})
            continue
        ignored = [c for c in IGNORED_COLUMNS.get(sheet, []) if c in names]
        if ignored:
            issues.append({"level": "INFO", "sheet": sheet, "row": 1, "key": None,
                           "message": f"Column(s) {', '.join(ignored)} in '{sheet}' are ignored and not stored."})
        rows = []
        for n, r in enumerate(it, start=2):
            if not any(v is not None and str(v).strip() != "" for v in r):
                continue
            d = {names[i]: r[i] for i in range(min(len(names), len(r))) if names[i] in headers}
            d["_row"] = n
            rows.append(d)
        data[sheet] = rows
    return data, issues


# ---------------------------------------------------------------------------------------------- checking
def _check(data: Dict[str, List[Dict[str, Any]]], issues: List[Dict[str, Any]]) -> Dict[str, Any]:
    def add(level, sheet, row, key, msg):
        issues.append({"level": level, "sheet": sheet, "row": row, "key": key, "message": msg})

    def unique(sheet, col, rows):
        seen: Dict[Any, int] = {}
        for r in rows:
            k = _s(r.get(col))
            if k is None:
                add("ERROR", sheet, r["_row"], None, f"{col} is empty.")
                continue
            if k in seen:
                add("ERROR", sheet, r["_row"], k, f"{col} '{k}' repeats (first on row {seen[k]}).")
            else:
                seen[k] = r["_row"]
        return seen

    if any(s not in data for s in REQUIRED_HEADERS):
        return {}
    gates = {_s(r["Gate"]): r for r in data["Gate"]}
    unique("Gate", "Gate", data["Gate"])
    orders = Counter(_i(r["Standard Order"]) for r in data["Gate"])
    for r in data["Gate"]:
        if _i(r["Standard Order"]) is None:
            add("ERROR", "Gate", r["_row"], _s(r["Gate"]), "Standard Order must be a whole number.")
        elif orders[_i(r["Standard Order"])] > 1:
            add("ERROR", "Gate", r["_row"], _s(r["Gate"]), f"Standard Order {_i(r['Standard Order'])} is used by more than one gate.")

    stages = unique("Stage", "Stage Code", data["Stage"])
    stage_names = {_s(r["Stage Code"]): _s(r["Stage"]) for r in data["Stage"]}
    for r in data["Stage"]:
        k = _s(r["Stage Code"])
        if not _s(r["Stage"]):
            add("ERROR", "Stage", r["_row"], k, "Stage name is empty.")
        for col in ("Used In Routes", "Special Process"):
            if (_s(r[col]) or "").upper() not in ("Y", "N"):
                add("ERROR", "Stage", r["_row"], k, f"{col} must be Y or N.")
        cg = _s(r["Closes Gate"])
        if cg and cg not in gates:
            add("ERROR", "Stage", r["_row"], k, f"Closes Gate '{cg}' is not in the Gate sheet.")

    families = unique("Family", "Family Code", data["Family"])
    name_count = Counter(_s(r["Family"]) for r in data["Family"])
    for r in data["Family"]:
        k = _s(r["Family Code"])
        if not _s(r["Family"]):
            add("ERROR", "Family", r["_row"], k, "Family name is empty.")
        elif name_count[_s(r["Family"])] > 1:
            add("WARNING", "Family", r["_row"], k, f"Family name '{_s(r['Family'])}' is used by more than one family code.")
        if _i(r["Stage Count"]) is None or _i(r["Stage Count"]) < 0:
            add("ERROR", "Family", r["_row"], k, "Stage Count must be a whole number.")

    fam_gates: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    seen_fg = set()
    for r in data["Family_Gate"]:
        fc, g = _s(r["Family Code"]), _s(r["Gate"])
        if fc not in families:
            add("ERROR", "Family_Gate", r["_row"], fc, f"Family Code '{fc}' is not in the Family sheet.")
            continue
        if g not in gates:
            add("ERROR", "Family_Gate", r["_row"], fc, f"Gate '{g}' is not in the Gate sheet.")
        seq, occ = _i(r["Gate Seq"]), _i(r["Occurrence"])
        if seq is None or occ is None or occ < 1:
            add("ERROR", "Family_Gate", r["_row"], fc, "Gate Seq and Occurrence must be whole numbers (Occurrence from 1).")
            continue
        if (fc, seq) in seen_fg:
            add("ERROR", "Family_Gate", r["_row"], fc, f"Gate Seq {seq} repeats for {fc}.")
        seen_fg.add((fc, seq))
        if occ > 1:
            add("WARNING", "Family_Gate", r["_row"], fc, f"{g} closes {occ} times in this family's route; an OMS route lists each gate once.")
        fam_gates[fc].append({"seq": seq, "gate": g, "row": r["_row"], "closing_seq": _i(r["Closing Seq"])})

    fam_stages: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    seen_fs = set()
    for r in data["Family_Stage"]:
        fc, sc = _s(r["Family Code"]), _s(r["Stage Code"])
        if fc not in families:
            add("ERROR", "Family_Stage", r["_row"], fc, f"Family Code '{fc}' is not in the Family sheet.")
            continue
        if sc not in stages:
            add("ERROR", "Family_Stage", r["_row"], fc, f"Stage Code '{sc}' is not in the Stage sheet.")
        seq, gseq, g = _i(r["Seq"]), _i(r["Gate Seq"]), _s(r["Gate"])
        if seq is None or gseq is None:
            add("ERROR", "Family_Stage", r["_row"], fc, "Seq and Gate Seq must be whole numbers.")
            continue
        if (fc, seq) in seen_fs:
            add("ERROR", "Family_Stage", r["_row"], fc, f"Seq {seq} repeats for {fc}.")
        seen_fs.add((fc, seq))
        gate_row = next((x for x in fam_gates.get(fc, []) if x["seq"] == gseq), None)
        if gate_row is None:
            add("ERROR", "Family_Stage", r["_row"], fc, f"Gate Seq {gseq} has no row in Family_Gate for {fc}.")
        elif gate_row["gate"] != g:
            add("ERROR", "Family_Stage", r["_row"], fc, f"Gate '{g}' does not match Family_Gate (Gate Seq {gseq} is {gate_row['gate']}).")
        if sc in stage_names and _s(r["Stage"]) != stage_names[sc]:
            add("WARNING", "Family_Stage", r["_row"], fc, f"Stage name '{_s(r['Stage'])}' differs from the Stage sheet ('{stage_names[sc]}').")
        fam_stages[fc].append({"seq": seq, "gate_seq": gseq})

    for r in data["Family"]:
        fc = _s(r["Family Code"])
        if fc not in families:
            continue
        if not fam_gates.get(fc):
            add("ERROR", "Family", r["_row"], fc, "The family has no gates in Family_Gate.")
        if not fam_stages.get(fc):
            add("ERROR", "Family", r["_row"], fc, "The family has no stages in Family_Stage.")
        elif _i(r["Stage Count"]) is not None and _i(r["Stage Count"]) != len(fam_stages[fc]):
            add("ERROR", "Family", r["_row"], fc, f"Stage Count is {_i(r['Stage Count'])} but Family_Stage has {len(fam_stages[fc])} rows.")
        seqs = {x["seq"] for x in fam_stages.get(fc, [])}
        for gdef in fam_gates.get(fc, []):
            if gdef["closing_seq"] is not None and gdef["closing_seq"] not in seqs:
                add("ERROR", "Family_Gate", gdef["row"], fc, f"Closing Seq {gdef['closing_seq']} is not a stage of {fc}.")
        want = " > ".join(x["gate"] for x in sorted(fam_gates.get(fc, []), key=lambda x: x["seq"]))
        have = _path(r["Gate Path"]) or ""
        if want and have and want != have:
            add("WARNING", "Family", r["_row"], fc, f"Gate Path '{have}' differs from the gates in Family_Gate ('{want}').")

    unused = {sc for sc, r in ((_s(x["Stage Code"]), x) for x in data["Stage"]) if (_s(r["Used In Routes"]) or "").upper() == "N"}
    used_codes = {_s(r["Stage Code"]) for r in data["Family_Stage"]}
    for sc in sorted(unused & used_codes):
        add("WARNING", "Stage", None, sc, f"Stage {sc} is marked Used In Routes = N but appears in a family's route.")

    parts = unique("Part_Family", "VSPL Part Unique Code", data["Part_Family"])
    for r in data["Part_Family"]:
        k = _s(r["VSPL Part Unique Code"])
        fcode, st = _s(r["Family Code"]), (_s(r["Mapping Status"]) or "").upper()
        if st not in MAPPING_STATUSES:
            add("ERROR", "Part_Family", r["_row"], k, f"Mapping Status '{_s(r['Mapping Status'])}' must be one of {', '.join(sorted(MAPPING_STATUSES))}.")
        if fcode and fcode not in families:
            add("ERROR", "Part_Family", r["_row"], k, f"Family Code '{fcode}' is not in the Family sheet.")
        if st == "MAPPED" and not fcode:
            add("ERROR", "Part_Family", r["_row"], k, "Mapping Status is MAPPED but Family Code is empty.")
        if fcode and fcode in families:
            fam_name = _s(next(x["Family"] for x in data["Family"] if _s(x["Family Code"]) == fcode))
            if _s(r["Family"]) and _s(r["Family"]) != fam_name:
                add("WARNING", "Part_Family", r["_row"], k, f"Family '{_s(r['Family'])}' differs from the Family sheet name for {fcode} ('{fam_name}').")
    return {"gates": len(gates), "stages": len(stages), "families": len(families), "parts": len(parts)}


def check_upload(db: Session, content: bytes, file_name: str, user: Optional[User]) -> Dict[str, Any]:
    if not content:
        raise _bad("The file is empty.")
    data, issues = _read(content)
    _check(data, issues)
    by_hand = (db.query(func.count(RoutingPartFamily.id))
               .filter(RoutingPartFamily.mapped_by.isnot(None), ~RoutingPartFamily.mapped_by.like("Auto%")).scalar() or 0)
    if by_hand:
        issues.append({"level": "WARNING", "sheet": "Part_Family", "row": None, "key": None,
                       "message": f"{by_hand} part(s) were mapped to a family by hand on screen; applying this file replaces those mappings with the file's."})
    counts = {k: len(v) for k, v in data.items() if k != "Summary"}
    status_counts = Counter((_s(r["Mapping Status"]) or "").upper() for r in data.get("Part_Family", []))
    names = Counter((_s(r["Family"]) or "").upper() for r in data.get("Family", []))
    preview: Counter = Counter()
    unresolved = 0
    for r in data.get("Part_Family", []):
        if (_s(r["Mapping Status"]) or "").upper() != "SUGGESTED":
            continue
        lvl = (_s(r["Confidence"]) or "").upper()
        if lvl in AUTO_MAP_LEVELS:
            if names.get((_s(r["Suggested Family"]) or "").upper()) == 1:
                preview[lvl.title()] += 1
            else:
                unresolved += 1
    if unresolved:
        issues.append({"level": "WARNING", "sheet": "Part_Family", "row": None, "key": None,
                       "message": f"{unresolved} suggestion(s) name a family that is not (or not uniquely) in the Family sheet; they will not be mapped automatically."})
    train: Dict[str, Counter] = defaultdict(Counter)
    cands = []
    for r in data.get("Part_Family", []):
        stt, lvl, cust = (_s(r["Mapping Status"]) or "").upper(), (_s(r["Confidence"]) or "").upper(), _s(r["Customer"]) or ""
        fam_name = None
        if stt == "MAPPED":
            fam_name = _s(r["Family"])
        elif stt == "SUGGESTED" and lvl in ("HIGH", "MEDIUM"):
            fam_name = _s(r["Suggested Family"])
        if fam_name:
            train[cust][fam_name] += 1
        elif stt == "UNMAPPED":
            cands.append(cust)
    plan = _customer_plan(train, cands)
    if plan["strong"] or plan["weaker"]:
        preview["Customer pattern"] = plan["strong"]
        preview["Customer majority (weaker)"] = plan["weaker"]
    errors = sum(1 for i in issues if i["level"] == "ERROR")
    warnings = sum(1 for i in issues if i["level"] == "WARNING")
    imp = RoutingImport(file_name=file_name, file_hash=hashlib.sha256(content).hexdigest(), file_content=base64.b64encode(content).decode(),
                        uploaded_by=(getattr(user, "full_name", None) or getattr(user, "email", None)), status="REVIEW",
                        counts=json.dumps({"rows": counts, "mapping_status": dict(status_counts), "auto_map_preview": dict(preview)}), error_count=errors, warning_count=warnings,
                        issues=json.dumps(issues))
    db.add(imp)
    db.commit()
    return import_to_dict(imp)


def import_to_dict(imp: RoutingImport, with_issues: bool = True) -> Dict[str, Any]:
    c = json.loads(imp.counts or "{}")
    out = {"id": str(imp.id), "file_name": imp.file_name, "status": imp.status, "uploaded_by": imp.uploaded_by,
           "uploaded_at": imp.uploaded_at.isoformat() if imp.uploaded_at else None, "errors": imp.error_count, "warnings": imp.warning_count,
           "rows": c.get("rows", {}), "mapping_status": c.get("mapping_status", {}), "auto_map_preview": c.get("auto_map_preview", {}), "auto_mapped": c.get("auto_mapped"), "can_apply": imp.status == "REVIEW" and imp.error_count == 0,
           "applied_at": imp.applied_at.isoformat() if imp.applied_at else None, "applied_by": imp.applied_by,
           "ignored_columns": IGNORED_COLUMNS}
    if with_issues:
        out["issues"] = json.loads(imp.issues or "[]")
    return out


def get_import(db: Session, import_id: str, lock: bool = False) -> RoutingImport:
    q = db.query(RoutingImport).filter(RoutingImport.id == import_id)
    imp = (q.with_for_update() if lock else q).first()
    if imp is None:
        raise _bad("Import not found.", status.HTTP_404_NOT_FOUND)
    return imp


def list_imports(db: Session) -> List[Dict[str, Any]]:
    return [import_to_dict(i, with_issues=False) for i in db.query(RoutingImport).order_by(RoutingImport.uploaded_at.desc()).limit(30).all()]


# ---------------------------------------------------------------------------------------------- snapshot (for Undo)
_TABLES = [("gates", RoutingGate), ("stages", RoutingStage), ("families", RoutingFamily), ("family_gates", RoutingFamilyGate),
           ("family_stages", RoutingFamilyStage), ("parts", RoutingPartFamily), ("exceptions", RoutingException)]


def _snapshot(db: Session) -> str:
    out: Dict[str, List[Dict[str, Any]]] = {}
    for name, model in _TABLES:
        rows = []
        for r in db.query(model).all():
            d = {}
            for c in model.__table__.columns:
                v = getattr(r, c.key)
                d[c.key] = v.isoformat() if isinstance(v, datetime) else (str(v) if (c.type.__class__.__name__ == "GUID" and v is not None) else v)
            rows.append(d)
        out[name] = rows
    return base64.b64encode(zlib.compress(json.dumps(out).encode())).decode()


def _wipe(db: Session) -> None:
    for _, model in reversed(_TABLES):
        db.query(model).delete(synchronize_session=False)
    db.flush()


def _restore(db: Session, snap: str) -> None:
    import uuid
    out = json.loads(zlib.decompress(base64.b64decode(snap)).decode())
    for name, model in _TABLES:
        for d in out.get(name, []):
            vals = {}
            for c in model.__table__.columns:
                v = d.get(c.key)
                if v is not None and c.type.__class__.__name__ == "GUID":
                    v = uuid.UUID(v)
                if v is not None and c.key == "mapped_at":
                    v = datetime.fromisoformat(v)
                vals[c.key] = v
            db.add(model(**vals))
        db.flush()


# ---------------------------------------------------------------------------------------------- apply / discard / undo
def apply_import(db: Session, import_id: str, user: Optional[User]) -> Dict[str, Any]:
    imp = get_import(db, import_id, lock=True)
    if imp.status != "REVIEW":
        raise _bad(f"This import is {imp.status}; only an import in REVIEW can be applied.", status.HTTP_409_CONFLICT)
    if imp.error_count:
        raise _bad(f"The file has {imp.error_count} error(s); fix them and upload again.", status.HTTP_409_CONFLICT)
    content = base64.b64decode(imp.file_content or "")
    data, issues = _read(content)             # read and check again: what is applied is exactly what was checked
    _check(data, issues)
    if any(i["level"] == "ERROR" for i in issues):
        raise _bad("The file no longer passes its checks.", status.HTTP_409_CONFLICT)
    who = getattr(user, "full_name", None) or getattr(user, "email", None) or "System"
    try:
        snap = _snapshot(db)
        _wipe(db)
        for r in data["Gate"]:
            db.add(RoutingGate(code=_s(r["Gate"]), name=_s(r["Gate Name"]), standard_order=_i(r["Standard Order"])))
        for r in data["Stage"]:
            db.add(RoutingStage(stage_code=_s(r["Stage Code"]), name=_s(r["Stage"]),
                                used_in_routes=(_s(r["Used In Routes"]) or "").upper() == "Y", special_process=(_s(r["Special Process"]) or "").upper() == "Y",
                                closes_gate=_s(r["Closes Gate"])))
        fam_by_code: Dict[str, RoutingFamily] = {}
        for r in data["Family"]:
            f = RoutingFamily(family_code=_s(r["Family Code"]), name=_s(r["Family"]), gate_path=_path(r["Gate Path"]), stage_count=_i(r["Stage Count"]) or 0)
            db.add(f)
            fam_by_code[f.family_code] = f
        db.flush()
        for r in data["Family_Gate"]:
            db.add(RoutingFamilyGate(family_id=fam_by_code[_s(r["Family Code"])].id, gate_seq=_i(r["Gate Seq"]), gate_code=_s(r["Gate"]),
                                     occurrence=_i(r["Occurrence"]), closing_stage=_s(r["Closing Stage"]), closing_seq=_i(r["Closing Seq"])))
        for r in data["Family_Stage"]:
            db.add(RoutingFamilyStage(family_id=fam_by_code[_s(r["Family Code"])].id, seq=_i(r["Seq"]), stage_code=_s(r["Stage Code"]),
                                      stage_name=_s(r["Stage"]), gate_seq=_i(r["Gate Seq"]), gate_code=_s(r["Gate"])))
        for r in data["Part_Family"]:
            db.add(RoutingPartFamily(part_code=_s(r["VSPL Part Unique Code"]), internal_id=_s(r["Internal ID"]), customer_code=_s(r["Customer Code"]),
                                     customer=_s(r["Customer"]), customer_part_number=_s(r["Customer Part Number"]),
                                     tool_assembly_code=_s(r["Tool Assembly Code"]), part_status=_s(r["Part Status"]), family_code=_s(r["Family Code"]),
                                     suggested_family=_s(r["Suggested Family"]), suggestion_basis=_s(r["Suggestion Basis"]), confidence=_s(r["Confidence"]),
                                     mapping_status=(_s(r["Mapping Status"]) or "UNMAPPED").upper()))
        for r in data["Exceptions"]:
            db.add(RoutingException(type=_s(r["Type"]) or "", key=_s(r["Key"]), detail=_s(r["Detail"]), action_needed=_s(r["Action Needed"])))
        db.flush()
        auto = run_all_automatic_mapping(db)
        c = json.loads(imp.counts or "{}")
        c["auto_mapped"] = auto
        imp.counts = json.dumps(c)
        imp.status = "APPLIED"
        imp.applied_at = datetime.now()
        imp.applied_by = who
        imp.snapshot_before = snap
        imp.file_content = None
        db.add(AuditLog(user_id=getattr(user, "id", None), user_name=who, action="ROUTING_MASTER_APPLIED", entity="RoutingMaster", entity_id=str(imp.id),
                        details=f"{imp.file_name}: " + ", ".join(f"{k} {v}" for k, v in json.loads(imp.counts)["rows"].items() if k != "Summary")))
        db.commit()
    except Exception:
        db.rollback()
        raise
    return import_to_dict(imp)


def discard_import(db: Session, import_id: str, user: Optional[User]) -> Dict[str, Any]:
    imp = get_import(db, import_id, lock=True)
    if imp.status != "REVIEW":
        raise _bad(f"This import is {imp.status}; only an import in REVIEW can be discarded.", status.HTTP_409_CONFLICT)
    imp.status = "DISCARDED"
    imp.file_content = None
    db.commit()
    return import_to_dict(imp)


def undo_import(db: Session, import_id: str, user: Optional[User]) -> Dict[str, Any]:
    imp = get_import(db, import_id, lock=True)
    if imp.status != "APPLIED":
        raise _bad(f"This import is {imp.status}; only an APPLIED import can be undone.", status.HTTP_409_CONFLICT)
    newer = db.query(RoutingImport).filter(RoutingImport.status == "APPLIED", RoutingImport.applied_at > imp.applied_at).first()
    if newer is not None:
        raise _bad("A later import has been applied; only the latest applied import can be undone.", status.HTTP_409_CONFLICT)
    if not imp.snapshot_before:
        raise _bad("No earlier master was kept for this import.", status.HTTP_409_CONFLICT)
    who = getattr(user, "full_name", None) or getattr(user, "email", None) or "System"
    try:
        _wipe(db)
        _restore(db, imp.snapshot_before)
        imp.status = "UNDONE"
        db.add(AuditLog(user_id=getattr(user, "id", None), user_name=who, action="ROUTING_MASTER_UNDONE", entity="RoutingMaster", entity_id=str(imp.id),
                        details=f"Restored the master that existed before {imp.file_name}"))
        db.commit()
    except Exception:
        db.rollback()
        raise
    return import_to_dict(imp)


# ---------------------------------------------------------------------------------------------- reading the master
def _family_dict(db: Session, f: RoutingFamily, parts: Optional[Dict[str, int]] = None) -> Dict[str, Any]:
    gates = db.query(RoutingFamilyGate).filter(RoutingFamilyGate.family_id == f.id).order_by(RoutingFamilyGate.gate_seq).all()
    codes = [g.gate_code for g in gates]
    issues = []
    unsupported = sorted({c for c in codes if c not in OMS_GATE_MAP})
    if unsupported:
        issues.append(f"Gate(s) {', '.join(unsupported)} have no OMS stage.")
    repeated = sorted({c for c, n in Counter(codes).items() if n > 1})
    if repeated:
        issues.append(f"Gate(s) {', '.join(repeated)} appear more than once; an OMS route lists each gate once.")
    usable = not issues
    return {"family_code": f.family_code, "name": f.name, "gate_path": f.gate_path, "stage_count": f.stage_count, "gates": codes,
            "oms_route": [OMS_GATE_MAP[c] for c in codes] if usable else None, "usable_as_oms_route": usable, "route_issues": issues,
            "parts": (parts or {}).get(f.family_code, 0)}


def summary(db: Session) -> Dict[str, Any]:
    st = dict(db.query(RoutingPartFamily.mapping_status, func.count(RoutingPartFamily.id)).group_by(RoutingPartFamily.mapping_status).all())
    last = db.query(RoutingImport).filter(RoutingImport.status == "APPLIED").order_by(RoutingImport.applied_at.desc()).first()
    how = Counter(_how(p) for p in db.query(RoutingPartFamily).all())
    return {"how_mapped": dict(how), "gates": db.query(func.count(RoutingGate.id)).scalar(), "stages": db.query(func.count(RoutingStage.id)).scalar(),
            "families": db.query(func.count(RoutingFamily.id)).scalar(), "family_stages": db.query(func.count(RoutingFamilyStage.id)).scalar(),
            "parts": sum(st.values()), "mapping_status": st, "exceptions": db.query(func.count(RoutingException.id)).scalar(),
            "last_import": import_to_dict(last, with_issues=False) if last else None, "loaded": last is not None}


def list_families(db: Session) -> List[Dict[str, Any]]:
    parts = dict(db.query(RoutingPartFamily.family_code, func.count(RoutingPartFamily.id)).filter(RoutingPartFamily.mapping_status == "MAPPED")
                 .group_by(RoutingPartFamily.family_code).all())
    return [_family_dict(db, f, parts) for f in db.query(RoutingFamily).order_by(RoutingFamily.family_code).all()]


def get_family(db: Session, code: str) -> Dict[str, Any]:
    f = db.query(RoutingFamily).filter(RoutingFamily.family_code == code).first()
    if f is None:
        raise _bad(f"Family '{code}' not found.", status.HTTP_404_NOT_FOUND)
    parts = dict(db.query(RoutingPartFamily.family_code, func.count(RoutingPartFamily.id)).filter(RoutingPartFamily.mapping_status == "MAPPED")
                 .group_by(RoutingPartFamily.family_code).all())
    out = _family_dict(db, f, parts)
    gates = db.query(RoutingFamilyGate).filter(RoutingFamilyGate.family_id == f.id).order_by(RoutingFamilyGate.gate_seq).all()
    out["gate_rows"] = [{"seq": g.gate_seq, "gate": g.gate_code, "occurrence": g.occurrence, "closing_stage": g.closing_stage, "closing_seq": g.closing_seq} for g in gates]
    out["stages"] = [{"seq": s.seq, "stage_code": s.stage_code, "stage": s.stage_name, "gate_seq": s.gate_seq, "gate": s.gate_code}
                     for s in db.query(RoutingFamilyStage).filter(RoutingFamilyStage.family_id == f.id).order_by(RoutingFamilyStage.seq).all()]
    return out


def list_gates(db: Session) -> List[Dict[str, Any]]:
    """The gates with the OMS stage each maps to, how many different stages sit under the gate and how many family routes pass through it."""
    stages_per_gate: Dict[str, set] = defaultdict(set)
    families_per_gate: Dict[str, set] = defaultdict(set)
    for g, sc, fid in db.query(RoutingFamilyStage.gate_code, RoutingFamilyStage.stage_code, RoutingFamilyStage.family_id).all():
        stages_per_gate[g].add(sc)
        families_per_gate[g].add(fid)
    return [{"code": g.code, "name": g.name, "standard_order": g.standard_order, "oms_stage": OMS_GATE_MAP.get(g.code),
             "stages": len(stages_per_gate[g.code]), "family_routes": len(families_per_gate[g.code])}
            for g in db.query(RoutingGate).order_by(RoutingGate.standard_order).all()]


def list_stages(db: Session, q: Optional[str] = None, gate: Optional[str] = None) -> List[Dict[str, Any]]:
    """Every stage with the gate(s) it sits in. A stage's gate is taken from the family routes (Family_Stage): the gates it is used under,
    with how many family routes use it under each. `gate` is its most used gate; `mixed_gates` is true when it is used under more than one."""
    order = {g.code: g.standard_order for g in db.query(RoutingGate).all()}
    usage: Dict[str, Counter] = defaultdict(Counter)
    for code, g, n in db.query(RoutingFamilyStage.stage_code, RoutingFamilyStage.gate_code, func.count(RoutingFamilyStage.id)) \
            .group_by(RoutingFamilyStage.stage_code, RoutingFamilyStage.gate_code).all():
        usage[code][g] = n
    query = db.query(RoutingStage)
    if q:
        like = f"%{q.strip()}%"
        query = query.filter((RoutingStage.name.ilike(like)) | (RoutingStage.stage_code.ilike(like)))
    out = []
    for st in query.order_by(RoutingStage.stage_code).all():
        gates = sorted(usage[st.stage_code].items(), key=lambda kv: (order.get(kv[0], 99), kv[0]))
        primary = max(usage[st.stage_code].items(), key=lambda kv: (kv[1], -order.get(kv[0], 99)))[0] if usage[st.stage_code] else None
        if gate and gate.upper() not in {g for g, _ in gates}:
            continue
        out.append({"stage_code": st.stage_code, "name": st.name, "used_in_routes": st.used_in_routes,
                    "special_process": st.special_process, "closes_gate": st.closes_gate,
                    "family_routes": sum(usage[st.stage_code].values()), "gate": primary,
                    "gates": [{"gate": g, "family_routes": n} for g, n in gates], "mixed_gates": len(gates) > 1})
    return out


def list_exceptions(db: Session, type_: Optional[str] = None) -> List[Dict[str, Any]]:
    q = db.query(RoutingException)
    if type_:
        q = q.filter(RoutingException.type == type_)
    return [{"type": e.type, "key": e.key, "detail": e.detail, "action_needed": e.action_needed} for e in q.order_by(RoutingException.type, RoutingException.key).all()]


def _how(p: RoutingPartFamily) -> str:
    if p.mapping_status != "MAPPED":
        return "NOT_MAPPED"
    by = p.mapped_by or ""
    if not by:
        return "FILE"
    if by.startswith("Auto (Customer pattern, weaker)"):
        return "AUTO_CUSTOMER_WEAKER"
    if by.startswith("Auto (Customer"):
        return "AUTO_CUSTOMER"
    if by.startswith("Auto"):
        return "AUTO_SUGGESTION"
    return "MANUAL"


def list_parts(db: Session, q: Optional[str], mapping_status: Optional[str], family_code: Optional[str], limit: int, offset: int, how: Optional[str] = None) -> Dict[str, Any]:
    from app.models.order import Part
    query = db.query(RoutingPartFamily)
    if q and q.strip():
        like = f"%{q.strip()}%"
        query = query.filter(RoutingPartFamily.part_code.ilike(like) | RoutingPartFamily.internal_id.ilike(like) |
                             RoutingPartFamily.customer.ilike(like) | RoutingPartFamily.customer_part_number.ilike(like))
    if mapping_status:
        query = query.filter(RoutingPartFamily.mapping_status == mapping_status.upper())
    if family_code:
        query = query.filter(RoutingPartFamily.family_code == family_code)
    if how:
        h = how.upper()
        mb = RoutingPartFamily.mapped_by
        query = {"FILE": query.filter(RoutingPartFamily.mapping_status == "MAPPED", mb.is_(None)),
                 "AUTO_SUGGESTION": query.filter(mb.like("Auto (%"), ~mb.like("Auto (Customer%")),
                 "AUTO_CUSTOMER": query.filter(mb.like("Auto (Customer pattern):%")),
                 "AUTO_CUSTOMER_WEAKER": query.filter(mb.like("Auto (Customer pattern, weaker)%")),
                 "MANUAL": query.filter(mb.isnot(None), ~mb.like("Auto%")),
                 "NOT_MAPPED": query.filter(RoutingPartFamily.mapping_status != "MAPPED")}.get(h, query)
    total = query.count()
    rows = query.order_by(RoutingPartFamily.part_code).offset(max(offset, 0)).limit(min(max(limit, 1), 200)).all()
    ids = {r.internal_id for r in rows if r.internal_id}
    in_oms = {p for (p,) in db.query(Part.part_number).filter(Part.part_number.in_(ids)).all()} if ids else set()
    fam_names = {f.family_code: f.name for f in db.query(RoutingFamily).all()}
    return {"total": total, "rows": [{
        "part_code": r.part_code, "internal_id": r.internal_id, "customer": r.customer, "customer_part_number": r.customer_part_number,
        "tool_assembly_code": r.tool_assembly_code, "part_status": r.part_status, "family_code": r.family_code,
        "family": fam_names.get(r.family_code) if r.family_code else None, "suggested_family": r.suggested_family,
        "suggestion_basis": r.suggestion_basis, "confidence": r.confidence, "mapping_status": r.mapping_status,
        "in_oms_part_master": (r.internal_id in in_oms) if r.internal_id else False, "mapped_by": r.mapped_by, "how": _how(r)} for r in rows]}


def map_part(db: Session, part_code: str, family_code: str, user: Optional[User]) -> Dict[str, Any]:
    """Map one part to a family by hand (for UNMAPPED / SUGGESTED / NEEDS_REVIEW / CONFLICT parts). Audited."""
    p = db.query(RoutingPartFamily).filter(RoutingPartFamily.part_code == part_code).with_for_update().first()
    if p is None:
        raise _bad(f"Part '{part_code}' not found in the Routing Master.", status.HTTP_404_NOT_FOUND)
    fam = db.query(RoutingFamily).filter(RoutingFamily.family_code == family_code).first()
    if fam is None:
        raise _bad(f"Family '{family_code}' does not exist.", status.HTTP_404_NOT_FOUND)
    who = getattr(user, "full_name", None) or getattr(user, "email", None) or "System"
    old = (p.family_code, p.mapping_status)
    p.family_code, p.mapping_status, p.mapped_by, p.mapped_at = family_code, "MAPPED", who, datetime.now()
    db.add(AuditLog(user_id=getattr(user, "id", None), user_name=who, action="ROUTING_PART_MAPPED", entity="RoutingPartFamily", entity_id=part_code,
                    old_value=f"{old[0] or '-'} ({old[1]})", new_value=f"{family_code} (MAPPED)", details=f"{part_code} -> {fam.name}"))
    db.commit()
    return {"part_code": part_code, "family_code": family_code, "family": fam.name, "mapping_status": "MAPPED"}


def _customer_plan(train: Dict[str, Counter], candidates: List[str]) -> Dict[str, int]:
    """How many candidate parts (given as their customers) the customer-pattern rule would map: strong / weaker / not mappable."""
    out = {"strong": 0, "weaker": 0, "none": 0}
    for cust in candidates:
        pick = _customer_pick(train.get(cust))
        out["none" if pick is None else ("strong" if pick[2] else "weaker")] += 1
    return out


def _customer_pick(c: Optional[Counter]):
    """(family name, 'k of n', strong?) for the family most of a customer's mapped parts are in; None when there is none or it is a tie."""
    if not c:
        return None
    top = c.most_common(2)
    if len(top) > 1 and top[0][1] == top[1][1]:
        return None
    n, (fam, k) = sum(c.values()), top[0]
    return fam, f"{k} of {n}", (n >= CP_STRONG_MIN and k / n >= CP_STRONG_SHARE)


def auto_map_customer_pattern(db: Session) -> Dict[str, Any]:
    """Map UNMAPPED parts to the family most of the same customer's mapped parts are in. Trained only on file-mapped, hand-mapped and
    High/Medium-suggested parts (never on Low suggestions or on this rule's own output)."""
    by_name: Dict[str, List[str]] = defaultdict(list)
    for f in db.query(RoutingFamily).all():
        by_name[f.name.upper()].append(f.family_code)
    fam_name = {f.family_code: f.name for f in db.query(RoutingFamily).all()}
    train: Dict[str, Counter] = defaultdict(Counter)
    for p in db.query(RoutingPartFamily).filter(RoutingPartFamily.mapping_status == "MAPPED").all():
        by = p.mapped_by or ""
        if by.startswith("Auto (Low)") or by.startswith("Auto (Customer"):
            continue
        if p.family_code in fam_name:
            train[p.customer or ""][fam_name[p.family_code]] += 1
    done: Counter = Counter()
    for p in db.query(RoutingPartFamily).filter(RoutingPartFamily.mapping_status == "UNMAPPED").all():
        pick = _customer_pick(train.get(p.customer or ""))
        if pick is None or len(by_name.get(pick[0].upper(), [])) != 1:
            continue
        fam, share, strong = pick
        p.family_code, p.mapping_status, p.mapped_at = by_name[fam.upper()][0], "MAPPED", datetime.now()
        p.suggested_family = fam
        p.suggestion_basis = f"Customer pattern: {share} of this customer's mapped parts are {fam}"
        p.confidence = "Medium" if strong else "Low"
        p.mapped_by = f"Auto (Customer pattern{'' if strong else ', weaker'}): {share} are {fam}"[:200]
        done["strong" if strong else "weaker"] += 1
    db.flush()
    left = db.query(func.count(RoutingPartFamily.id)).filter(RoutingPartFamily.mapping_status == "UNMAPPED").scalar() or 0
    return {"strong": done["strong"], "weaker": done["weaker"], "total": sum(done.values()), "no_data_left": left}


def run_all_automatic_mapping(db: Session) -> Dict[str, Any]:
    sug = auto_map_suggestions(db, AUTO_MAP_LEVELS, "Auto")
    cust = auto_map_customer_pattern(db)
    return {"suggestions": sug, "customer_pattern": cust, "total": sug["total"] + cust["total"]}


def auto_map_suggestions(db: Session, levels, who: str) -> Dict[str, Any]:
    """Map SUGGESTED parts whose confidence is in `levels` to the family they were suggested for. Never touches MAPPED parts and never
    guesses: the suggested family name must match exactly one family. Marked 'Auto (...)' so they can be told apart from hand mapping."""
    want = {str(l).upper() for l in levels}
    if not want <= set(AUTO_MAP_LEVELS) | {"LOW"}:
        raise _bad("Confidence must be High, Medium or Low.")
    by_name: Dict[str, List[str]] = defaultdict(list)
    for f in db.query(RoutingFamily).all():
        by_name[f.name.upper()].append(f.family_code)
    done: Counter = Counter()
    skipped = 0
    for p in db.query(RoutingPartFamily).filter(RoutingPartFamily.mapping_status == "SUGGESTED").all():
        lvl = (p.confidence or "").upper()
        if lvl not in want:
            continue
        codes = by_name.get((p.suggested_family or "").upper(), [])
        if len(codes) != 1:
            skipped += 1
            continue
        p.family_code, p.mapping_status, p.mapped_at = codes[0], "MAPPED", datetime.now()
        p.mapped_by = f"Auto ({lvl.title()}): {p.suggestion_basis or 'suggestion'}"[:200]
        done[lvl.title()] += 1
    db.flush()
    return {"mapped": dict(done), "total": sum(done.values()), "skipped_no_unique_family": skipped}


def run_auto_map(db: Session, levels, user: Optional[User]) -> Dict[str, Any]:
    """Run the automatic mapping again on what is loaded (idempotent): suggestions of the given confidence, then the customer pattern."""
    who = getattr(user, "full_name", None) or getattr(user, "email", None) or "System"
    try:
        sug = auto_map_suggestions(db, levels, who)
        cust = auto_map_customer_pattern(db)
        out = {"suggestions": sug, "customer_pattern": cust, "total": sug["total"] + cust["total"]}
        db.add(AuditLog(user_id=getattr(user, "id", None), user_name=who, action="ROUTING_AUTO_MAP", entity="RoutingPartFamily", entity_id="bulk",
                        details=f"Suggestions {sug['mapped']}; customer pattern strong {cust['strong']}, weaker {cust['weaker']}; left unmapped {cust['no_data_left']}"))
        db.commit()
    except Exception:
        db.rollback()
        raise
    return out


def _open_parts_query(db: Session, q: Optional[str], mapping_status: Optional[str]):
    query = db.query(RoutingPartFamily).filter(RoutingPartFamily.mapping_status != "MAPPED")
    if mapping_status:
        query = query.filter(RoutingPartFamily.mapping_status == mapping_status.upper())
    if q and q.strip():
        like = f"%{q.strip()}%"
        query = query.filter(RoutingPartFamily.part_code.ilike(like) | RoutingPartFamily.internal_id.ilike(like) |
                             RoutingPartFamily.customer.ilike(like) | RoutingPartFamily.customer_part_number.ilike(like))
    return query


def bulk_map(db: Session, family_code: str, q: Optional[str], mapping_status: Optional[str], expected_count: int, user: Optional[User]) -> Dict[str, Any]:
    """Map every part that matches the search AND is not yet mapped to one family. The caller must send the number of parts it was shown,
    so a changed result set is refused. Parts that are already MAPPED are never touched."""
    if not (q and q.strip()) and not mapping_status:
        raise _bad("Search for something (for example a customer) or choose a status first; a bulk map of everything is not allowed.")
    fam = db.query(RoutingFamily).filter(RoutingFamily.family_code == family_code).first()
    if fam is None:
        raise _bad(f"Family '{family_code}' does not exist.", status.HTTP_404_NOT_FOUND)
    who = getattr(user, "full_name", None) or getattr(user, "email", None) or "System"
    try:
        rows = _open_parts_query(db, q, mapping_status).with_for_update().all()
        if len(rows) != expected_count:
            raise _bad(f"{len(rows)} part(s) match now but you confirmed {expected_count}. Search again and confirm the new number.", status.HTTP_409_CONFLICT)
        for p in rows:
            p.family_code, p.mapping_status, p.mapped_by, p.mapped_at = family_code, "MAPPED", who, datetime.now()
        db.add(AuditLog(user_id=getattr(user, "id", None), user_name=who, action="ROUTING_BULK_MAP", entity="RoutingPartFamily", entity_id=family_code,
                        details=f"{len(rows)} part(s) mapped to {family_code} {fam.name} (search '{q or ''}', status '{mapping_status or 'any open'}')"))
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise
    return {"mapped": len(rows), "family_code": family_code, "family": fam.name}


def open_parts_count(db: Session, q: Optional[str], mapping_status: Optional[str]) -> int:
    return _open_parts_query(db, q, mapping_status).count()


def part_route(db: Session, part: str) -> Dict[str, Any]:
    """Which family / gate path / stages apply to an OMS part number (the Internal ID) or a full VSPL part code. Read-only."""
    key = (part or "").strip()
    if not key:
        raise _bad("Give a part number.")
    rows = db.query(RoutingPartFamily).filter((func.upper(RoutingPartFamily.part_code) == key.upper()) |
                                              (func.upper(RoutingPartFamily.internal_id) == key.upper())).all()
    fams = {}
    for r in rows:
        if r.family_code and r.mapping_status == "MAPPED":
            fams.setdefault(r.family_code, []).append(r.part_code)
    return {"part": key, "codes_found": len(rows), "unmapped_codes": [r.part_code for r in rows if r.mapping_status != "MAPPED"],
            "ambiguous": len(fams) > 1,
            "families": [{**get_family(db, fc), "part_codes": codes} for fc, codes in sorted(fams.items())]}
