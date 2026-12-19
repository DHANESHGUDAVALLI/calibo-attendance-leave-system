from datetime import date, datetime, timezone
from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.seed import DEFAULT_SYSTEM_SETTINGS
from app.models.academy import Batch, Learner, LearnerBatch, Trainer, TrainerBatch
from app.models.attendance import Attendance, AttendanceAuditLog
from app.models.enums import (
    AttendanceAuditAction,
    BatchStatus,
    DayMode,
    FullDayStatus,
    UserRole,
)
from app.models.user import User
from app.schemas.attendance import AdminOverrideAttendanceRequest, AttendanceMarkItem
from app.services.attendance_state import (
    EffectiveState,
    apply_remaining_half_to_base,
    base_state_of,
    format_status as _format_status,
    set_base_state,
    write_effective_state,
)
from app.services.calendar_service import get_setting_value, is_working_day
from app.services.leave_attendance_sync import (
    ensure_base_state,
    list_active_links,
    recompute_attendance_day,
)
from app.services.notification_service import notify_attendance_corrected


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def assert_trainer_assigned_to_batch(db: Session, user: User, batch_id: int) -> Trainer:
    trainer = db.scalar(select(Trainer).where(Trainer.user_id == user.id))
    if not trainer:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Trainer profile not found.")
    link = db.scalar(
        select(TrainerBatch).where(
            TrainerBatch.trainer_id == trainer.id,
            TrainerBatch.batch_id == batch_id,
            TrainerBatch.is_active.is_(True),
        )
    )
    if not link:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You are not assigned to this batch.")
    return trainer


def get_learner_assignment_on_date(
    db: Session, learner_id: int, batch_id: int, target_date: date
) -> LearnerBatch | None:
    return db.scalar(
        select(LearnerBatch).where(
            LearnerBatch.learner_id == learner_id,
            LearnerBatch.batch_id == batch_id,
            LearnerBatch.effective_start_date <= target_date,
            (LearnerBatch.effective_end_date.is_(None)) | (LearnerBatch.effective_end_date >= target_date),
        )
    )


def mark_batch_attendance(
    db: Session,
    actor: User,
    batch_id: int,
    attendance_date: date,
    items: list[AttendanceMarkItem],
) -> int:
    seen: set[int] = set()
    duplicates: list[int] = []
    for item in items:
        if item.learner_id in seen and item.learner_id not in duplicates:
            duplicates.append(item.learner_id)
        seen.add(item.learner_id)
    if duplicates:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Duplicate learner_id values are not allowed in attendance items: "
                + ", ".join(str(learner_id) for learner_id in duplicates)
            ),
        )

    today = date.today()
    if attendance_date > today:
        raise HTTPException(status_code=400, detail="Attendance cannot be marked or corrected for future dates.")

    batch = db.get(Batch, batch_id)
    if not batch:
        raise HTTPException(status_code=404, detail="Batch not found.")
    if batch.status != BatchStatus.ACTIVE:
        raise HTTPException(status_code=400, detail="Attendance cannot be marked for Inactive or Completed batches.")

    if actor.role == UserRole.TRAINER:
        assert_trainer_assigned_to_batch(db, actor, batch_id)
        max_days = get_setting_value(
            db, "trainer_correction_days", DEFAULT_SYSTEM_SETTINGS["trainer_correction_days"]
        )["days"]
        if (today - attendance_date).days > max_days:
            raise HTTPException(
                status_code=403,
                detail=f"Trainer correction period ({max_days} calendar days) has expired for this date.",
            )

    working, reason = is_working_day(db, batch, attendance_date)
    if not working:
        raise HTTPException(status_code=400, detail=f"Cannot mark attendance on non-working day ({reason}).")

    if attendance_date < batch.start_date or attendance_date > batch.end_date:
        raise HTTPException(status_code=400, detail="Attendance date is outside the batch start/end dates.")

    updated_count = 0
    for item in items:
        learner = db.get(Learner, item.learner_id)
        if not learner:
            raise HTTPException(status_code=404, detail=f"Learner {item.learner_id} not found.")
        l_user = db.get(User, learner.user_id)
        if not l_user or not l_user.is_active:
            raise HTTPException(status_code=400, detail=f"Learner {learner.full_name} is inactive.")

        assignment = get_learner_assignment_on_date(db, learner.id, batch_id, attendance_date)
        if not assignment:
            raise HTTPException(
                status_code=400,
                detail=f"Learner {learner.full_name} was not assigned to this batch on {attendance_date}.",
            )

        existing = db.scalar(
            select(Attendance)
            .where(
                Attendance.learner_id == learner.id,
                Attendance.batch_id == batch_id,
                Attendance.attendance_date == attendance_date,
            )
            .with_for_update()
        )

        if existing:
            if existing.day_mode == DayMode.FULL_DAY and existing.full_day_status == FullDayStatus.ON_LEAVE:
                raise HTTPException(
                    status_code=403,
                    detail=f"Learner {learner.full_name} has an approved leave on {attendance_date}. Use Admin override or leave revocation.",
                )

            prev_status, prev_session = _format_status(existing)

            if existing.day_mode == DayMode.UNMARKED:
                # A row retained after a leave revocation: mark it as a fresh initial record.
                if item.full_day_status is None or item.full_day_status == FullDayStatus.ON_LEAVE:
                    raise HTTPException(
                        status_code=400,
                        detail="Initial attendance status must be PRESENT, ABSENT, or LATE.",
                    )
                now = _utcnow()
                existing.day_mode = DayMode.FULL_DAY
                existing.full_day_status = item.full_day_status
                existing.marked_by = actor.id
                existing.marked_at = now
                set_base_state(
                    existing,
                    EffectiveState(day_mode=DayMode.FULL_DAY, full_day_status=item.full_day_status),
                    actor.id,
                    now,
                )
                new_status, new_session = _format_status(existing)
                db.add(
                    AttendanceAuditLog(
                        attendance_id=existing.id,
                        learner_id=learner.id,
                        batch_id=batch_id,
                        attendance_date=attendance_date,
                        action_type=AttendanceAuditAction.INITIAL_MARK,
                        previous_status=prev_status,
                        new_status=new_status,
                        previous_session=prev_session,
                        new_session=new_session,
                        reason=None,
                        actor_id=actor.id,
                        actor_role=actor.role.value,
                    )
                )
                updated_count += 1
                continue

            if existing.day_mode in (DayMode.HALF_DAY_LEAVE, DayMode.PARTIAL_DAY):
                if item.remaining_half_status is None:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Learner {learner.full_name} has Half-Day Leave; provide remaining_half_status.",
                    )
                if existing.remaining_half_status is not None and existing.remaining_half_status != item.remaining_half_status:
                    if not item.reason or not item.reason.strip():
                        raise HTTPException(
                            status_code=400,
                            detail=f"Correction reason is mandatory when updating attendance for {learner.full_name}.",
                        )
                    now = _utcnow()
                    base = ensure_base_state(db, existing)
                    set_base_state(
                        existing,
                        apply_remaining_half_to_base(base, item.remaining_half_status),
                        actor.id,
                        now,
                    )
                    existing.remaining_half_status = item.remaining_half_status
                    if not list_active_links(db, existing.id):
                        write_effective_state(existing, base_state_of(existing))
                    existing.marked_by = actor.id
                    existing.marked_at = now
                    new_status, new_session = _format_status(existing)
                    db.add(
                        AttendanceAuditLog(
                            attendance_id=existing.id,
                            learner_id=learner.id,
                            batch_id=batch_id,
                            attendance_date=attendance_date,
                            action_type=AttendanceAuditAction.CORRECTION,
                            previous_status=prev_status,
                            new_status=new_status,
                            previous_session=prev_session,
                            new_session=new_session,
                            reason=item.reason.strip(),
                            actor_id=actor.id,
                            actor_role=actor.role.value,
                        )
                    )
                    notify_attendance_corrected(db, l_user, attendance_date, new_status or "")
                    updated_count += 1
                elif existing.remaining_half_status is None:
                    now = _utcnow()
                    base = ensure_base_state(db, existing)
                    set_base_state(
                        existing,
                        apply_remaining_half_to_base(base, item.remaining_half_status),
                        actor.id,
                        now,
                    )
                    existing.remaining_half_status = item.remaining_half_status
                    if not list_active_links(db, existing.id):
                        write_effective_state(existing, base_state_of(existing))
                    existing.marked_by = actor.id
                    existing.marked_at = now
                    new_status, new_session = _format_status(existing)
                    db.add(
                        AttendanceAuditLog(
                            attendance_id=existing.id,
                            learner_id=learner.id,
                            batch_id=batch_id,
                            attendance_date=attendance_date,
                            action_type=AttendanceAuditAction.INITIAL_MARK,
                            previous_status=prev_status,
                            new_status=new_status,
                            previous_session=prev_session,
                            new_session=new_session,
                            reason=None,
                            actor_id=actor.id,
                            actor_role=actor.role.value,
                        )
                    )
                    updated_count += 1
                continue

            # Existing FULL_DAY record
            if item.full_day_status is None or item.full_day_status == FullDayStatus.ON_LEAVE:
                raise HTTPException(
                    status_code=400,
                    detail="Provide PRESENT, ABSENT, or LATE for full-day attendance.",
                )
            if existing.full_day_status != item.full_day_status:
                if not item.reason or not item.reason.strip():
                    raise HTTPException(
                        status_code=400,
                        detail=f"Correction reason is mandatory when editing attendance for {learner.full_name}.",
                    )
                now = _utcnow()
                existing.full_day_status = item.full_day_status
                existing.marked_by = actor.id
                existing.marked_at = now
                set_base_state(
                    existing,
                    EffectiveState(day_mode=DayMode.FULL_DAY, full_day_status=item.full_day_status),
                    actor.id,
                    now,
                )
                new_status, new_session = _format_status(existing)
                db.add(
                    AttendanceAuditLog(
                        attendance_id=existing.id,
                        learner_id=learner.id,
                        batch_id=batch_id,
                        attendance_date=attendance_date,
                        action_type=AttendanceAuditAction.CORRECTION,
                        previous_status=prev_status,
                        new_status=new_status,
                        previous_session=prev_session,
                        new_session=new_session,
                        reason=item.reason.strip(),
                        actor_id=actor.id,
                        actor_role=actor.role.value,
                    )
                )
                notify_attendance_corrected(db, l_user, attendance_date, new_status or "")
                updated_count += 1
        else:
            if item.full_day_status is None or item.full_day_status == FullDayStatus.ON_LEAVE:
                raise HTTPException(
                    status_code=400,
                    detail="Initial attendance status must be PRESENT, ABSENT, or LATE.",
                )
            now = _utcnow()
            rec = Attendance(
                learner_id=learner.id,
                batch_id=batch_id,
                attendance_date=attendance_date,
                day_mode=DayMode.FULL_DAY,
                full_day_status=item.full_day_status,
                marked_by=actor.id,
                marked_at=now,
                base_day_mode=DayMode.FULL_DAY,
                base_full_day_status=item.full_day_status,
                base_marked_by=actor.id,
                base_marked_at=now,
            )
            db.add(rec)
            db.flush()
            new_status, new_session = _format_status(rec)
            db.add(
                AttendanceAuditLog(
                    attendance_id=rec.id,
                    learner_id=learner.id,
                    batch_id=batch_id,
                    attendance_date=attendance_date,
                    action_type=AttendanceAuditAction.INITIAL_MARK,
                    previous_status=None,
                    new_status=new_status,
                    previous_session=None,
                    new_session=new_session,
                    reason=None,
                    actor_id=actor.id,
                    actor_role=actor.role.value,
                )
            )
            updated_count += 1

    db.commit()
    return updated_count


def validate_override_combination(payload: AdminOverrideAttendanceRequest) -> None:
    """Defence in depth for :class:`AdminOverrideAttendanceRequest`.

    The Pydantic validator already rejects these at the API boundary; this keeps
    direct service callers (and future entry points) safe too.
    """
    if payload.day_mode == DayMode.FULL_DAY:
        if payload.full_day_status is None:
            raise HTTPException(
                status_code=400,
                detail="full_day_status is required when day_mode is FULL_DAY.",
            )
        if payload.leave_session is not None or payload.remaining_half_status is not None:
            raise HTTPException(
                status_code=400,
                detail="leave_session/remaining_half_status are not allowed for FULL_DAY attendance.",
            )
    elif payload.day_mode == DayMode.HALF_DAY_LEAVE:
        if payload.leave_session is None:
            raise HTTPException(
                status_code=400,
                detail="leave_session is required when day_mode is HALF_DAY_LEAVE.",
            )
        if payload.full_day_status is not None:
            raise HTTPException(
                status_code=400,
                detail="full_day_status is not allowed for HALF_DAY_LEAVE attendance.",
            )
    elif payload.day_mode == DayMode.PARTIAL_DAY:
        if payload.remaining_half_status is None:
            raise HTTPException(
                status_code=400,
                detail="remaining_half_status is required when day_mode is PARTIAL_DAY.",
            )
        if payload.full_day_status is not None or payload.leave_session is not None:
            raise HTTPException(
                status_code=400,
                detail="full_day_status/leave_session are not allowed for PARTIAL_DAY attendance.",
            )
    elif payload.day_mode == DayMode.UNMARKED:
        if any(
            value is not None
            for value in (payload.full_day_status, payload.leave_session, payload.remaining_half_status)
        ):
            raise HTTPException(
                status_code=400,
                detail="No status may be supplied when day_mode is UNMARKED.",
            )


def admin_override_attendance(
    db: Session,
    admin: User,
    payload: AdminOverrideAttendanceRequest,
) -> Attendance:
    validate_override_combination(payload)

    today = date.today()
    if payload.attendance_date > today:
        raise HTTPException(status_code=400, detail="Attendance cannot be modified for future dates.")

    batch = db.get(Batch, payload.batch_id)
    if not batch:
        raise HTTPException(status_code=404, detail="Batch not found.")

    working, reason = is_working_day(db, batch, payload.attendance_date)
    if not working:
        raise HTTPException(status_code=400, detail=f"Cannot create/override attendance on non-working day ({reason}).")

    learner = db.get(Learner, payload.learner_id)
    if not learner:
        raise HTTPException(status_code=404, detail="Learner not found.")
    assignment = get_learner_assignment_on_date(db, learner.id, batch.id, payload.attendance_date)
    if not assignment:
        raise HTTPException(status_code=400, detail="Date is outside the learner's effective batch assignment period.")

    existing = db.scalar(
        select(Attendance)
        .where(
            Attendance.learner_id == learner.id,
            Attendance.batch_id == batch.id,
            Attendance.attendance_date == payload.attendance_date,
        )
        .with_for_update()
    )
    prev_status, prev_session = _format_status(existing) if existing else (None, None)

    now = _utcnow()
    if not existing:
        existing = Attendance(
            learner_id=learner.id,
            batch_id=batch.id,
            attendance_date=payload.attendance_date,
            marked_by=admin.id,
            marked_at=now,
        )
        db.add(existing)
        db.flush()

    active_links = list_active_links(db, existing.id)
    if active_links:
        # The half covered by an approved leave is owned by that application. The
        # override therefore updates the underlying (non-leave) base state, and the
        # effective row is recomputed from base + active links. This keeps the
        # correction when the leave is later revoked, while approved leave coverage
        # is never silently overridden.
        base = ensure_base_state(db, existing)
        if payload.day_mode == DayMode.FULL_DAY:
            new_base = EffectiveState(
                day_mode=DayMode.FULL_DAY, full_day_status=payload.full_day_status
            )
        elif payload.day_mode == DayMode.UNMARKED:
            new_base = EffectiveState(day_mode=DayMode.UNMARKED)
        elif payload.remaining_half_status is not None:
            new_base = apply_remaining_half_to_base(base, payload.remaining_half_status)
        else:
            new_base = base
        set_base_state(existing, new_base, admin.id, now)
        recompute_attendance_day(db, existing)
    else:
        state = EffectiveState(
            day_mode=payload.day_mode,
            full_day_status=payload.full_day_status if payload.day_mode == DayMode.FULL_DAY else None,
            leave_session=payload.leave_session if payload.day_mode == DayMode.HALF_DAY_LEAVE else None,
            remaining_half_status=(
                payload.remaining_half_status
                if payload.day_mode in (DayMode.HALF_DAY_LEAVE, DayMode.PARTIAL_DAY)
                else None
            ),
        )
        write_effective_state(existing, state)
        set_base_state(existing, state, admin.id, now)

    existing.marked_by = admin.id
    existing.marked_at = now
    db.flush()

    new_status, new_session = _format_status(existing)
    db.add(
        AttendanceAuditLog(
            attendance_id=existing.id,
            learner_id=learner.id,
            batch_id=batch.id,
            attendance_date=payload.attendance_date,
            action_type=AttendanceAuditAction.ADMIN_OVERRIDE,
            previous_status=prev_status,
            new_status=new_status,
            previous_session=prev_session,
            new_session=new_session,
            reason=payload.reason.strip(),
            actor_id=admin.id,
            actor_role=admin.role.value,
        )
    )
    l_user = db.get(User, learner.user_id)
    if l_user:
        notify_attendance_corrected(db, l_user, payload.attendance_date, new_status or "")
    db.commit()
    db.refresh(existing)
    return existing
