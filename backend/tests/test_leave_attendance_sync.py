from datetime import date, timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.models.academy import Batch, Course, Learner, LearnerBatch
from app.models.attendance import Attendance, AttendanceLeaveLink
from app.models.enums import (
    AssignmentStatus,
    BatchStatus,
    DayMode,
    FullDayStatus,
    HalfDayAttendanceStatus,
    HalfDaySession,
    LeaveStatus,
    LeaveType,
    UserRole,
)
from app.models.leave import LeaveApplication
from app.models.user import User
from app.services.leave_attendance_sync import (
    EffectiveState,
    LeaveEffect,
    apply_leave_to_day,
    compute_effective_state,
    recompute_attendance_day,
    withdraw_leave_from_day,
)

WORKING_DAY = date(2026, 3, 2)  # Monday


class _Fixture:
    def __init__(self, learner, batch, assignment):
        self.learner = learner
        self.batch = batch
        self.assignment = assignment


def _fixture(db: Session) -> _Fixture:
    course = Course(course_code="SYNC101", course_name="Sync", is_active=True)
    db.add(course)
    db.flush()
    batch = Batch(
        batch_code="B-SYNC-1",
        batch_name="Sync Batch",
        course_id=course.id,
        start_date=WORKING_DAY - timedelta(days=30),
        end_date=WORKING_DAY + timedelta(days=30),
        status=BatchStatus.ACTIVE,
    )
    db.add(batch)
    db.flush()

    user = User(
        email="sync@calibo.ai",
        username="sync_learner",
        password_hash=hash_password("Learner@123!"),
        role=UserRole.LEARNER,
        is_active=True,
        must_change_password=False,
    )
    db.add(user)
    db.flush()
    learner = Learner(
        user_id=user.id,
        learner_code="LRN-SYNC",
        full_name="Sync Learner",
        mobile_number="9111100001",
        joining_date=batch.start_date,
    )
    db.add(learner)
    db.flush()
    assignment = LearnerBatch(
        learner_id=learner.id,
        batch_id=batch.id,
        course_id=course.id,
        effective_start_date=batch.start_date,
        status=AssignmentStatus.ACTIVE,
    )
    db.add(assignment)
    db.commit()
    return _Fixture(learner, batch, assignment)


def _leave(db: Session, fx: _Fixture, leave_type: LeaveType, session: HalfDaySession | None = None) -> LeaveApplication:
    app_obj = LeaveApplication(
        learner_id=fx.learner.id,
        batch_id=fx.batch.id,
        leave_type=leave_type,
        half_day_session=session,
        from_date=WORKING_DAY,
        to_date=WORKING_DAY,
        reason="test",
        status=LeaveStatus.APPROVED,
    )
    db.add(app_obj)
    db.commit()
    return app_obj


def _attendance(db: Session, fx: _Fixture) -> Attendance:
    return db.scalar(
        select(Attendance).where(
            Attendance.learner_id == fx.learner.id,
            Attendance.batch_id == fx.batch.id,
            Attendance.attendance_date == WORKING_DAY,
        )
    )


# ---------------------------------------------------------------------------
# Pure state computation
# ---------------------------------------------------------------------------

FALLBACK_UNMARKED = EffectiveState(day_mode=DayMode.UNMARKED)
FALLBACK_PRESENT = EffectiveState(day_mode=DayMode.FULL_DAY, full_day_status=FullDayStatus.PRESENT)


def test_no_active_leaves_returns_fallback():
    assert compute_effective_state([], FALLBACK_PRESENT) == FALLBACK_PRESENT


def test_single_half_day_leave_keeps_the_other_half():
    state = compute_effective_state(
        [LeaveEffect(1, HalfDaySession.FIRST_HALF)], FALLBACK_PRESENT
    )
    assert state.day_mode == DayMode.HALF_DAY_LEAVE
    assert state.leave_session == HalfDaySession.FIRST_HALF
    assert state.remaining_half_status == HalfDayAttendanceStatus.PRESENT
    assert state.leave_application_id == 1


def test_two_half_day_leaves_make_a_full_day_of_leave():
    state = compute_effective_state(
        [LeaveEffect(1, HalfDaySession.FIRST_HALF), LeaveEffect(2, HalfDaySession.SECOND_HALF)],
        FALLBACK_PRESENT,
    )
    assert state.day_mode == DayMode.FULL_DAY
    assert state.full_day_status == FullDayStatus.ON_LEAVE
    assert state.leave_session is None
    # Neither application is silently promoted to "the" owner of the day.
    assert state.leave_application_id is None


def test_full_day_leave_covers_the_day():
    state = compute_effective_state([LeaveEffect(7, None)], FALLBACK_PRESENT)
    assert state.day_mode == DayMode.FULL_DAY
    assert state.full_day_status == FullDayStatus.ON_LEAVE
    assert state.leave_application_id == 7


def test_half_day_leave_on_unmarked_day_keeps_remaining_half_unmarked():
    state = compute_effective_state(
        [LeaveEffect(3, HalfDaySession.SECOND_HALF)], FALLBACK_UNMARKED
    )
    assert state.day_mode == DayMode.HALF_DAY_LEAVE
    assert state.remaining_half_status is None


# ---------------------------------------------------------------------------
# Database behaviour
# ---------------------------------------------------------------------------


def test_two_half_days_are_preserved_and_revocation_is_isolated(db_session: Session):
    fx = _fixture(db_session)

    first = _leave(db_session, fx, LeaveType.HALF_DAY, HalfDaySession.FIRST_HALF)
    second = _leave(db_session, fx, LeaveType.HALF_DAY, HalfDaySession.SECOND_HALF)

    # Baseline mark before any leave.
    rec = Attendance(
        learner_id=fx.learner.id,
        batch_id=fx.batch.id,
        attendance_date=WORKING_DAY,
        day_mode=DayMode.FULL_DAY,
        full_day_status=FullDayStatus.PRESENT,
        marked_by=None,
    )
    db_session.add(rec)
    db_session.commit()

    apply_leave_to_day(db_session, first, WORKING_DAY, actor_id=None)
    rec = _attendance(db_session, fx)
    assert rec.day_mode == DayMode.HALF_DAY_LEAVE
    assert rec.leave_session == HalfDaySession.FIRST_HALF
    assert rec.remaining_half_status == HalfDayAttendanceStatus.PRESENT
    assert rec.leave_application_id == first.id

    apply_leave_to_day(db_session, second, WORKING_DAY, actor_id=None)
    rec = _attendance(db_session, fx)
    assert rec.day_mode == DayMode.FULL_DAY
    assert rec.full_day_status == FullDayStatus.ON_LEAVE
    assert rec.leave_application_id is None
    assert len(
        db_session.scalars(
            select(AttendanceLeaveLink).where(AttendanceLeaveLink.attendance_id == rec.id)
        ).all()
    ) == 2

    links = db_session.scalars(
        select(AttendanceLeaveLink)
        .where(AttendanceLeaveLink.attendance_id == rec.id)
        .order_by(AttendanceLeaveLink.id.asc())
    ).all()
    change = withdraw_leave_from_day(db_session, links[0], actor_id=None)
    assert change is not None
    rec = _attendance(db_session, fx)
    assert rec.day_mode == DayMode.HALF_DAY_LEAVE
    assert rec.leave_session == HalfDaySession.SECOND_HALF
    assert rec.remaining_half_status == HalfDayAttendanceStatus.PRESENT
    assert rec.leave_application_id == second.id

    links = db_session.scalars(
        select(AttendanceLeaveLink)
        .where(AttendanceLeaveLink.attendance_id == rec.id)
        .order_by(AttendanceLeaveLink.id.asc())
    ).all()
    withdraw_leave_from_day(db_session, links[1], actor_id=None)
    rec = _attendance(db_session, fx)
    assert rec.day_mode == DayMode.FULL_DAY
    assert rec.full_day_status == FullDayStatus.PRESENT
    assert rec.leave_application_id is None


def test_revoking_leave_never_deletes_the_attendance_row(db_session: Session):
    fx = _fixture(db_session)
    leave = _leave(db_session, fx, LeaveType.HALF_DAY, HalfDaySession.FIRST_HALF)

    apply_leave_to_day(db_session, leave, WORKING_DAY, actor_id=None)
    rec = _attendance(db_session, fx)
    assert rec is not None
    assert rec.day_mode == DayMode.HALF_DAY_LEAVE

    link = db_session.scalar(
        select(AttendanceLeaveLink).where(AttendanceLeaveLink.attendance_id == rec.id)
    )
    withdraw_leave_from_day(db_session, link, actor_id=None)

    # The row survives, explicitly unmarked.
    assert _attendance(db_session, fx) is not None
    assert db_session.scalar(
        select(func.count(Attendance.id)).where(
            Attendance.learner_id == fx.learner.id,
            Attendance.batch_id == fx.batch.id,
            Attendance.attendance_date == WORKING_DAY,
        )
    ) == 1
    rec = _attendance(db_session, fx)
    assert rec.day_mode == DayMode.UNMARKED
    assert rec.full_day_status is None
    assert rec.leave_session is None
    assert rec.remaining_half_status is None
    assert rec.leave_application_id is None


def test_snapshot_restores_partial_day_base_state(db_session: Session):
    fx = _fixture(db_session)
    rec = Attendance(
        learner_id=fx.learner.id,
        batch_id=fx.batch.id,
        attendance_date=WORKING_DAY,
        day_mode=DayMode.PARTIAL_DAY,
        remaining_half_status=HalfDayAttendanceStatus.LATE,
    )
    db_session.add(rec)
    db_session.commit()

    leave = _leave(db_session, fx, LeaveType.HALF_DAY, HalfDaySession.SECOND_HALF)
    apply_leave_to_day(db_session, leave, WORKING_DAY, actor_id=None)
    rec = _attendance(db_session, fx)
    assert rec.day_mode == DayMode.HALF_DAY_LEAVE
    assert rec.remaining_half_status == HalfDayAttendanceStatus.LATE

    link = db_session.scalar(
        select(AttendanceLeaveLink).where(AttendanceLeaveLink.attendance_id == rec.id)
    )
    withdraw_leave_from_day(db_session, link, actor_id=None)
    rec = _attendance(db_session, fx)
    assert rec.day_mode == DayMode.PARTIAL_DAY
    assert rec.remaining_half_status == HalfDayAttendanceStatus.LATE


def test_apply_is_idempotent_for_the_same_application(db_session: Session):
    fx = _fixture(db_session)
    leave = _leave(db_session, fx, LeaveType.HALF_DAY, HalfDaySession.FIRST_HALF)

    apply_leave_to_day(db_session, leave, WORKING_DAY, actor_id=None)
    apply_leave_to_day(db_session, leave, WORKING_DAY, actor_id=None)

    rec = _attendance(db_session, fx)
    assert rec.day_mode == DayMode.HALF_DAY_LEAVE
    assert db_session.scalar(
        select(func.count(AttendanceLeaveLink.id)).where(
            AttendanceLeaveLink.leave_application_id == leave.id
        )
    ) == 1


def test_recompute_is_stable_when_called_repeatedly(db_session: Session):
    fx = _fixture(db_session)
    leave = _leave(db_session, fx, LeaveType.FULL_DAY)
    apply_leave_to_day(db_session, leave, WORKING_DAY, actor_id=None)

    rec = _attendance(db_session, fx)
    for _ in range(3):
        recompute_attendance_day(db_session, rec)
    assert rec.day_mode == DayMode.FULL_DAY
    assert rec.full_day_status == FullDayStatus.ON_LEAVE
    assert rec.leave_application_id == leave.id
