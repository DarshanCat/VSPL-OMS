"""PO / Schedule master data and the demand-source linkage on Order (OAR).

Business distinction this preserves throughout: a PO is confirmed customer demand;
a Schedule is forecast/planned demand the customer has NOT yet released a PO for.
A schedule is never represented as a confirmed PO -- see ScheduleMaster.po_status
and Order.oar_po_status below.
"""
import enum
import uuid
from sqlalchemy import Column, String, Integer, Float, Date, DateTime, Enum, ForeignKey, UniqueConstraint
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from app.core.database import Base, GUID


class POStatus(str, enum.Enum):
    OPEN = "open"
    PARTIALLY_ALLOCATED = "partially_allocated"
    CLOSED = "closed"
    CANCELLED = "cancelled"


class ScheduleStatus(str, enum.Enum):
    SCHEDULED = "scheduled"
    AWAITING_PO = "awaiting_po"
    PO_RECEIVED = "po_received"
    MATCHED = "matched"
    CANCELLED = "cancelled"


class OrderSourceType(str, enum.Enum):
    PO = "po"
    SCHEDULE = "schedule"


class OARPOStatus(str, enum.Enum):
    """Only meaningful for schedule-sourced OARs. A PO-sourced OAR's oar_po_status
    stays null -- it was confirmed demand from the moment it was created, so this
    tracking concept does not apply to it."""
    AWAITING_PO = "awaiting_po"
    PO_MATCHED = "po_matched"


class POMaster(Base):
    __tablename__ = "po_master"
    __table_args__ = (UniqueConstraint("customer_id", "po_number", name="uq_po_master_customer_po"),)

    id = Column(GUID, primary_key=True, default=uuid.uuid4)
    po_number = Column(String, nullable=False, index=True)
    customer_id = Column(GUID, ForeignKey("customers.id"), nullable=False)
    po_date = Column(Date, nullable=True)
    validity_date = Column(Date, nullable=True)
    status = Column(Enum(POStatus), nullable=False, default=POStatus.OPEN)
    total_value = Column(Float, nullable=True, default=0.0)
    created_by_id = Column(GUID, ForeignKey("users.id"), nullable=True)
    created_by_name = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    customer = relationship("Customer")
    lines = relationship("POLine", back_populates="po", cascade="all, delete-orphan")


class POLine(Base):
    __tablename__ = "po_lines"

    id = Column(GUID, primary_key=True, default=uuid.uuid4)
    po_id = Column(GUID, ForeignKey("po_master.id"), nullable=False)
    part_id = Column(GUID, ForeignKey("parts.id"), nullable=False)
    customer_part_number = Column(String(200), nullable=True)
    po_qty = Column(Integer, nullable=False)
    unit_price = Column(Float, nullable=True, default=0.0)
    line_total = Column(Float, nullable=True, default=0.0)
    required_date = Column(Date, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    po = relationship("POMaster", back_populates="lines")
    part = relationship("Part")
    orders = relationship("Order", back_populates="po_line")
    schedule_matches = relationship("POScheduleMatch", back_populates="po_line", cascade="all")


class ScheduleMaster(Base):
    __tablename__ = "schedule_master"

    id = Column(GUID, primary_key=True, default=uuid.uuid4)
    schedule_number = Column(String, unique=True, nullable=False, index=True)
    customer_id = Column(GUID, ForeignKey("customers.id"), nullable=False)
    part_id = Column(GUID, ForeignKey("parts.id"), nullable=False)
    scheduled_qty = Column(Integer, nullable=False)
    unit_price = Column(Float, nullable=True, default=0.0)
    total_value = Column(Float, nullable=True, default=0.0)
    required_date = Column(Date, nullable=True)
    customer_schedule_ref = Column(String, nullable=True)
    po_status = Column(Enum(ScheduleStatus), nullable=False, default=ScheduleStatus.SCHEDULED)
    created_by_id = Column(GUID, ForeignKey("users.id"), nullable=True)
    created_by_name = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    customer = relationship("Customer")
    part = relationship("Part")
    orders = relationship("Order", back_populates="schedule")
    po_matches = relationship("POScheduleMatch", back_populates="schedule", cascade="all")


class POScheduleMatch(Base):
    """Quantity of a schedule matched to a PO line when the schedule had NO OAR to link yet.

    Matching a schedule that already has OARs links those OARs to the PO line, and the PO line's used quantity is then
    simply the sum of its OARs. A schedule WITHOUT an OAR has nothing to link, so without this record the PO line would
    still look completely unused and could be matched to a second schedule (the same PO counted twice). This row keeps
    that quantity earmarked for the matcher only. It never changes the PO line's own quantity and never blocks raising an
    OAR from the PO line. Additive table; nothing existing is altered.
    """
    __tablename__ = "po_schedule_matches"

    id = Column(GUID, primary_key=True, default=uuid.uuid4)
    po_line_id = Column(GUID, ForeignKey("po_lines.id", ondelete="CASCADE"), nullable=False, index=True)
    schedule_id = Column(GUID, ForeignKey("schedule_master.id", ondelete="CASCADE"), nullable=False, index=True)
    matched_qty = Column(Integer, nullable=False)
    created_by_name = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    po_line = relationship("POLine", back_populates="schedule_matches")
    schedule = relationship("ScheduleMaster", back_populates="po_matches")
