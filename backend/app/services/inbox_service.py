"""The bell: create in-app notifications for roles and read/mark them for one user."""
from datetime import datetime
from typing import Dict, Iterable, List, Optional

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.models.notification import Notification, NotificationRecipient
from app.models.user import User, UserRole


def users_with_roles(db: Session, roles: Iterable[UserRole]) -> List[User]:
    roles = list(roles)
    return db.query(User).filter(User.is_active.is_(True),
                                 or_(User.role.in_(roles), User.secondary_role.in_(roles))).all()


def notify_roles(db: Session, kind: str, title: str, body: str, roles: Iterable[UserRole], *, exclude_user_id=None,
                 severity: str = "warning", setup_number: Optional[str] = None, wo_number: Optional[str] = None,
                 heat_number: Optional[str] = None, outcome_id=None, link: Optional[str] = None,
                 created_by: Optional[str] = None) -> Optional[Notification]:
    """One notification for every active user holding one of the roles (primary or secondary), except the person
    who caused it. Nothing is created when nobody would receive it. Does not commit."""
    seen, recipients = set(), []
    for u in users_with_roles(db, roles):
        if u.id in seen or (exclude_user_id is not None and u.id == exclude_user_id):
            continue
        seen.add(u.id)
        recipients.append(u)
    if not recipients:
        return None
    n = Notification(kind=kind, severity=severity, title=title, body=body, setup_number=setup_number, wo_number=wo_number,
                     heat_number=heat_number, outcome_id=outcome_id, link=link, created_by=created_by)
    db.add(n)
    db.flush()
    for u in recipients:
        db.add(NotificationRecipient(notification_id=n.id, user_id=u.id))
    db.flush()
    return n


def _can_open_setup(user: User) -> bool:
    return user.has_any_role(UserRole.ADMIN, UserRole.PLANNER)


def _item(n: Notification, r: NotificationRecipient, user: User) -> Dict:
    return {
        "id": str(n.id), "kind": n.kind, "severity": n.severity, "title": n.title, "body": n.body,
        "setup_number": n.setup_number, "wo_number": n.wo_number, "heat_number": n.heat_number,
        # the setup board is a PPC / admin screen; other roles read the message only
        "link": n.link if _can_open_setup(user) else None,
        "created_at": n.created_at.isoformat() if n.created_at else None,
        "read": r.read_at is not None,
    }


def unread_count(db: Session, user: User) -> int:
    return db.query(NotificationRecipient).filter(NotificationRecipient.user_id == user.id,
                                                  NotificationRecipient.read_at.is_(None)).count()


def list_for_user(db: Session, user: User, unread_only: bool = False, limit: int = 30) -> Dict:
    q = (db.query(Notification, NotificationRecipient)
         .join(NotificationRecipient, NotificationRecipient.notification_id == Notification.id)
         .filter(NotificationRecipient.user_id == user.id))
    if unread_only:
        q = q.filter(NotificationRecipient.read_at.is_(None))
    rows = q.order_by(Notification.created_at.desc()).limit(max(1, min(limit, 100))).all()
    return {"unread": unread_count(db, user), "items": [_item(n, r, user) for n, r in rows]}


def mark_read(db: Session, user: User, notification_id: str) -> int:
    r = (db.query(NotificationRecipient).filter(NotificationRecipient.user_id == user.id,
                                                NotificationRecipient.notification_id == notification_id).first())
    if r is not None and r.read_at is None:
        r.read_at = datetime.utcnow()
        db.commit()
    return unread_count(db, user)


def mark_all_read(db: Session, user: User) -> int:
    for r in db.query(NotificationRecipient).filter(NotificationRecipient.user_id == user.id,
                                                    NotificationRecipient.read_at.is_(None)).all():
        r.read_at = datetime.utcnow()
    db.commit()
    return 0
