"""OMS -> MMS rejected-material notices.

When the MRB confirms rejected pieces, OMS queues one notice per MRB ticket (the MRB id is the idempotency key) and sends it
to MMS (Material Management System). The row is kept until MMS has taken it, so an MMS outage never loses one.
It never touches MRB, production or stock in OMS.
"""
import uuid
from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Integer, Numeric, String, Text
from sqlalchemy.sql import func

from app.core.database import Base, GUID


class MmsRejectionNotice(Base):
    __tablename__ = "mms_rejection_notices"

    id = Column(GUID, primary_key=True, default=uuid.uuid4)
    mrb_id = Column(GUID, ForeignKey("mrb_reviews.id"), nullable=False, unique=True, index=True)
    mrb_number = Column(String(50), nullable=False)
    pieces = Column(Integer, nullable=False)
    payload = Column(Text, nullable=False)                          # JSON body sent to MMS
    status = Column(String(10), default="PENDING", nullable=False, index=True)   # PENDING / SENT
    attempts = Column(Integer, default=0, nullable=False)
    last_error = Column(String(500), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    sent_at = Column(DateTime(timezone=True), nullable=True)


class MmsRejectionGrn(Base):
    """The goods receipt (rejection GRN) MMS booked for a rejected lot. Written only by MMS's call into OMS; OMS shows it in
    Rejection Stock ("GRN done") and never edits it. One per rejected lot (the MRB ticket)."""
    __tablename__ = "mms_rejection_grns"
    __table_args__ = (
        CheckConstraint("pieces_received > 0", name="ck_mms_rejection_grns_pieces_positive"),
        CheckConstraint("weight_kg > 0", name="ck_mms_rejection_grns_weight_positive"),
    )

    id = Column(GUID, primary_key=True, default=uuid.uuid4)
    mrb_id = Column(GUID, ForeignKey("mrb_reviews.id"), nullable=False, unique=True, index=True)
    grn_number = Column(String(50), nullable=False, unique=True)
    pieces_notified = Column(Integer, nullable=False)           # what OMS reported (as MMS saw it)
    pieces_received = Column(Integer, nullable=False)           # what Stores counted
    weight_kg = Column(Numeric(15, 4), nullable=False)
    remarks = Column(Text, nullable=True)
    created_by = Column(String(100), nullable=True)             # MMS user id
    mms_created_at = Column(DateTime(timezone=True), nullable=True)
    received_at = Column(DateTime(timezone=True), server_default=func.now())


class RejectionLotDecision(Base):
    """The Planner's decision for a rejected lot: CONVERSION (a new work order is created from the pieces, through the existing
    Rejection Tracking disposition) or MELTING (the lot goes to MMS stock as rejected material for melting). One per lot, never
    changed. The decision is saved here first and then sent to MMS (mms_status PENDING -> SENT) so an MMS outage never loses it."""
    __tablename__ = "rejection_lot_decisions"

    id = Column(GUID, primary_key=True, default=uuid.uuid4)
    mrb_id = Column(GUID, ForeignKey("mrb_reviews.id"), nullable=False, unique=True, index=True)
    decision = Column(String(12), nullable=False)                    # CONVERSION / MELTING
    pieces = Column(Integer, nullable=False)                         # pieces Stores counted (the GRN)
    decided_by_id = Column(GUID, ForeignKey("users.id"), nullable=True)
    decided_by_name = Column(String(200), nullable=True)
    decided_at = Column(DateTime(timezone=True), server_default=func.now())
    remarks = Column(String(1000), nullable=True)
    # CONVERSION only
    conversion_type = Column(String(12), nullable=True)              # CONVERT_PART / SAME_PART
    conversion_wo_number = Column(String(100), nullable=True)
    destination_oar_number = Column(String(100), nullable=True)
    destination_part_number = Column(String(100), nullable=True)
    entry_stage = Column(String(20), nullable=True)
    nc_number = Column(String(50), nullable=True)                    # Rejection Tracking record the pieces were taken from
    tracking_note = Column(String(300), nullable=True)               # what happened in Rejection Tracking
    # delivery to MMS (outbox)
    mms_status = Column(String(10), default="PENDING", nullable=False, index=True)   # PENDING / SENT
    mms_attempts = Column(Integer, default=0, nullable=False)
    mms_error = Column(String(500), nullable=True)
    mms_sent_at = Column(DateTime(timezone=True), nullable=True)
