from datetime import date, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.attendance import Attendance, AttendanceAuditLog, AttendanceLeaveLink
from app.models.enums import DayMode, FullDayStatus, HalfDaySession, LeaveStatus, LeaveType
from app.models.leave import LeaveApplication
from app.services.attendance_calc_service import calculate_learner_assignment_metrics
from tests.conftest import auth_header
from tests.test_leave_date_bounds import apply_leave, build_fixture, next_weekday


def last_weekday(reference: date, weekday: int) -> date:
    delta = (reference.weekday() - weekday) % 7
    return reference - timedelta(days=delta or 7)


def _mark_present(client: TestClient, fx, day: date) -> None:
    res = client.post(
        "/api/v1/attendance/mark",
        headers=auth_header(fx.admin_token),
        json={
            "batch_id": fx.batch.id,
            "attendance_date": day.isoformat(),
            "items": [{"learner_id": fx.learner.id, "full_day_status": "PRESENT"}],
        },
    )
    assert res.status_code == 200, res.text


def _sheet_row(client: TestClient, fx, day: date) -> dict:
    res = client.get(
        f"/api/v1/attendance/sheet?batch_id={fx.batch.id}&attendance_date={day.isoformat()}",
        headers=auth_header(fx.admin_token),
    )
    assert res.status_code == 200, res.text
    rows = [r for r in res.json() if r["learner_id"] == fx.learner.id]
    assert len(rows) == 1, res.text
    return rows[0]


def _approve(client: TestClient, fx, leave_id: int) -> None:
    res = client.post(
        f"/api/v1/leaves/{leave_id}/approve",
        headers=auth_header(fx.admin_token),
        json={"remarks": "approved"},
    )
    assert res.status_code == 200, res.text


def _revoke(client: TestClient, fx, leave_id: int, reason: str = "Correction") -> None:
    res = client.post(
        f"/api/v1/leaves/{leave_id}/revoke",
        headers=auth_header(fx.admin_token),
        json={"reason": reason},
    )
    assert res.status_code == 200, res.text


def _attendance_row(db_session: Session, fx, day: date) -> Attendance | None:
    return db_session.scalar(
        select(Attendance).where(
            Attendance.learner_id == fx.learner.id,
            Attendance.batch_id == fx.batch.id,
            Attendance.attendance_date == day,
        )
    )


def _past_monday() -> date:
    return last_weekday(date.today(), 0)


def _setup(db_session: Session, client: TestClient, code: str, *, mark_present: bool = True):
    monday = _past_monday()
    fx = build_fixture(
        db_session,
        client,
        code=code,
        learner_start=monday - timedelta(days=30),
        batch_start=monday - timedelta(days=45),
        batch_end=monday + timedelta(days=30),
    )
    if mark_present:
        _mark_present(client, fx, monday)
    return fx, monday


def test_two_half_day_leaves_on_same_date_are_both_preserved(db_session: Session, client: TestClient):
    fx, day = _setup(db_session, client, "HD1")

    first = apply_leave(client, fx, day, leave_type="HALF_DAY", half_day_session="FIRST_HALF")
    assert first.status_code == 201, first.text
    second = apply_leave(client, fx, day, leave_type="HALF_DAY", half_day_session="SECOND_HALF")
    assert second.status_code == 201, second.text

    _approve(client, fx, first.json()["id"])
    _approve(client, fx, second.json()["id"])

    row = _sheet_row(client, fx, day)
    assert row["day_mode"] == "FULL_DAY"
    assert row["full_day_status"] == "ON_LEAVE"

    db_row = _attendance_row(db_session, fx, day)
    assert db_row.leave_application_id is None  # neither application owns the pointer

    links = db_session.scalars(
        select(AttendanceLeaveLink).where(AttendanceLeaveLink.attendance_id == db_row.id)
    ).all()
    assert len(links) == 2
    assert all(link.is_active for link in links)
    assert {link.leave_session for link in links} == {HalfDaySession.FIRST_HALF, HalfDaySession.SECOND_HALF}

    for leave_id in (first.json()["id"], second.json()["id"]):
        detail = client.get(f"/api/v1/leaves/{leave_id}", headers=auth_header(fx.learner_token))
        assert detail.status_code == 200
        assert detail.json()["status"] == "APPROVED"

    metrics = calculate_learner_assignment_metrics(
        db_session, fx.assignment, fx.batch, period_start=day, period_end=day, as_of_date=day
    )
    assert metrics.total_working_days == 1.0
    assert metrics.approved_full_leave_days == 1.0
    assert metrics.countable_working_days == 0.0
    assert metrics.percentage is None


def test_revoking_one_half_preserves_the_other_half(db_session: Session, client: TestClient):
    fx, day = _setup(db_session, client, "HD2")

    first = apply_leave(client, fx, day, leave_type="HALF_DAY", half_day_session="FIRST_HALF")
    second = apply_leave(client, fx, day, leave_type="HALF_DAY", half_day_session="SECOND_HALF")
    _approve(client, fx, first.json()["id"])
    _approve(client, fx, second.json()["id"])

    _revoke(client, fx, first.json()["id"])

    row = _sheet_row(client, fx, day)
    assert row["day_mode"] == "HALF_DAY_LEAVE"
    assert row["leave_session"] == "SECOND_HALF"
    assert row["remaining_half_status"] == "PRESENT"

    still_approved = client.get(
        f"/api/v1/leaves/{second.json()['id']}", headers=auth_header(fx.learner_token)
    )
    assert still_approved.json()["status"] == "APPROVED"

    db_row = _attendance_row(db_session, fx, day)
    assert db_row.leave_application_id == second.json()["id"]

    metrics = calculate_learner_assignment_metrics(
        db_session, fx.assignment, fx.batch, period_start=day, period_end=day, as_of_date=day
    )
    assert metrics.approved_half_leave_days == 0.5
    assert metrics.present_days == 0.5
    assert metrics.percentage_display == "100.00%"


def test_revoking_both_halves_restores_the_base_state(db_session: Session, client: TestClient):
    fx, day = _setup(db_session, client, "HD3")

    first = apply_leave(client, fx, day, leave_type="HALF_DAY", half_day_session="FIRST_HALF")
    second = apply_leave(client, fx, day, leave_type="HALF_DAY", half_day_session="SECOND_HALF")
    _approve(client, fx, first.json()["id"])
    _approve(client, fx, second.json()["id"])

    _revoke(client, fx, first.json()["id"])
    _revoke(client, fx, second.json()["id"])

    row = _sheet_row(client, fx, day)
    assert row["day_mode"] == "FULL_DAY"
    assert row["full_day_status"] == "PRESENT"
    assert row["leave_session"] is None

    metrics = calculate_learner_assignment_metrics(
        db_session, fx.assignment, fx.batch, period_start=day, period_end=day, as_of_date=day
    )
    assert metrics.approved_leave_days == 0.0
    assert metrics.present_days == 1.0
    assert metrics.percentage_display == "100.00%"


def test_revoking_leave_without_prior_mark_keeps_an_unmarked_row(
    db_session: Session, client: TestClient
):
    fx, day = _setup(db_session, client, "HD4", mark_present=False)

    leave = apply_leave(client, fx, day, leave_type="HALF_DAY", half_day_session="FIRST_HALF")
    assert leave.status_code == 201, leave.text
    _approve(client, fx, leave.json()["id"])

    _revoke(client, fx, leave.json()["id"])

    row = _sheet_row(client, fx, day)
    assert row["day_mode"] == "UNMARKED"
    assert row["full_day_status"] is None

    # No hard delete: exactly one attendance row remains for the day.
    assert db_session.scalar(
        select(func.count(Attendance.id)).where(
            Attendance.learner_id == fx.learner.id,
            Attendance.batch_id == fx.batch.id,
            Attendance.attendance_date == day,
        )
    ) == 1

    revoke_logs = db_session.scalars(
        select(AttendanceAuditLog).where(
            AttendanceAuditLog.action_type == "LEAVE_REVOKE",
            AttendanceAuditLog.attendance_date == day,
        )
    ).all()
    assert revoke_logs
    assert all(log.attendance_id is not None for log in revoke_logs)


def test_approving_a_duplicate_session_is_rejected(db_session: Session, client: TestClient):
    fx, day = _setup(db_session, client, "HD5")

    first = apply_leave(client, fx, day, leave_type="HALF_DAY", half_day_session="FIRST_HALF")
    _approve(client, fx, first.json()["id"])

    # Submitted out of band (as if it had been created before the first approval).
    pending = LeaveApplication(
        learner_id=fx.learner.id,
        batch_id=fx.batch.id,
        leave_type=LeaveType.HALF_DAY,
        half_day_session=HalfDaySession.FIRST_HALF,
        from_date=day,
        to_date=day,
        reason="duplicate",
        status=LeaveStatus.PENDING,
    )
    db_session.add(pending)
    db_session.commit()

    res = client.post(
        f"/api/v1/leaves/{pending.id}/approve",
        headers=auth_header(fx.admin_token),
        json={"remarks": "nope"},
    )
    assert res.status_code == 409, res.text
    assert "already exists" in res.json()["detail"].lower()


def test_approving_full_day_over_approved_half_day_is_rejected(
    db_session: Session, client: TestClient
):
    fx, day = _setup(db_session, client, "HD6")

    half = apply_leave(client, fx, day, leave_type="HALF_DAY", half_day_session="FIRST_HALF")
    _approve(client, fx, half.json()["id"])

    pending = LeaveApplication(
        learner_id=fx.learner.id,
        batch_id=fx.batch.id,
        leave_type=LeaveType.FULL_DAY,
        half_day_session=None,
        from_date=day,
        to_date=day,
        reason="overlap",
        status=LeaveStatus.PENDING,
    )
    db_session.add(pending)
    db_session.commit()

    res = client.post(
        f"/api/v1/leaves/{pending.id}/approve",
        headers=auth_header(fx.admin_token),
        json={"remarks": "nope"},
    )
    assert res.status_code == 409, res.text


def test_half_day_leave_metrics_remain_consistent_with_partial_day(
    db_session: Session, client: TestClient
):
    """Full-day and half-day arithmetic must agree with the daily buckets."""
    fx, day = _setup(db_session, client, "HD7")

    half = apply_leave(client, fx, day, leave_type="HALF_DAY", half_day_session="FIRST_HALF")
    _approve(client, fx, half.json()["id"])

    # Remaining half marked LATE through the normal correction path.
    res = client.post(
        "/api/v1/attendance/mark",
        headers=auth_header(fx.admin_token),
        json={
            "batch_id": fx.batch.id,
            "attendance_date": day.isoformat(),
            "items": [{"learner_id": fx.learner.id, "remaining_half_status": "LATE", "reason": "Late arrival"}],
        },
    )
    assert res.status_code == 200, res.text

    metrics = calculate_learner_assignment_metrics(
        db_session, fx.assignment, fx.batch, period_start=day, period_end=day, as_of_date=day
    )
    assert metrics.late_days == 0.5
    assert metrics.approved_half_leave_days == 0.5
    assert metrics.countable_working_days == 0.5
    assert metrics.percentage_display == "100.00%"
