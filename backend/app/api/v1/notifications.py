"""The bell: the signed-in user's own notifications."""
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.database import get_db
from app.models.user import User
from app.services import inbox_service

router = APIRouter(prefix="/api/v1/notifications", tags=["notifications"])


@router.get("")
def my_notifications(unread_only: bool = Query(False), limit: int = Query(30), db: Session = Depends(get_db),
                     user: User = Depends(get_current_user)):
    return inbox_service.list_for_user(db, user, unread_only, limit)


@router.get("/unread-count")
def my_unread_count(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return {"unread": inbox_service.unread_count(db, user)}


@router.post("/read-all")
def read_all(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return {"unread": inbox_service.mark_all_read(db, user)}


@router.post("/{notification_id}/read")
def read_one(notification_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    try:
        nid = uuid.UUID(notification_id)
    except ValueError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Notification not found.")
    return {"unread": inbox_service.mark_read(db, user, nid)}
