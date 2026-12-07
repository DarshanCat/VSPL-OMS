"""Append-only ledger of every Data Editor change (super admin). One row per applied change, written in the SAME
transaction as the change itself, so a correction and its record exist together or not at all."""
import uuid

from sqlalchemy import Column, DateTime, ForeignKey, String, Text
from sqlalchemy.sql import func

from app.core.database import Base, GUID


class DataCorrection(Base):
    __tablename__ = "data_corrections"

    id = Column(GUID, primary_key=True, default=uuid.uuid4)
    entity = Column(String, nullable=False, index=True)        # table name
    record_id = Column(String, nullable=False, index=True)
    actor_id = Column(GUID, ForeignKey("users.id"), nullable=True)
    actor_name = Column(String, nullable=False)
    reason = Column(String(1000), nullable=False)
    changes = Column(Text, nullable=False)                     # JSON: {field: {"from": x, "to": y}}
    cascades = Column(Text, nullable=True)                     # JSON list: what adapted automatically
    version_before = Column(String, nullable=True)
    version_after = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)
