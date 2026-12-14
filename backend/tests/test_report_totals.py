from datetime import date, timedelta

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.models.academy import Batch, Course, Learner, LearnerBatch
from app.models.attendance import Attendance
from app.models.calendar import Holiday
from app.models.enums import AssignmentStatus, BatchStatus, DayMode, FullDayStatus, HolidayScope, UserRole
from app.models.leave import LeaveApplication
from app.models.user import User
from app.models.enums import LeaveStatus, LeaveType, HalfDaySession, HalfDayAttendanceStatus
from tests.conftest import auth_header, login_as
from tests.test_leave_half_day_multi import last_weekday


class ReportFixture:
    def __init__(self, batch, course, learners, admin_token, learner_tokens):
        self.batch = batch
        self.course = course
        self.learners = learners
        self.admin_token = admin_token
        self.learner_tokens = learner_tokens


def build_batch(
    db_session: Session,
    client: TestClient,
    code: str,
    learner_count: int,
    *,
    weekly_off_override=None,
    start: date | None = None,
    end: date | None = None,
):
    today = date.today()
    start = start or (today - timedelta(days=60))
    end = end or (today + timedelta(days=60))

    course = Course(course_code=f"{code}101", course_name=f"{code} Course", is_active=True)
    db_session.add(course)
    db_session.flush()
    batch = Batch(
        batch_code=f"B-{code}-1",
        batch_name=f"{code} Batch",
        course_id=course.id,
        start_date=start,
        end_date=end,
        status=BatchStatus.ACTIVE,
        weekly_off_override=weekly_off_override,
    )
    db_session.add(batch)
    db_session.flush()

    learners = []
    tokens = {}
    for index in range(learner_count):
        username = f"{code.lower()}_l{index}"
        user = User(
            email=f"{username}@calibo.ai",
            username=username,
            password_hash=hash_password("Learner@123!"),
            role=UserRole.LEARNER,
            is_active=True,
            must_change_password=False,
        )
        db_session.add(user)
        db_session.flush()
        learner = Learner(
            user_id=user.id,
            learner_code=f"LRN-{code}-{index}",
            full_name=f"{code} Learner {index}",
            mobile_number=f"95555000{index:02d}",
            joining_date=start,
        )
        db_session.add(learner)
        db_session.flush()
        db_session.add(
            LearnerBatch(
                learner_id=learner.id,
                batch_id=batch.id,
                course_id=course.id,
                effective_start_date=start,
                status=AssignmentStatus.ACTIVE,
            )
        )
        learners.append(learner)
        tokens[learner.id] = login_as(client, username, "Learner@123!")["access_token"]

    db_session.commit()
    return ReportFixture(
        batch=batch,
        course=course,
        learners=learners,
        admin_token=login_as(client, "admin@calibo.ai", "ChangeMe@123!")["access_token"],
        learner_tokens=tokens,
    )


def _mark(client: TestClient, fx: ReportFixture, day: date, items: list[dict]):
    return client.post(
        "/api/v1/attendance/mark",
        headers=auth_header(fx.admin_token),
        json={
            "batch_id": fx.batch.id,
            "attendance_date": day.isoformat(),
            "items": items,
        },
    )


def _override(client: TestClient, fx: ReportFixture, learner_id: int, day: date, **payload):
    body = {
        "learner_id": learner_id,
        "batch_id": fx.batch.id,
        "attendance_date": day.isoformat(),
        "reason": "report test",
    }
    body.update(payload)
    return client.post(
        "/api/v1/attendance/admin-override",
        headers=auth_header(fx.admin_token),
        json=body,
    )


def _daily(client: TestClient, fx: ReportFixture, day: date) -> dict:
    res = client.get(
        f"/api/v1/reports/daily?batch_id={fx.batch.id}&report_date={day.isoformat()}",
        headers=auth_header(fx.admin_token),
    )
    assert res.status_code == 200, res.text
    return res.json()


def _batch_wise(client: TestClient, fx: ReportFixture) -> dict:
    res = client.get("/api/v1/reports/batch-wise", headers=auth_header(fx.admin_token))
    assert res.status_code == 200, res.text
    return next(row for row in res.json() if row["batch_id"] == fx.batch.id)


def test_daily_report_totals_reconcile_to_the_roster(db_session: Session, client: TestClient):
    day = last_weekday(date.today(), 0)
    fx = build_batch(db_session, client, "RPT1", 4, weekly_off_override=[])

    first, second, third, fourth = fx.learners
    res = _mark(
        client,
        fx,
        day,
        [
            {"learner_id": first.id, "full_day_status": "PRESENT"},
            {"learner_id": second.id, "full_day_status": "LATE"},
            {"learner_id": third.id, "full_day_status": "ABSENT"},
        ],
    )
    assert res.status_code == 200, res.text
    assert _override(client, fx, fourth.id, day, day_mode="FULL_DAY", full_day_status="ON_LEAVE").status_code == 200

    summary = _daily(client, fx, day)["summary"]
    assert summary["present"] == 1.0
    assert summary["late"] == 1.0
    assert summary["absent"] == 1.0
    assert summary["on_leave"] == 1.0
    assert summary["unmarked"] == 0.0
    assert summary["absent_inclusive"] == 1.0
    assert summary["total"] == 4.0


def test_daily_report_counts_unmarked_learners(db_session: Session, client: TestClient):
    day = last_weekday(date.today(), 0)
    fx = build_batch(db_session, client, "RPT2", 3, weekly_off_override=[])
    _mark(client, fx, day, [{"learner_id": fx.learners[0].id, "full_day_status": "PRESENT"}])

    payload = _daily(client, fx, day)
    summary = payload["summary"]
    assert summary["present"] == 1.0
    assert summary["unmarked"] == 2.0
    assert summary["absent_inclusive"] == 2.0
    assert summary["total"] == 3.0
    statuses = {row["learner_name"]: row["status"] for row in payload["learners"]}
    assert statuses["RPT2 Learner 1"] == "UNMARKED"


def test_daily_report_counts_half_day_leave_as_half(db_session: Session, client: TestClient):
    day = last_weekday(date.today(), 0)
    fx = build_batch(db_session, client, "RPT3", 2, weekly_off_override=[])
    learner = fx.learners[0]

    _mark(client, fx, day, [{"learner_id": learner.id, "full_day_status": "PRESENT"}])

    leave = LeaveApplication(
        learner_id=learner.id,
        batch_id=fx.batch.id,
        leave_type=LeaveType.HALF_DAY,
        half_day_session=HalfDaySession.FIRST_HALF,
        from_date=day,
        to_date=day,
        reason="half day",
        status=LeaveStatus.PENDING,
    )
    db_session.add(leave)
    db_session.commit()
    approved = client.post(
        f"/api/v1/leaves/{leave.id}/approve",
        headers=auth_header(fx.admin_token),
        json={"remarks": "ok"},
    )
    assert approved.status_code == 200, approved.text

    # The remaining half is explicitly absent.
    corrected = _mark(
        client,
        fx,
        day,
        [{"learner_id": learner.id, "remaining_half_status": "ABSENT", "reason": "did not attend"}],
    )
    assert corrected.status_code == 200, corrected.text

    summary = _daily(client, fx, day)["summary"]
    assert summary["on_leave"] == 0.5
    assert summary["absent"] == 0.5
    assert summary["present"] == 0.0
    # Second learner is entirely unmarked.
    assert summary["unmarked"] == 1.0
    assert summary["total"] == 2.0


def test_daily_report_with_two_half_days_is_a_full_leave_day(db_session: Session, client: TestClient):
    day = last_weekday(date.today(), 0)
    fx = build_batch(db_session, client, "RPT4", 1, weekly_off_override=[])
    learner = fx.learners[0]

    for session in (HalfDaySession.FIRST_HALF, HalfDaySession.SECOND_HALF):
        leave = LeaveApplication(
            learner_id=learner.id,
            batch_id=fx.batch.id,
            leave_type=LeaveType.HALF_DAY,
            half_day_session=session,
            from_date=day,
            to_date=day,
            reason="half day",
            status=LeaveStatus.PENDING,
        )
        db_session.add(leave)
        db_session.commit()
        res = client.post(
            f"/api/v1/leaves/{leave.id}/approve",
            headers=auth_header(fx.admin_token),
            json={"remarks": "ok"},
        )
        assert res.status_code == 200, res.text

    summary = _daily(client, fx, day)["summary"]
    assert summary["on_leave"] == 1.0
    assert summary["absent"] == 0.0
    assert summary["unmarked"] == 0.0
    assert summary["total"] == 1.0


def test_daily_report_partial_day_counts_exactly_one(db_session: Session, client: TestClient):
    day = last_weekday(date.today(), 0)
    fx = build_batch(db_session, client, "RPT5", 1, weekly_off_override=[])

    res = _override(
        client, fx, fx.learners[0].id, day, day_mode="PARTIAL_DAY", remaining_half_status="PRESENT"
    )
    assert res.status_code == 200, res.text

    summary = _daily(client, fx, day)["summary"]
    assert summary["present"] == 0.5
    assert summary["absent"] == 0.5
    assert summary["unmarked"] == 0.0
    assert summary["total"] == 1.0


def test_daily_report_on_weekly_off_expects_nothing(db_session: Session, client: TestClient):
    saturday = last_weekday(date.today(), 5)
    fx = build_batch(db_session, client, "RPT6", 3)  # default weekly offs: Sat/Sun

    payload = _daily(client, fx, saturday)
    assert payload["is_working_day"] is False
    assert payload["day_status"] == "WEEKLY_OFF"
    summary = payload["summary"]
    assert summary["unmarked"] == 0.0
    assert summary["absent"] == 0.0
    assert summary["total"] == 0.0
    assert {row["status"] for row in payload["learners"]} == {"WEEKLY_OFF"}


def test_daily_report_on_holiday_expects_nothing(db_session: Session, client: TestClient):
    day = last_weekday(date.today(), 0)
    fx = build_batch(db_session, client, "RPT7", 2, weekly_off_override=[])
    db_session.add(
        Holiday(
            holiday_date=day,
            name="Academy Day",
            scope=HolidayScope.ACADEMY,
            is_active=True,
        )
    )
    db_session.commit()

    payload = _daily(client, fx, day)
    assert payload["is_working_day"] is False
    assert payload["day_status"] == "HOLIDAY"
    assert payload["summary"]["total"] == 0.0
    assert {row["status"] for row in payload["learners"]} == {"HOLIDAY"}


def test_batch_wise_totals_match_the_daily_report(db_session: Session, client: TestClient):
    today = date.today()
    fx = build_batch(db_session, client, "RPT8", 4, weekly_off_override=[])
    first, second, third, fourth = fx.learners

    res = _mark(
        client,
        fx,
        today,
        [
            {"learner_id": first.id, "full_day_status": "PRESENT"},
            {"learner_id": second.id, "full_day_status": "LATE"},
            {"learner_id": third.id, "full_day_status": "ABSENT"},
        ],
    )
    assert res.status_code == 200, res.text

    daily = _daily(client, fx, today)
    batch_wise = _batch_wise(client, fx)

    assert batch_wise["day_status"] == "WORKING_DAY"
    assert batch_wise["present_today"] == daily["summary"]["present"]
    assert batch_wise["late_today"] == daily["summary"]["late"]
    assert batch_wise["absent_today"] == daily["summary"]["absent"]
    assert batch_wise["on_leave_today"] == daily["summary"]["on_leave"]
    assert batch_wise["not_marked_today"] == daily["summary"]["unmarked"]
    assert batch_wise["not_marked_today"] == 1.0
    assert batch_wise["total_learners"] == 4

    dashboard = client.get("/api/v1/admin/dashboard", headers=auth_header(fx.admin_token))
    assert dashboard.status_code == 200, dashboard.text
    body = dashboard.json()
    assert body["present_today"] == 1.0
    assert body["late_today"] == 1.0
    assert body["absent_today"] == 1.0
    assert body["not_marked_today"] == 1.0


def test_batch_wise_excludes_learners_who_are_no_longer_assignments(
    db_session: Session, client: TestClient
):
    today = date.today()
    fx = build_batch(db_session, client, "RPT9", 2, weekly_off_override=[])

    # A learner whose assignment ended: still has a learner profile, must not be counted.
    user = User(
        email="rpt9_ended@calibo.ai",
        username="rpt9_ended",
        password_hash=hash_password("Learner@123!"),
        role=UserRole.LEARNER,
        is_active=True,
        must_change_password=False,
    )
    db_session.add(user)
    db_session.flush()
    ended = Learner(
        user_id=user.id,
        learner_code="LRN-RPT9-ENDED",
        full_name="RPT9 Ended",
        mobile_number="9555599999",
        joining_date=today - timedelta(days=60),
    )
    db_session.add(ended)
    db_session.flush()
    db_session.add(
        LearnerBatch(
            learner_id=ended.id,
            batch_id=fx.batch.id,
            course_id=fx.course.id,
            effective_start_date=today - timedelta(days=60),
            effective_end_date=today - timedelta(days=5),
            status=AssignmentStatus.ENDED,
        )
    )
    db_session.add(
        Attendance(
            learner_id=ended.id,
            batch_id=fx.batch.id,
            attendance_date=today,
            day_mode=DayMode.FULL_DAY,
            full_day_status=FullDayStatus.PRESENT,
        )
    )
    db_session.commit()

    batch_wise = _batch_wise(client, fx)
    assert batch_wise["total_learners"] == 2
    assert batch_wise["present_today"] == 0.0
    assert batch_wise["not_marked_today"] == 2.0


def test_batch_wise_on_weekly_off_counts_nothing(db_session: Session, client: TestClient):
    today = date.today()
    fx = build_batch(
        db_session, client, "RPT10", 3, weekly_off_override=[today.weekday()]
    )

    batch_wise = _batch_wise(client, fx)
    assert batch_wise["day_status"] == "WEEKLY_OFF"
    assert batch_wise["not_marked_today"] == 0.0
    assert batch_wise["absent_today"] == 0.0
