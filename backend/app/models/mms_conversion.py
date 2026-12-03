"""Conversion material reserved from MMS stock for an OMS work order.

OMS keeps its own copy of each reservation (the work order, the OAR it belongs to, the GRN lot and the pieces) so the Planner
sees it even when MMS is down. MMS stays the owner of stock: the reservation holds the pieces there and Stores issues them.
Status here mirrors MMS: RESERVED -> ISSUED, or CANCELLED. Never touches orders, work orders or production.
"""
import uuid

from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.sql import func

from app.core.database import Base, GUID


class MmsConversionReservation(Base):
    __tablename__ = "mms_conversion_reservations"

    id = Column(GUID, primary_key=True, default=uuid.uuid4)
    work_order_id = Column(GUID, ForeignKey("work_orders.id"), nullable=False, index=True)
    wo_number = Column(String, nullable=False, index=True)
    oar_reference = Column(String(200), nullable=True)               # OAR number(s) of the work order's order(s)
    mms_reservation_id = Column(Integer, nullable=False, unique=True, index=True)
    oms_part_number = Column(String(100), nullable=True)
    item_code = Column(String(50), nullable=True)
    item_name = Column(String(255), nullable=True)
    grn_number = Column(String(50), nullable=True)
    lot_entry_id = Column(Integer, nullable=False)
    pieces = Column(Integer, nullable=False)
    status = Column(String(10), nullable=False, default="RESERVED", index=True)   # RESERVED / ISSUED / CANCELLED
    issue_slip_number = Column(String(50), nullable=True)
    issued_at = Column(DateTime(timezone=True), nullable=True)
    cancel_reason = Column(Text, nullable=True)
    created_by = Column(String(100), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    synced_at = Column(DateTime(timezone=True), nullable=True)
