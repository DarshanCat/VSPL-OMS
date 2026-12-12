"""In-app notifications (the bell). One notification, many recipients; each recipient has its own read time."""
import uuid

from sqlalchemy import Column, DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.sql import func

from app.core.database import Base, GUID


class Notification(Base):
    __tablename__ = "notifications"

    id = Column(GUID, primary_key=True, default=uuid.uuid4)
    kind = Column(String(40), nullable=False, index=True)          # F1_NOT_DONE / REMARK_MISSING
    severity = Column(String(12), nullable=False, default="warning")
    title = Column(String, nullable=False)
    body = Column(String, nullable=True)
    setup_number = Column(String(60), nullable=True)
    wo_number = Column(String(60), nullable=True, index=True)
    heat_number = Column(String(100), nullable=True)
    outcome_id = Column(GUID, nullable=True, index=True)
    link = Column(String, nullable=True)
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class NotificationRecipient(Base):
    __tablename__ = "notification_recipients"
    __table_args__ = (UniqueConstraint("notification_id", "user_id", name="uq_notification_recipient"),)

    id = Column(GUID, primary_key=True, default=uuid.uuid4)
    notification_id = Column(GUID, ForeignKey("notifications.id"), nullable=False, index=True)
    user_id = Column(GUID, ForeignKey("users.id"), nullable=False, index=True)
    read_at = Column(DateTime(timezone=True), nullable=True)
