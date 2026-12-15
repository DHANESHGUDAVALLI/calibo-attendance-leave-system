from datetime import date, datetime, timedelta, timezone
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.academy import Batch, Learner, LearnerBatch
from app.models.enums import AssignmentStatus, BatchStatus, JobStatus, JobType, LeaveAction, LeaveStatus
from app.models.leave import LeaveApplication, LeaveApproval
from app.models.notification import ScheduledJob
from app.models.user import User
from app.services.notification_service import notify_transfer_effective, notify_transfer_scheduled


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def schedule_or_execute_transfer(
    db: Session,
    learner_id: int,
    target_batch_id: int,
    effective_date: date,
    admin_user_id: int,
) -> dict:
    today = date.today()
    if effective_date < today:
        raise HTTPException(status_code=400, detail="Normal batch transfers cannot use a past effective date.")

    learner = db.get(Learner, learner_id)
    if not learner:
        raise HTTPException(status_code=404, detail="Learner not found.")
    l_user = db.get(User, learner.user_id)
    if not l_user or not l_user.is_active:
        raise HTTPException(status_code=400, detail="Cannot transfer an inactive learner.")

    target_batch = db.get(Batch, target_batch_id)
    if not target_batch or target_batch.status != BatchStatus.ACTIVE:
        raise HTTPException(status_code=400, detail="Target batch must exist and be ACTIVE.")

    current_lb = db.scalar(
        select(LearnerBatch).where(
            LearnerBatch.learner_id == learner.id,
            LearnerBatch.status == AssignmentStatus.ACTIVE,
        )
    )
    if not current_lb:
        raise HTTPException(status_code=400, detail="Learner has no active batch assignment.")
    if current_lb.batch_id == target_batch_id:
        raise HTTPException(status_code=400, detail="Learner is already assigned to the target batch.")

    # The effective date must be a real day inside the target batch, and the
    # transfer must produce a valid (non-empty) interval in the current batch.
    if not (target_batch.start_date <= effective_date <= target_batch.end_date):
        raise HTTPException(
            status_code=400,
            detail=(
                "Transfer effective date must fall within the target batch dates "
                f"({target_batch.start_date.isoformat()} to {target_batch.end_date.isoformat()})."
            ),
        )
    if effective_date <= current_lb.effective_start_date:
        raise HTTPException(
            status_code=400,
            detail=(
                "Transfer effective date must be after the current batch assignment start date "
                f"({current_lb.effective_start_date.isoformat()})."
            ),
        )
    current_batch = db.get(Batch, current_lb.batch_id)
    if current_batch and effective_date > current_batch.end_date:
        raise HTTPException(
            status_code=400,
            detail=(
                "Transfer effective date cannot be after the current batch end date "
                f"({current_batch.end_date.isoformat()})."
            ),
        )

    # Block transfer if learner has APPROVED leaves covering dates >= effective_date
    future_approved = db.scalars(
        select(LeaveApplication).where(
            LeaveApplication.learner_id == learner.id,
            LeaveApplication.batch_id == current_lb.batch_id,
            LeaveApplication.status == LeaveStatus.APPROVED,
            LeaveApplication.to_date >= effective_date,
        )
    ).all()
    if future_approved:
        raise HTTPException(
            status_code=409,
            detail="Learner has approved leave(s) on or after the transfer effective date. Revoke/resolve them first.",
        )

    if effective_date == today:
        _execute_transfer_internal(db, learner, current_lb, target_batch, effective_date, admin_user_id)
        db.commit()
        return {"status": "COMPLETED", "message": "Batch transfer executed immediately."}

    # Cancel any previous pending scheduled transfer for this learner
    existing_sched = db.scalars(
        select(LearnerBatch).where(
            LearnerBatch.learner_id == learner.id,
            LearnerBatch.status == AssignmentStatus.SCHEDULED,
        )
    ).all()
    for s in existing_sched:
        s.status = AssignmentStatus.ENDED
        s.effective_end_date = today

    sched_lb = LearnerBatch(
        learner_id=learner.id,
        batch_id=target_batch.id,
        course_id=target_batch.course_id,
        effective_start_date=effective_date,
        effective_end_date=None,
        status=AssignmentStatus.SCHEDULED,
        created_by=admin_user_id,
    )
    db.add(sched_lb)
    db.flush()

    db.add(
        ScheduledJob(
            job_type=JobType.BATCH_TRANSFER,
            reference_id=sched_lb.id,
            scheduled_for=datetime.combine(effective_date, datetime.min.time(), tzinfo=timezone.utc),
            status=JobStatus.PENDING,
        )
    )
    notify_transfer_scheduled(db, l_user, target_batch, effective_date)
    db.commit()
    return {"status": "SCHEDULED", "message": f"Batch transfer scheduled for {effective_date.isoformat()}."}


def _execute_transfer_internal(
    db: Session,
    learner: Learner,
    current_lb: LearnerBatch,
    target_batch: Batch,
    effective_date: date,
    actor_user_id: int | None,
    scheduled_lb: LearnerBatch | None = None,
) -> None:
    prev_batch_id = current_lb.batch_id
    current_lb.effective_end_date = effective_date - timedelta(days=1)
    current_lb.status = AssignmentStatus.ENDED

    if scheduled_lb is not None:
        scheduled_lb.status = AssignmentStatus.ACTIVE
    else:
        db.add(
            LearnerBatch(
                learner_id=learner.id,
                batch_id=target_batch.id,
                course_id=target_batch.course_id,
                effective_start_date=effective_date,
                effective_end_date=None,
                status=AssignmentStatus.ACTIVE,
                created_by=actor_user_id,
            )
        )

    # Auto-cancel PENDING leaves for the previous batch
    pending_leaves = db.scalars(
        select(LeaveApplication).where(
            LeaveApplication.learner_id == learner.id,
            LeaveApplication.batch_id == prev_batch_id,
            LeaveApplication.status == LeaveStatus.PENDING,
        )
    ).all()
    for pl in pending_leaves:
        pl.status = LeaveStatus.CANCELLED
        db.add(
            LeaveApproval(
                leave_application_id=pl.id,
                action=LeaveAction.CANCELLED,
                actor_id=actor_user_id,
                actor_role="SYSTEM",
                remarks="Cancelled due to batch transfer",
            )
        )

    l_user = db.get(User, learner.user_id)
    prev_batch = db.get(Batch, prev_batch_id)
    if l_user and prev_batch:
        notify_transfer_effective(db, l_user, learner, prev_batch, target_batch, effective_date)


def run_due_scheduled_transfers(db: Session) -> int:
    today = date.today()
    now = _utcnow()
    due_jobs = db.scalars(
        select(ScheduledJob).where(
            ScheduledJob.job_type == JobType.BATCH_TRANSFER,
            ScheduledJob.status == JobStatus.PENDING,
            ScheduledJob.scheduled_for <= now,
        )
    ).all()

    executed = 0
    for job in due_jobs:
        job.attempts += 1
        sched_lb = db.get(LearnerBatch, job.reference_id)
        if not sched_lb or sched_lb.status != AssignmentStatus.SCHEDULED:
            job.status = JobStatus.CANCELLED
            job.executed_at = now
            continue

        learner = db.get(Learner, sched_lb.learner_id)
        target_batch = db.get(Batch, sched_lb.batch_id)
        current_lb = db.scalar(
            select(LearnerBatch).where(
                LearnerBatch.learner_id == sched_lb.learner_id,
                LearnerBatch.status == AssignmentStatus.ACTIVE,
            )
        )
        if not learner or not target_batch or not current_lb:
            job.status = JobStatus.FAILED
            job.last_error = "Missing learner, target batch, or active assignment."
            continue

        # Ensure no future approved leaves block execution
        blocking = db.scalars(
            select(LeaveApplication).where(
                LeaveApplication.learner_id == learner.id,
                LeaveApplication.batch_id == current_lb.batch_id,
                LeaveApplication.status == LeaveStatus.APPROVED,
                LeaveApplication.to_date >= today,
            )
        ).all()
        if blocking:
            job.status = JobStatus.FAILED
            job.last_error = "Blocked by unresolved approved leave on or after effective date."
            continue

        _execute_transfer_internal(
            db=db,
            learner=learner,
            current_lb=current_lb,
            target_batch=target_batch,
            effective_date=sched_lb.effective_start_date,
            actor_user_id=sched_lb.created_by,
            scheduled_lb=sched_lb,
        )
        job.status = JobStatus.COMPLETED
        job.executed_at = now
        executed += 1

    db.commit()
    return executed
