"""Routing Master (docs/ROUTING_MASTER.md): which gates and stages a part family goes through, and which family each part
belongs to. INFORMATION ONLY, like setup planning: nothing here is read by work order generation, production entry,
moves, MRB or dispatch. The master is loaded from an Excel workbook through a check -> review -> apply flow.

Deliberately NOT stored: the 'Default Responsible' and 'Default Mode' columns of the Stage and Family_Stage sheets (people type the mode in when they need it)."""
import uuid

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.sql import func

from app.core.database import Base, GUID


class RoutingGate(Base):
    __tablename__ = "routing_gates"
    id = Column(GUID, primary_key=True, default=uuid.uuid4)
    code = Column(String(20), unique=True, nullable=False, index=True)       # F1, F2, F3, SP, FI, PACK, DISP
    name = Column(String, nullable=False)
    standard_order = Column(Integer, nullable=False)


class RoutingStage(Base):
    __tablename__ = "routing_stages"
    id = Column(GUID, primary_key=True, default=uuid.uuid4)
    stage_code = Column(String(20), unique=True, nullable=False, index=True)  # STG-001
    name = Column(String, nullable=False)
    used_in_routes = Column(Boolean, nullable=False, default=False)
    special_process = Column(Boolean, nullable=False, default=False)
    closes_gate = Column(String(20), nullable=True)


class RoutingFamily(Base):
    __tablename__ = "routing_families"
    id = Column(GUID, primary_key=True, default=uuid.uuid4)
    family_code = Column(String(20), unique=True, nullable=False, index=True)  # FAM-001
    name = Column(String, nullable=False)
    gate_path = Column(String, nullable=True)                                  # as written in the file, spacing tidied
    stage_count = Column(Integer, nullable=False, default=0)


class RoutingFamilyGate(Base):
    __tablename__ = "routing_family_gates"
    __table_args__ = (UniqueConstraint("family_id", "gate_seq", name="uq_routing_family_gate_seq"),)
    id = Column(GUID, primary_key=True, default=uuid.uuid4)
    family_id = Column(GUID, ForeignKey("routing_families.id"), nullable=False, index=True)
    gate_seq = Column(Integer, nullable=False)
    gate_code = Column(String(20), nullable=False)
    occurrence = Column(Integer, nullable=False, default=1)
    closing_stage = Column(String, nullable=True)
    closing_seq = Column(Integer, nullable=True)


class RoutingFamilyStage(Base):
    __tablename__ = "routing_family_stages"
    __table_args__ = (UniqueConstraint("family_id", "seq", name="uq_routing_family_stage_seq"),)
    id = Column(GUID, primary_key=True, default=uuid.uuid4)
    family_id = Column(GUID, ForeignKey("routing_families.id"), nullable=False, index=True)
    seq = Column(Integer, nullable=False)
    stage_code = Column(String(20), nullable=False, index=True)
    stage_name = Column(String, nullable=False)
    gate_seq = Column(Integer, nullable=False)
    gate_code = Column(String(20), nullable=False)


class RoutingPartFamily(Base):
    __tablename__ = "routing_part_family"
    id = Column(GUID, primary_key=True, default=uuid.uuid4)
    part_code = Column(String(80), unique=True, nullable=False, index=True)    # VSPL Part Unique Code, e.g. ACC1T5
    internal_id = Column(String(60), nullable=True, index=True)                # e.g. ACC1 (the OMS part number)
    customer_code = Column(String(40), nullable=True)
    customer = Column(String, nullable=True)
    customer_part_number = Column(String, nullable=True)
    tool_assembly_code = Column(String(40), nullable=True)
    part_status = Column(String(60), nullable=True)
    family_code = Column(String(20), nullable=True, index=True)
    suggested_family = Column(String, nullable=True)
    suggestion_basis = Column(String, nullable=True)
    confidence = Column(String(30), nullable=True)
    mapping_status = Column(String(20), nullable=False, default="UNMAPPED", index=True)
    mapped_by = Column(String, nullable=True)           # set only when a person mapped it on screen
    mapped_at = Column(DateTime(timezone=True), nullable=True)


class RoutingException(Base):
    __tablename__ = "routing_exceptions"
    id = Column(GUID, primary_key=True, default=uuid.uuid4)
    type = Column(String(60), nullable=False, index=True)
    key = Column(String, nullable=True)
    detail = Column(Text, nullable=True)
    action_needed = Column(Text, nullable=True)


class RoutingImport(Base):
    """One uploaded workbook. Nothing changes until Apply (REVIEW -> APPLIED). The previous master is kept so the latest
    applied import can be undone."""
    __tablename__ = "routing_imports"
    id = Column(GUID, primary_key=True, default=uuid.uuid4)
    file_name = Column(String, nullable=True)
    file_hash = Column(String(64), nullable=True, index=True)
    file_content = Column(Text, nullable=True)           # base64 of the workbook, kept while in REVIEW
    uploaded_by = Column(String, nullable=True)
    uploaded_at = Column(DateTime(timezone=True), server_default=func.now())
    status = Column(String(12), nullable=False, default="REVIEW")   # REVIEW / APPLIED / DISCARDED / UNDONE
    counts = Column(Text, nullable=True)                 # JSON
    error_count = Column(Integer, default=0)
    warning_count = Column(Integer, default=0)
    issues = Column(Text, nullable=True)                 # JSON list of {level, sheet, row, key, message}
    snapshot_before = Column(Text, nullable=True)        # gz+base64 JSON of the master before Apply (for Undo)
    applied_at = Column(DateTime(timezone=True), nullable=True)
    applied_by = Column(String, nullable=True)
