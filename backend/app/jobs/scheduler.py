from datetime import datetime, timedelta, timezone
from apscheduler.schedulers.background import BackgroundScheduler
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import routes
from app.db.seed import DEFAULT_SYSTEM_SETTINGS
from app.db.session import SessionLocal
from app.models.academy import Learner
from app.models.enums import JobStatus, JobType, LeaveStatus
from app.models.leave import LeaveApplication
from app.models.notification import ScheduledJob
from app.services.calendar_service import get_setting_value
from app.services.notification_service import (
    _get_active_admin_users,
    _get_batch_trainer_users,
    create_notification,
    dispatch_pending_emails,
    queue_email_notification,
)
from app.services.transfer_service import run_due_scheduled_transfers

scheduler = BackgroundScheduler(timezone="UTC")


def run_pending_leave_reminders(db: Session) -> int:
    now = datetime.now(timezone.utc)
    hours = get_setting_value(
        db, "pending_leave_reminder_hours", DEFAULT_SYSTEM_SETTINGS["pending_leave_reminder_hours"]
    )["hours"]
    cutoff = now - timedelta(hours=hours)

    overdue = db.scalars(
        select(LeaveApplication).where(
            LeaveApplication.status == LeaveStatus.PENDING,
            LeaveApplication.submitted_at <= cutoff,
        )
    ).all()

    sent = 0
    for app_obj in overdue:
        already = db.scalar(
            select(ScheduledJob).where(
                ScheduledJob.job_type == JobType.PENDING_LEAVE_REMINDER,
                ScheduledJob.reference_id == app_obj.id,
                ScheduledJob.status == JobStatus.COMPLETED,
            )
        )
        if already:
            continue

        learner = db.get(Learner, app_obj.learner_id)
        recipients = _get_batch_trainer_users(db, app_obj.batch_id) + _get_active_admin_users(db)
        seen: set[int] = set()
        for u in recipients:
            if u.id in seen:
                continue
            seen.add(u.id)
            n = create_notification(
                db,
                u.id,
                "Pending Leave Reminder",
                f"Leave request #{app_obj.id} for {learner.full_name if learner else 'Learner'} has been pending for over {hours} hours.",
                "PENDING_LEAVE_REMINDER",
                "leave_application",
                app_obj.id,
                routes.LEAVES,
            )
            queue_email_notification(db, u.email, "PENDING_LEAVE_REMINDER", n.title, n.message, n.id)

        db.add(
            ScheduledJob(
                job_type=JobType.PENDING_LEAVE_REMINDER,
                reference_id=app_obj.id,
                scheduled_for=now,
                status=JobStatus.COMPLETED,
                attempts=1,
                executed_at=now,
            )
        )
        sent += 1

    db.commit()
    return sent


def _tick_jobs() -> None:
    with SessionLocal() as db:
        run_due_scheduled_transfers(db)
        run_pending_leave_reminders(db)
        dispatch_pending_emails(db)


def start_scheduler() -> None:
    if not scheduler.running:
        scheduler.add_job(_tick_jobs, "interval", seconds=60, id="calibo_periodic_jobs", replace_existing=True)
        scheduler.start()


def stop_scheduler() -> None:
    if scheduler.running:
        scheduler.shutdown(wait=False)
