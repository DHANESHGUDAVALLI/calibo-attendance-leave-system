from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.notification import Notification
from app.models.user import User

router = APIRouter(prefix="/notifications", tags=["Notifications"])


class NotificationOut(BaseModel):
    id: int
    title: str
    message: str
    event_type: str
    reference_type: str | None
    reference_id: int | None
    target_route: str | None
    is_read: bool
    read_at: datetime | None
    created_at: datetime


@router.get("", response_model=list[NotificationOut])
def list_my_notifications(
    unread_only: bool = False,
    limit: int = 50,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[NotificationOut]:
    q = select(Notification).where(Notification.recipient_user_id == current_user.id)
    if unread_only:
        q = q.where(Notification.is_read.is_(False))
    rows = db.scalars(q.order_by(Notification.created_at.desc()).limit(min(limit, 100))).all()
    return [
        NotificationOut(
            id=r.id,
            title=r.title,
            message=r.message,
            event_type=r.event_type,
            reference_type=r.reference_type,
            reference_id=r.reference_id,
            target_route=r.target_route,
            is_read=r.is_read,
            read_at=r.read_at,
            created_at=r.created_at,
        )
        for r in rows
    ]


@router.get("/unread-count")
def get_unread_count(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, int]:
    count = db.scalar(
        select(func.count(Notification.id)).where(
            Notification.recipient_user_id == current_user.id,
            Notification.is_read.is_(False),
        )
    )
    return {"unread_count": int(count or 0)}


@router.post("/{notification_id}/read")
def mark_notification_read(
    notification_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    n = db.get(Notification, notification_id)
    if not n or n.recipient_user_id != current_user.id:
        raise HTTPException(status_code=404, detail="Notification not found.")
    if not n.is_read:
        n.is_read = True
        n.read_at = datetime.now(timezone.utc)
        db.commit()
    return {"message": "Marked as read."}


@router.post("/read-all")
def mark_all_notifications_read(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    now = datetime.now(timezone.utc)
    db.execute(
        update(Notification)
        .where(Notification.recipient_user_id == current_user.id, Notification.is_read.is_(False))
        .values(is_read=True, read_at=now)
    )
    db.commit()
    return {"message": "All notifications marked as read."}
