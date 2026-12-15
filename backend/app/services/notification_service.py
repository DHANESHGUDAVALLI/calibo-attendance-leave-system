import smtplib
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import routes
from app.core.config import get_settings
from app.db.seed import DEFAULT_SYSTEM_SETTINGS
from app.models.academy import Batch, Learner, LearnerBatch, Trainer, TrainerBatch
from app.models.calendar import Holiday
from app.models.enums import AssignmentStatus, EmailStatus, HolidayScope, UserRole
from app.models.leave import LeaveApplication
from app.models.notification import EmailDeliveryLog, Notification
from app.models.user import User
from app.services.calendar_service import get_setting_value


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _is_email_enabled_for_event(db: Session, event_type: str) -> bool:
    settings = get_settings()
    if not settings.EMAIL_ENABLED:
        return False
    prefs = get_setting_value(
        db, "email_notification_preferences", DEFAULT_SYSTEM_SETTINGS["email_notification_preferences"]
    )
    return bool(prefs.get(event_type, True))


def create_notification(
    db: Session,
    recipient_user_id: int,
    title: str,
    message: str,
    event_type: str,
    reference_type: str | None = None,
    reference_id: int | None = None,
    target_route: str | None = None,
) -> Notification:
    n = Notification(
        recipient_user_id=recipient_user_id,
        title=title,
        message=message,
        event_type=event_type,
        reference_type=reference_type,
        reference_id=reference_id,
        target_route=target_route,
    )
    db.add(n)
    db.flush()
    return n


def queue_email_notification(
    db: Session,
    recipient_email: str,
    event_type: str,
    subject: str,
    body_text: str,
    notification_id: int | None = None,
) -> EmailDeliveryLog | None:
    if not _is_email_enabled_for_event(db, event_type):
        return None
    log = EmailDeliveryLog(
        notification_id=notification_id,
        recipient_email=recipient_email,
        event_type=event_type,
        subject=subject,
        body_text=body_text,
        status=EmailStatus.PENDING,
        attempt_count=0,
        next_retry_at=_utcnow(),
    )
    db.add(log)
    db.flush()
    return log


def dispatch_pending_emails(db: Session, limit: int = 50) -> int:
    settings = get_settings()
    now = _utcnow()
    pending = db.scalars(
        select(EmailDeliveryLog)
        .where(
            EmailDeliveryLog.status.in_([EmailStatus.PENDING, EmailStatus.FAILED]),
            EmailDeliveryLog.attempt_count < 3,
            (EmailDeliveryLog.next_retry_at.is_(None)) | (EmailDeliveryLog.next_retry_at <= now),
        )
        .limit(limit)
    ).all()

    sent_count = 0
    for item in pending:
        item.attempt_count += 1
        try:
            msg = EmailMessage()
            msg["Subject"] = item.subject
            msg["From"] = settings.SMTP_FROM_EMAIL
            msg["To"] = item.recipient_email
            msg.set_content(item.body_text)

            with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=5) as server:
                if settings.SMTP_USE_TLS:
                    server.starttls()
                if settings.SMTP_USER:
                    server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
                server.send_message(msg)

            item.status = EmailStatus.SENT
            item.sent_at = now
            item.last_error = None
            sent_count += 1
        except Exception as exc:
            item.status = EmailStatus.FAILED
            item.last_error = str(exc)[:500]
            item.next_retry_at = now + timedelta(minutes=5 * item.attempt_count)
    db.commit()
    return sent_count


def _get_active_admin_users(db: Session) -> list[User]:
    return list(db.scalars(select(User).where(User.role == UserRole.ADMIN, User.is_active.is_(True))).all())


def _get_batch_trainer_users(db: Session, batch_id: int) -> list[User]:
    links = db.scalars(
        select(TrainerBatch).where(TrainerBatch.batch_id == batch_id, TrainerBatch.is_active.is_(True))
    ).all()
    users: list[User] = []
    for l in links:
        t = db.get(Trainer, l.trainer_id)
        if t:
            u = db.get(User, t.user_id)
            if u and u.is_active:
                users.append(u)
    return users


def notify_account_created(db: Session, user: User, temp_password: str) -> None:
    n = create_notification(
        db,
        user.id,
        "Welcome to Calibo AI Academy",
        "Your account has been created. Please change your temporary password on first login.",
        "ACCOUNT_CREATED",
        "user",
        user.id,
        routes.CHANGE_PASSWORD,
    )
    queue_email_notification(
        db,
        user.email,
        "ACCOUNT_CREATED",
        "Calibo AI Academy — Account Created",
        (
            f"Hello {user.username},\n\n"
            f"Your {user.role.value} account has been created.\n"
            f"Username: {user.username}\n"
            f"Temporary Password: {temp_password}\n\n"
            "You must change your password upon first login."
        ),
        n.id,
    )


def notify_leave_submitted(db: Session, app_obj: LeaveApplication, learner: Learner, batch: Batch) -> None:
    recipients = _get_batch_trainer_users(db, batch.id) + _get_active_admin_users(db)
    seen: set[int] = set()
    for u in recipients:
        if u.id in seen:
            continue
        seen.add(u.id)
        n = create_notification(
            db,
            u.id,
            "New Leave Request Submitted",
            f"{learner.full_name} ({batch.batch_name}) applied for {app_obj.leave_type.value} leave ({app_obj.from_date} to {app_obj.to_date}).",
            "LEAVE_SUBMITTED",
            "leave_application",
            app_obj.id,
            routes.LEAVES,
        )
        queue_email_notification(
            db,
            u.email,
            "LEAVE_SUBMITTED",
            f"New Leave Request — {learner.full_name}",
            n.message,
            n.id,
        )


def notify_leave_decision(
    db: Session, learner_user: User, app_obj: LeaveApplication, decision: str, remarks: str | None
) -> None:
    msg = f"Your leave request ({app_obj.from_date} to {app_obj.to_date}) was {decision}."
    if remarks:
        msg += f" Remarks: {remarks}"
    n = create_notification(
        db,
        learner_user.id,
        f"Leave Request {decision.title()}",
        msg,
        "LEAVE_DECISION",
        "leave_application",
        app_obj.id,
        routes.LEAVES,
    )
    queue_email_notification(db, learner_user.email, "LEAVE_DECISION", n.title, msg, n.id)


def notify_leave_revoked(db: Session, learner_user: User, app_obj: LeaveApplication, reason: str) -> None:
    msg = f"Your approved leave ({app_obj.from_date} to {app_obj.to_date}) was revoked by Admin. Reason: {reason}"
    n = create_notification(
        db,
        learner_user.id,
        "Approved Leave Revoked",
        msg,
        "LEAVE_REVOKED",
        "leave_application",
        app_obj.id,
        routes.LEAVES,
    )
    queue_email_notification(db, learner_user.email, "LEAVE_REVOKED", n.title, msg, n.id)


def notify_attendance_corrected(db: Session, learner_user: User, attendance_date: date, new_status: str) -> None:
    msg = f"Your attendance for {attendance_date.isoformat()} was updated to {new_status}."
    n = create_notification(
        db,
        learner_user.id,
        "Attendance Updated",
        msg,
        "ATTENDANCE_CORRECTED",
        "attendance",
        None,
        routes.ATTENDANCE,
    )
    queue_email_notification(db, learner_user.email, "ATTENDANCE_CORRECTED", n.title, msg, n.id)


def notify_transfer_scheduled(db: Session, learner_user: User, target_batch: Batch, effective_date: date) -> None:
    msg = f"Your batch transfer to {target_batch.batch_name} is scheduled for {effective_date.isoformat()}."
    n = create_notification(
        db, learner_user.id, "Batch Transfer Scheduled", msg, "BATCH_TRANSFER", "batch", target_batch.id, routes.DASHBOARD
    )
    queue_email_notification(db, learner_user.email, "BATCH_TRANSFER", n.title, msg, n.id)
    for admin in _get_active_admin_users(db):
        create_notification(
            db,
            admin.id,
            "Batch Transfer Scheduled",
            f"Learner {learner_user.username} scheduled to transfer to {target_batch.batch_name} on {effective_date.isoformat()}.",
            "BATCH_TRANSFER",
            "batch",
            target_batch.id,
            routes.ADMIN_LEARNERS,
        )


def notify_transfer_effective(
    db: Session, learner_user: User, learner: Learner, prev_batch: Batch, target_batch: Batch, effective_date: date
) -> None:
    msg = f"Your transfer from {prev_batch.batch_name} to {target_batch.batch_name} is now effective ({effective_date.isoformat()})."
    n = create_notification(
        db, learner_user.id, "Batch Transfer Effective", msg, "BATCH_TRANSFER", "batch", target_batch.id, routes.DASHBOARD
    )
    queue_email_notification(db, learner_user.email, "BATCH_TRANSFER", n.title, msg, n.id)

    for u in _get_batch_trainer_users(db, prev_batch.id) + _get_batch_trainer_users(db, target_batch.id):
        create_notification(
            db,
            u.id,
            "Learner Batch Transfer",
            f"{learner.full_name} transferred from {prev_batch.batch_name} to {target_batch.batch_name} effective {effective_date.isoformat()}.",
            "BATCH_TRANSFER",
            "batch",
            target_batch.id,
            routes.ATTENDANCE,
        )


def notify_holiday_change(db: Session, holiday: Holiday, action: str) -> None:
    batch_ids: list[int] = []
    if holiday.scope == HolidayScope.BATCH and holiday.batch_id:
        batch_ids = [holiday.batch_id]
    else:
        batch_ids = [b.id for b in db.scalars(select(Batch)).all()]

    seen: set[int] = set()
    for bid in batch_ids:
        for tu in _get_batch_trainer_users(db, bid):
            if tu.id not in seen:
                seen.add(tu.id)
                create_notification(
                    db,
                    tu.id,
                    f"Holiday {action.title()}: {holiday.name}",
                    f"Holiday '{holiday.name}' on {holiday.holiday_date.isoformat()} was {action.lower()}.",
                    "HOLIDAY_UPDATED",
                    "holiday",
                    holiday.id,
                    routes.DASHBOARD,
                )
        lbs = db.scalars(
            select(LearnerBatch).where(LearnerBatch.batch_id == bid, LearnerBatch.status == AssignmentStatus.ACTIVE)
        ).all()
        for lb in lbs:
            l = db.get(Learner, lb.learner_id)
            if l and l.user_id not in seen:
                u = db.get(User, l.user_id)
                if u and u.is_active:
                    seen.add(u.id)
                    create_notification(
                        db,
                        u.id,
                        f"Holiday {action.title()}: {holiday.name}",
                        f"Holiday '{holiday.name}' on {holiday.holiday_date.isoformat()} was {action.lower()}.",
                        "HOLIDAY_UPDATED",
                        "holiday",
                        holiday.id,
                        routes.ATTENDANCE,
                    )
