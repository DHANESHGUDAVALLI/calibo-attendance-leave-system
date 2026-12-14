from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.models.academy import Batch, Course, Learner, LearnerBatch
from app.models.attendance import Attendance
from app.models.enums import (
    AssignmentStatus,
    BatchStatus,
    DayMode,
    FullDayStatus,
    HalfDayAttendanceStatus,
    HalfDaySession,
    UserRole,
)
from app.models.user import User
from app.services.attendance_calc_service import (
    calculate_learner_assignment_metrics,
    daily_split,
    describe_attendance_status,
    summarize_day,
)


def _row(day_mode, full_day_status=None, remaining=None, session=None):
    return SimpleNamespace(
        day_mode=day_mode,
        full_day_status=full_day_status,
        remaining_half_status=remaining,
        leave_session=session,
    )


ALL_ROW_SHAPES = [
    None,
    _row(DayMode.UNMARKED),
    _row(DayMode.FULL_DAY, FullDayStatus.PRESENT),
    _row(DayMode.FULL_DAY, FullDayStatus.LATE),
    _row(DayMode.FULL_DAY, FullDayStatus.ABSENT),
    _row(DayMode.FULL_DAY, FullDayStatus.ON_LEAVE),
    _row(DayMode.FULL_DAY, None),
    _row(DayMode.HALF_DAY_LEAVE, remaining=HalfDayAttendanceStatus.PRESENT, session=HalfDaySession.FIRST_HALF),
    _row(DayMode.HALF_DAY_LEAVE, remaining=HalfDayAttendanceStatus.LATE, session=HalfDaySession.FIRST_HALF),
    _row(DayMode.HALF_DAY_LEAVE, remaining=HalfDayAttendanceStatus.ABSENT, session=HalfDaySession.SECOND_HALF),
    _row(DayMode.HALF_DAY_LEAVE, remaining=None, session=HalfDaySession.SECOND_HALF),
    _row(DayMode.PARTIAL_DAY, remaining=HalfDayAttendanceStatus.PRESENT),
    _row(DayMode.PARTIAL_DAY, remaining=HalfDayAttendanceStatus.LATE),
    _row(DayMode.PARTIAL_DAY, remaining=HalfDayAttendanceStatus.ABSENT),
    _row(DayMode.PARTIAL_DAY, remaining=None),
]


@pytest.mark.parametrize("row", ALL_ROW_SHAPES, ids=lambda r: describe_attendance_status(r))
def test_daily_split_always_accounts_for_exactly_one_learner_day(row):
    split = daily_split(row)
    assert split.total == pytest.approx(1.0)


def test_daily_split_bucket_assignments():
    assert daily_split(None).unmarked == 1.0
    assert daily_split(_row(DayMode.UNMARKED)).unmarked == 1.0
    assert daily_split(_row(DayMode.FULL_DAY, None)).unmarked == 1.0

    assert daily_split(_row(DayMode.FULL_DAY, FullDayStatus.PRESENT)).present == 1.0
    assert daily_split(_row(DayMode.FULL_DAY, FullDayStatus.LATE)).late == 1.0
    assert daily_split(_row(DayMode.FULL_DAY, FullDayStatus.ABSENT)).absent == 1.0
    assert daily_split(_row(DayMode.FULL_DAY, FullDayStatus.ON_LEAVE)).on_leave == 1.0

    half = daily_split(
        _row(DayMode.HALF_DAY_LEAVE, remaining=HalfDayAttendanceStatus.LATE, session=HalfDaySession.SECOND_HALF)
    )
    assert (half.late, half.on_leave, half.absent, half.unmarked) == (0.5, 0.5, 0.0, 0.0)

    half_unmarked = daily_split(_row(DayMode.HALF_DAY_LEAVE, remaining=None, session=HalfDaySession.FIRST_HALF))
    assert (half_unmarked.on_leave, half_unmarked.unmarked) == (0.5, 0.5)

    partial = daily_split(_row(DayMode.PARTIAL_DAY, remaining=HalfDayAttendanceStatus.PRESENT))
    assert (partial.present, partial.absent, partial.on_leave) == (0.5, 0.5, 0.0)


def test_describe_attendance_status_is_null_safe():
    assert describe_attendance_status(None) == "UNMARKED"
    assert describe_attendance_status(_row(DayMode.UNMARKED)) == "UNMARKED"
    assert describe_attendance_status(_row(DayMode.FULL_DAY, None)) == "UNMARKED"
    assert describe_attendance_status(_row(DayMode.FULL_DAY, FullDayStatus.PRESENT)) == "PRESENT"
    assert (
        describe_attendance_status(
            _row(DayMode.HALF_DAY_LEAVE, remaining=None, session=HalfDaySession.FIRST_HALF)
        )
        == "HALF_DAY_LEAVE (FIRST_HALF) + UNMARKED"
    )
    assert describe_attendance_status(_row(DayMode.PARTIAL_DAY, remaining=None)) == "PARTIAL_DAY (UNMARKED)"


def test_summarize_day_reconciles_to_roster_size():
    records = [
        _row(DayMode.FULL_DAY, FullDayStatus.PRESENT),
        _row(DayMode.FULL_DAY, FullDayStatus.LATE),
        _row(DayMode.HALF_DAY_LEAVE, remaining=HalfDayAttendanceStatus.ABSENT, session=HalfDaySession.FIRST_HALF),
    ]
    totals = summarize_day(records, learner_count=5)
    assert totals.present == 1.0
    assert totals.late == 1.0
    assert totals.absent == 0.5
    assert totals.on_leave == 0.5
    # 2 learners with no row at all
    assert totals.unmarked == 2.0
    assert totals.total == pytest.approx(5.0)
    assert totals.absent_inclusive == pytest.approx(2.5)


def _recent_working_days(count: int) -> list[date]:
    days: list[date] = []
    cur = date.today()
    while len(days) < count:
        if cur.weekday() not in {5, 6}:
            days.append(cur)
        cur -= timedelta(days=1)
    return list(reversed(days))


def test_metrics_match_sum_of_daily_splits(db_session: Session):
    """The cumulative metrics and the per-day report buckets must never disagree."""
    days = _recent_working_days(4)
    course = Course(course_code="CONS101", course_name="Consistency", is_active=True)
    db_session.add(course)
    db_session.flush()
    batch = Batch(
        batch_code="B-CONS-1",
        batch_name="Consistency Batch",
        course_id=course.id,
        start_date=days[0],
        end_date=days[0] + timedelta(days=60),
        status=BatchStatus.ACTIVE,
    )
    db_session.add(batch)
    db_session.flush()

    user = User(
        email="cons@calibo.ai",
        username="cons_learner",
        password_hash=hash_password("Learner@123!"),
        role=UserRole.LEARNER,
        is_active=True,
        must_change_password=False,
    )
    db_session.add(user)
    db_session.flush()
    learner = Learner(
        user_id=user.id,
        learner_code="LRN-C1",
        full_name="Consistency Learner",
        mobile_number="9000000002",
        joining_date=days[0],
    )
    db_session.add(learner)
    db_session.flush()
    assignment = LearnerBatch(
        learner_id=learner.id,
        batch_id=batch.id,
        course_id=course.id,
        effective_start_date=days[0],
        status=AssignmentStatus.ACTIVE,
    )
    db_session.add(assignment)

    rows = [
        Attendance(
            learner_id=learner.id,
            batch_id=batch.id,
            attendance_date=days[0],
            day_mode=DayMode.FULL_DAY,
            full_day_status=FullDayStatus.PRESENT,
        ),
        Attendance(
            learner_id=learner.id,
            batch_id=batch.id,
            attendance_date=days[1],
            day_mode=DayMode.HALF_DAY_LEAVE,
            leave_session=HalfDaySession.FIRST_HALF,
            remaining_half_status=HalfDayAttendanceStatus.PRESENT,
        ),
        Attendance(
            learner_id=learner.id,
            batch_id=batch.id,
            attendance_date=days[2],
            day_mode=DayMode.PARTIAL_DAY,
            remaining_half_status=HalfDayAttendanceStatus.LATE,
        ),
        # days[3] intentionally unmarked
    ]
    db_session.add_all(rows)
    db_session.commit()

    metrics = calculate_learner_assignment_metrics(
        db_session, assignment, batch, period_end=days[3], as_of_date=days[3]
    )
    daily = [daily_split(r) for r in rows] + [daily_split(None)]
    assert metrics.present_days == pytest.approx(sum(s.present for s in daily))
    assert metrics.late_days == pytest.approx(sum(s.late for s in daily))
    assert metrics.absent_days == pytest.approx(sum(s.absent + s.unmarked for s in daily))
    assert metrics.approved_leave_days == pytest.approx(sum(s.on_leave for s in daily))
    assert metrics.countable_working_days == pytest.approx(sum(s.countable for s in daily))
    assert metrics.total_working_days == pytest.approx(sum(s.total for s in daily))
