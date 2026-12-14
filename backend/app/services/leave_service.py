from datetime import date, datetime, timezone
from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.storage import (
    StorageService,
    get_storage_service,
    sanitize_filename,
    validate_upload_file,
)
from app.db.seed import DEFAULT_SYSTEM_SETTINGS
from app.models.academy import Batch, Learner, LearnerBatch, Trainer, TrainerBatch
from app.models.attendance import Attendance, AttendanceAuditLog
from app.models.enums import (
    AssignmentStatus,
    AttendanceAuditAction,
    BatchStatus,
    HalfDaySession,
    LeaveAction,
    LeaveStatus,
    LeaveType,
    UserRole,
)
from app.models.leave import LeaveApplication, LeaveApproval, LeaveDocument
from app.models.user import User
from app.services.attendance_service import assert_trainer_assigned_to_batch
from app.services.calendar_service import get_setting_value, get_working_days_in_range, is_working_day
from app.services.leave_attendance_sync import (
    active_effects_for_leave,
    apply_leave_to_day,
    list_active_links,
    lock_assignment_for_update,
    withdraw_leave_from_day,
)
from app.services.notification_service import (
    notify_leave_decision,
    notify_leave_revoked,
    notify_leave_submitted,
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def leave_window(batch: Batch, assignment: LearnerBatch) -> tuple[date, date]:
    """Inclusive date range in which a leave application may fall.

    Intersects the batch start/end dates with the learner's effective assignment
    window, so leave can never be recorded outside the period the learner was
    actually attached to the batch.
    """
    start = max(batch.start_date, assignment.effective_start_date)
    end = batch.end_date
    if assignment.effective_end_date is not None and assignment.effective_end_date < end:
        end = assignment.effective_end_date
    return start, end


def validate_leave_window(
    batch: Batch, assignment: LearnerBatch, from_date: date, to_date: date
) -> tuple[date, date]:
    """Hard-block dates outside the learner's batch/assignment boundaries."""
    start, end = leave_window(batch, assignment)
    if from_date < start:
        raise HTTPException(
            status_code=400,
            detail=(
                "Leave cannot start before your effective batch assignment date "
                f"({start.isoformat()})."
            ),
        )
    if to_date > end:
        raise HTTPException(
            status_code=400,
            detail=(
                "Leave cannot end after your batch assignment / batch end date "
                f"({end.isoformat()})."
            ),
        )
    return start, end


def submit_leave_application(
    db: Session,
    learner_user: User,
    leave_type: LeaveType,
    half_day_session: HalfDaySession | None,
    from_date: date,
    to_date: date,
    reason: str,
    file_data: tuple[str, str | None, bytes] | None = None,
    storage: StorageService | None = None,
) -> LeaveApplication:
    learner = db.scalar(select(Learner).where(Learner.user_id == learner_user.id))
    if not learner:
        raise HTTPException(status_code=404, detail="Learner profile not found.")

    active_lb = db.scalar(
        select(LearnerBatch).where(
            LearnerBatch.learner_id == learner.id,
            LearnerBatch.status == AssignmentStatus.ACTIVE,
        )
    )
    if not active_lb:
        raise HTTPException(status_code=400, detail="No active batch assignment found.")

    batch = db.get(Batch, active_lb.batch_id)
    if not batch or batch.status != BatchStatus.ACTIVE:
        raise HTTPException(status_code=400, detail="Leave cannot be submitted for an Inactive or Completed batch.")

    if to_date < from_date:
        raise HTTPException(status_code=400, detail="To Date cannot precede From Date.")
    validate_leave_window(batch, active_lb, from_date, to_date)

    today = date.today()
    past_max = get_setting_value(
        db, "past_leave_max_days", DEFAULT_SYSTEM_SETTINGS["past_leave_max_days"]
    )["days"]
    if from_date < today:
        if past_max == 0:
            raise HTTPException(status_code=400, detail="Past-date leave applications are disallowed by Admin policy.")
        if (today - from_date).days > past_max:
            raise HTTPException(
                status_code=400,
                detail=f"Leave applications can only be submitted up to {past_max} calendar days in the past.",
            )

    if leave_type == LeaveType.HALF_DAY:
        if from_date != to_date:
            raise HTTPException(status_code=400, detail="Half-Day Leave must be for a single calendar date.")
        if half_day_session is None:
            raise HTTPException(status_code=400, detail="Session (FIRST_HALF or SECOND_HALF) is required for Half-Day Leave.")
        working, non_work_reason = is_working_day(db, batch, from_date)
        if not working:
            raise HTTPException(status_code=400, detail=f"Selected date is not a working day ({non_work_reason}).")
        working_days = [from_date]
    else:
        working_days = get_working_days_in_range(db, batch, from_date, to_date)
        if not working_days:
            raise HTTPException(
                status_code=400,
                detail="Leave application contains only holidays or non-working days.",
            )

    # Overlap check against PENDING or APPROVED leaves
    existing_leaves = db.scalars(
        select(LeaveApplication).where(
            LeaveApplication.learner_id == learner.id,
            LeaveApplication.status.in_([LeaveStatus.PENDING, LeaveStatus.APPROVED]),
            LeaveApplication.from_date <= to_date,
            LeaveApplication.to_date >= from_date,
        )
    ).all()
    for ex in existing_leaves:
        if ex.leave_type == LeaveType.HALF_DAY and leave_type == LeaveType.HALF_DAY:
            if ex.from_date == from_date and ex.half_day_session != half_day_session:
                continue
        raise HTTPException(
            status_code=409,
            detail=f"Leave dates overlap with an existing {ex.status.value} leave ({ex.from_date} to {ex.to_date}).",
        )

    validated_upload = None
    if file_data is not None:
        fname, ctype, raw_bytes = file_data
        try:
            ext, mime = validate_upload_file(fname, ctype, raw_bytes)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        validated_upload = (fname, ext, mime, raw_bytes)

    app_obj = LeaveApplication(
        learner_id=learner.id,
        batch_id=batch.id,
        leave_type=leave_type,
        half_day_session=half_day_session if leave_type == LeaveType.HALF_DAY else None,
        from_date=from_date,
        to_date=to_date,
        reason=reason.strip(),
        status=LeaveStatus.PENDING,
    )
    db.add(app_obj)
    db.flush()

    if validated_upload is not None:
        fname, ext, mime, raw_bytes = validated_upload
        storage_service = storage or get_storage_service()
        s3_key = storage_service.upload_bytes(raw_bytes, ext, mime)
        db.add(
            LeaveDocument(
                leave_application_id=app_obj.id,
                original_filename=sanitize_filename(fname),
                mime_type=mime,
                file_size_bytes=len(raw_bytes),
                s3_key=s3_key,
                uploaded_by=learner_user.id,
            )
        )

    notify_leave_submitted(db, app_obj, learner, batch)
    db.commit()
    db.refresh(app_obj)
    return app_obj


def _authorize_leave_decision(db: Session, actor: User, app_obj: LeaveApplication) -> None:
    if actor.role == UserRole.ADMIN:
        return
    if actor.role == UserRole.TRAINER:
        authority = get_setting_value(
            db, "leave_approval_authority", DEFAULT_SYSTEM_SETTINGS["leave_approval_authority"]
        )["mode"]
        if authority != "TRAINER_ENABLED":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Leave approval is currently restricted to Administrators.",
            )
        assert_trainer_assigned_to_batch(db, actor, app_obj.batch_id)
        return
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient permissions.")


def _assert_leave_day_available(db: Session, app_obj: LeaveApplication, target_date: date) -> None:
    """Reject a second approved leave that would collide on the same day/session."""
    rec = db.scalar(
        select(Attendance).where(
            Attendance.learner_id == app_obj.learner_id,
            Attendance.batch_id == app_obj.batch_id,
            Attendance.attendance_date == target_date,
        )
    )
    if rec is None:
        return
    active = list_active_links(db, rec.id)
    if not active:
        return
    if app_obj.leave_type == LeaveType.FULL_DAY:
        raise HTTPException(
            status_code=409,
            detail=f"An approved leave already exists on {target_date.isoformat()}.",
        )
    if any(link.leave_session is None for link in active):
        raise HTTPException(
            status_code=409,
            detail=f"The whole day is already approved as leave on {target_date.isoformat()}.",
        )
    if any(link.leave_session == app_obj.half_day_session for link in active):
        raise HTTPException(
            status_code=409,
            detail=(
                f"An approved {app_obj.half_day_session.value} leave already exists on "
                f"{target_date.isoformat()}."
            ),
        )


def approve_leave_application(
    db: Session,
    actor: User,
    leave_id: int,
    remarks: str | None = None,
) -> LeaveApplication:
    # Row lock: two concurrent approvals must never interleave on the same application.
    app_obj = db.get(LeaveApplication, leave_id, with_for_update=True)
    if not app_obj:
        raise HTTPException(status_code=404, detail="Leave application not found.")
    _authorize_leave_decision(db, actor, app_obj)

    if app_obj.status != LeaveStatus.PENDING:
        raise HTTPException(status_code=400, detail="Only PENDING leave applications can be approved.")

    batch = db.get(Batch, app_obj.batch_id)
    if not batch:
        raise HTTPException(status_code=404, detail="Batch not found.")

    # Lock the learner's assignment covering the requested range. This serialises
    # concurrent approvals for the same learner and guarantees the second approval
    # sees the first one's link.
    assignment = lock_assignment_for_update(
        db, app_obj.learner_id, app_obj.batch_id, app_obj.from_date, app_obj.to_date
    )
    if not assignment:
        raise HTTPException(
            status_code=400,
            detail=(
                "Leave dates no longer fit within the learner's effective batch assignment "
                f"({app_obj.from_date.isoformat()} to {app_obj.to_date.isoformat()}). "
                "Reject the application and ask the learner to re-apply for valid dates."
            ),
        )
    validate_leave_window(batch, assignment, app_obj.from_date, app_obj.to_date)

    working_days = get_working_days_in_range(db, batch, app_obj.from_date, app_obj.to_date)
    if not working_days:
        raise HTTPException(
            status_code=400,
            detail="Leave application contains only holidays or non-working days.",
        )

    # Validate every day before mutating anything.
    for d in working_days:
        _assert_leave_day_available(db, app_obj, d)

    app_obj.status = LeaveStatus.APPROVED
    db.add(
        LeaveApproval(
            leave_application_id=app_obj.id,
            action=LeaveAction.APPROVED,
            actor_id=actor.id,
            actor_role=actor.role.value,
            remarks=remarks,
        )
    )

    for d in working_days:
        change = apply_leave_to_day(db, app_obj, d, actor.id)
        db.add(
            AttendanceAuditLog(
                attendance_id=change.attendance.id,
                learner_id=app_obj.learner_id,
                batch_id=app_obj.batch_id,
                attendance_date=d,
                action_type=AttendanceAuditAction.LEAVE_APPLY,
                previous_status=change.previous_status,
                new_status=change.new_status,
                previous_session=change.previous_session,
                new_session=change.new_session,
                reason=f"Leave #{app_obj.id} approved",
                actor_id=actor.id,
                actor_role=actor.role.value,
            )
        )

    learner = db.get(Learner, app_obj.learner_id)
    l_user = db.get(User, learner.user_id) if learner else None
    if l_user:
        notify_leave_decision(db, l_user, app_obj, "APPROVED", remarks)

    db.commit()
    db.refresh(app_obj)
    return app_obj


def reject_leave_application(
    db: Session,
    actor: User,
    leave_id: int,
    remarks: str | None = None,
) -> LeaveApplication:
    app_obj = db.get(LeaveApplication, leave_id)
    if not app_obj:
        raise HTTPException(status_code=404, detail="Leave application not found.")
    _authorize_leave_decision(db, actor, app_obj)

    if app_obj.status != LeaveStatus.PENDING:
        raise HTTPException(status_code=400, detail="Only PENDING leave applications can be rejected.")

    app_obj.status = LeaveStatus.REJECTED
    db.add(
        LeaveApproval(
            leave_application_id=app_obj.id,
            action=LeaveAction.REJECTED,
            actor_id=actor.id,
            actor_role=actor.role.value,
            remarks=remarks,
        )
    )
    learner = db.get(Learner, app_obj.learner_id)
    l_user = db.get(User, learner.user_id) if learner else None
    if l_user:
        notify_leave_decision(db, l_user, app_obj, "REJECTED", remarks)

    db.commit()
    db.refresh(app_obj)
    return app_obj


def cancel_pending_leave(db: Session, learner_user: User, leave_id: int) -> LeaveApplication:
    learner = db.scalar(select(Learner).where(Learner.user_id == learner_user.id))
    app_obj = db.get(LeaveApplication, leave_id)
    if not app_obj or not learner or app_obj.learner_id != learner.id:
        raise HTTPException(status_code=404, detail="Leave application not found.")
    if app_obj.status != LeaveStatus.PENDING:
        raise HTTPException(status_code=400, detail="Only PENDING leave requests can be cancelled.")

    app_obj.status = LeaveStatus.CANCELLED
    db.add(
        LeaveApproval(
            leave_application_id=app_obj.id,
            action=LeaveAction.CANCELLED,
            actor_id=learner_user.id,
            actor_role=learner_user.role.value,
            remarks="Cancelled by learner",
        )
    )
    db.commit()
    db.refresh(app_obj)
    return app_obj


def revoke_approved_leave(
    db: Session,
    admin: User,
    leave_id: int,
    reason: str,
) -> LeaveApplication:
    app_obj = db.get(LeaveApplication, leave_id, with_for_update=True)
    if not app_obj:
        raise HTTPException(status_code=404, detail="Leave application not found.")
    if app_obj.status != LeaveStatus.APPROVED:
        raise HTTPException(status_code=400, detail="Only APPROVED leave applications can be revoked.")

    links = active_effects_for_leave(db, app_obj.id)
    if not links:
        # Never guess the previous state from an incomplete audit trail.
        legacy_rows = db.scalars(
            select(Attendance).where(Attendance.leave_application_id == app_obj.id)
        ).all()
        if legacy_rows:
            raise HTTPException(
                status_code=409,
                detail=(
                    "This leave was approved before attendance/leave link tracking existed. "
                    "Run the attendance-leave link backfill before revoking it."
                ),
            )

    app_obj.status = LeaveStatus.REVOKED
    db.add(
        LeaveApproval(
            leave_application_id=app_obj.id,
            action=LeaveAction.REVOKED,
            actor_id=admin.id,
            actor_role=admin.role.value,
            remarks=reason.strip(),
        )
    )

    for link in links:
        change = withdraw_leave_from_day(db, link, admin.id)
        if change is None:
            continue
        # Attendance history is retained: the row is recomputed, never deleted.
        db.add(
            AttendanceAuditLog(
                attendance_id=change.attendance.id,
                learner_id=change.attendance.learner_id,
                batch_id=change.attendance.batch_id,
                attendance_date=change.attendance.attendance_date,
                action_type=AttendanceAuditAction.LEAVE_REVOKE,
                previous_status=change.previous_status,
                new_status=change.new_status,
                previous_session=change.previous_session,
                new_session=change.new_session,
                reason=reason.strip(),
                actor_id=admin.id,
                actor_role=admin.role.value,
            )
        )

    learner = db.get(Learner, app_obj.learner_id)
    l_user = db.get(User, learner.user_id) if learner else None
    if l_user:
        notify_leave_revoked(db, l_user, app_obj, reason.strip())

    db.commit()
    db.refresh(app_obj)
    return app_obj
