from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.db.backfill_leave_links import (
    STATUS_MANUAL,
    STATUS_OK,
    STATUS_SAFE,
    backfill_leave_links,
)
from app.models.academy import Batch, Course, Learner, LearnerBatch
from app.models.attendance import Attendance, AttendanceAuditLog, AttendanceLeaveLink
from app.models.enums import (
    AssignmentStatus,
    AttendanceAuditAction,
    BatchStatus,
    DayMode,
    FullDayStatus,
    HalfDaySession,
    LeaveStatus,
    LeaveType,
    UserRole,
)
from app.models.leave import LeaveApplication
from app.models.user import User

WORKING_DAY = date(2026, 3, 2)  # Monday


class _Fixture:
    def __init__(self, learner, batch):
        self.learner = learner
        self.batch = batch


def _fixture(db: Session, code: str = "BF1") -> _Fixture:
    course = Course(course_code=f"{code}101", course_name=f"{code} Course", is_active=True)
    db.add(course)
    db.flush()
    batch = Batch(
        batch_code=f"B-{code}-1",
        batch_name=f"{code} Batch",
        course_id=course.id,
        start_date=WORKING_DAY - timedelta(days=30),
        end_date=WORKING_DAY + timedelta(days=30),
        status=BatchStatus.ACTIVE,
    )
    db.add(batch)
    db.flush()

    user = User(
        email=f"{code.lower()}@calibo.ai",
        username=code.lower(),
        password_hash=hash_password("Learner@123!"),
        role=UserRole.LEARNER,
        is_active=True,
        must_change_password=False,
    )
    db.add(user)
    db.flush()
    learner = Learner(
        user_id=user.id,
        learner_code=f"LRN-{code}",
        full_name=f"{code} Learner",
        mobile_number="9111200001",
        joining_date=batch.start_date,
    )
    db.add(learner)
    db.flush()
    db.add(
        LearnerBatch(
            learner_id=learner.id,
            batch_id=batch.id,
            course_id=course.id,
            effective_start_date=batch.start_date,
            status=AssignmentStatus.ACTIVE,
        )
    )
    db.commit()
    return _Fixture(learner, batch)


def _legacy_leave(
    db: Session,
    fx: _Fixture,
    *,
    leave_type: LeaveType = LeaveType.FULL_DAY,
    session: HalfDaySession | None = None,
) -> LeaveApplication:
    """A leave approved by the old code path (attendance row, no link)."""
    leave = LeaveApplication(
        learner_id=fx.learner.id,
        batch_id=fx.batch.id,
        leave_type=leave_type,
        half_day_session=session,
        from_date=WORKING_DAY,
        to_date=WORKING_DAY,
        reason="legacy",
        status=LeaveStatus.APPROVED,
    )
    db.add(leave)
    db.flush()

    rec = db.scalar(
        select(Attendance).where(
            Attendance.learner_id == fx.learner.id,
            Attendance.batch_id == fx.batch.id,
            Attendance.attendance_date == WORKING_DAY,
        )
    )
    if rec is None:
        rec = Attendance(
            learner_id=fx.learner.id,
            batch_id=fx.batch.id,
            attendance_date=WORKING_DAY,
        )
        db.add(rec)
    rec.day_mode = DayMode.FULL_DAY
    rec.full_day_status = FullDayStatus.ON_LEAVE
    rec.leave_application_id = leave.id
    db.commit()
    return leave


def _link_count(db: Session) -> int:
    return int(db.scalar(select(func.count(AttendanceLeaveLink.id))) or 0)


def test_dry_run_reports_without_writing(db_session: Session):
    fx = _fixture(db_session, "BF1")
    leave = _legacy_leave(db_session, fx)

    report = backfill_leave_links(db_session, apply=False)

    assert report.leaves_scanned == 1
    assert report.days_scanned == 1
    assert report.links_created == 0
    assert report.count(STATUS_SAFE) == 1
    assert _link_count(db_session) == 0

    # The row itself is untouched by a dry run.
    rec = db_session.scalar(
        select(Attendance).where(Attendance.attendance_date == WORKING_DAY)
    )
    assert rec.day_mode == DayMode.FULL_DAY
    assert rec.full_day_status == FullDayStatus.ON_LEAVE


def test_apply_creates_a_link_for_a_provably_unmarked_day(db_session: Session):
    fx = _fixture(db_session, "BF2")
    leave = _legacy_leave(db_session, fx)

    report = backfill_leave_links(db_session, apply=True)

    assert report.links_created == 1
    link = db_session.scalar(select(AttendanceLeaveLink))
    assert link.leave_application_id == leave.id
    assert link.is_active is True
    assert link.leave_session is None
    # The frozen snapshot records the honest "never marked" base state.
    assert link.previous_day_mode == DayMode.UNMARKED
    assert link.previous_full_day_status is None
    assert link.previous_marked_by is None


def test_backfill_is_idempotent(db_session: Session):
    fx = _fixture(db_session, "BF3")
    _legacy_leave(db_session, fx)

    first = backfill_leave_links(db_session, apply=True)
    assert first.links_created == 1

    second = backfill_leave_links(db_session, apply=True)
    assert second.links_created == 0
    assert second.count(STATUS_OK) == 1
    assert _link_count(db_session) == 1


def test_prior_marks_are_reported_for_manual_review_and_never_guessed(db_session: Session):
    fx = _fixture(db_session, "BF4")
    leave = _legacy_leave(
        db_session,
        fx,
        leave_type=LeaveType.HALF_DAY,
        session=HalfDaySession.FIRST_HALF,
    )
    rec = db_session.scalar(select(Attendance).where(Attendance.attendance_date == WORKING_DAY))
    db_session.add(
        AttendanceAuditLog(
            attendance_id=rec.id,
            learner_id=fx.learner.id,
            batch_id=fx.batch.id,
            attendance_date=WORKING_DAY,
            action_type=AttendanceAuditAction.INITIAL_MARK,
            previous_status=None,
            new_status="PRESENT",
            reason=None,
            actor_id=None,
            actor_role="ADMIN",
        )
    )
    db_session.commit()

    report = backfill_leave_links(db_session, apply=True)

    assert report.links_created == 0
    assert report.count(STATUS_MANUAL) == 1
    assert _link_count(db_session) == 0

    # The leave is still revocable-blocked rather than silently restored wrongly.
    assert leave.status == LeaveStatus.APPROVED


def test_overlapping_approved_leaves_are_not_backfilled(db_session: Session):
    fx = _fixture(db_session, "BF5")
    _legacy_leave(db_session, fx, leave_type=LeaveType.HALF_DAY, session=HalfDaySession.FIRST_HALF)
    _legacy_leave(db_session, fx, leave_type=LeaveType.HALF_DAY, session=HalfDaySession.SECOND_HALF)

    report = backfill_leave_links(db_session, apply=True)

    assert report.links_created == 0
    assert report.count(STATUS_MANUAL) == 2


def test_revocation_is_blocked_until_the_backfill_runs(db_session: Session):
    """A legacy leave without links must not be revoked from a guess."""
    from fastapi import HTTPException

    from app.models.enums import UserRole as Role
    from app.services.leave_service import revoke_approved_leave

    fx = _fixture(db_session, "BF6")
    leave = _legacy_leave(db_session, fx)

    admin = db_session.scalar(
        select(User).where(User.role == Role.ADMIN).limit(1)
    )
    if admin is None:
        admin = User(
            email="admin_bf6@calibo.ai",
            username="admin_bf6",
            password_hash=hash_password("Admin@123!"),
            role=Role.ADMIN,
            is_active=True,
            must_change_password=False,
        )
        db_session.add(admin)
        db_session.commit()

    try:
        revoke_approved_leave(db_session, admin, leave.id, "test")
    except HTTPException as exc:
        assert exc.status_code == 409
        assert "backfill" in exc.detail.lower()
    else:  # pragma: no cover - the guard must always trigger here
        raise AssertionError("revoking a legacy leave must be blocked")

    db_session.rollback()
    assert db_session.get(LeaveApplication, leave.id).status == LeaveStatus.APPROVED
