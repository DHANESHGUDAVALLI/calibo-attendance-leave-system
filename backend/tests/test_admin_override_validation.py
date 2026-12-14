from datetime import date, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.attendance import Attendance, AttendanceAuditLog
from app.models.enums import DayMode, FullDayStatus, HalfDayAttendanceStatus
from tests.conftest import auth_header
from tests.test_leave_date_bounds import build_fixture, next_weekday
from tests.test_leave_half_day_multi import last_weekday


def _setup(db_session: Session, client: TestClient, code: str):
    monday = last_weekday(date.today(), 0)
    fx = build_fixture(
        db_session,
        client,
        code=code,
        learner_start=monday - timedelta(days=30),
        batch_start=monday - timedelta(days=45),
        batch_end=monday + timedelta(days=30),
    )
    return fx, monday


def _override(client: TestClient, fx, day: date, **payload):
    body = {
        "learner_id": fx.learner.id,
        "batch_id": fx.batch.id,
        "attendance_date": day.isoformat(),
        "reason": "admin correction",
    }
    body.update(payload)
    return client.post(
        "/api/v1/attendance/admin-override",
        headers=auth_header(fx.admin_token),
        json=body,
    )


def _row(db_session: Session, fx, day: date) -> Attendance | None:
    return db_session.scalar(
        select(Attendance).where(
            Attendance.learner_id == fx.learner.id,
            Attendance.batch_id == fx.batch.id,
            Attendance.attendance_date == day,
        )
    )


def test_full_day_override_requires_status(db_session: Session, client: TestClient):
    fx, day = _setup(db_session, client, "OV1")
    res = _override(client, fx, day, day_mode="FULL_DAY")
    assert res.status_code == 422, res.text
    assert "full_day_status is required" in res.text


def test_half_day_override_requires_session(db_session: Session, client: TestClient):
    fx, day = _setup(db_session, client, "OV2")
    res = _override(client, fx, day, day_mode="HALF_DAY_LEAVE")
    assert res.status_code == 422, res.text
    assert "leave_session is required" in res.text


def test_full_day_override_rejects_half_day_fields(db_session: Session, client: TestClient):
    fx, day = _setup(db_session, client, "OV3")
    res = _override(
        client, fx, day,
        day_mode="FULL_DAY",
        full_day_status="PRESENT",
        leave_session="FIRST_HALF",
    )
    assert res.status_code == 422, res.text
    assert "not allowed" in res.text


def test_partial_day_override_requires_remaining_half(db_session: Session, client: TestClient):
    fx, day = _setup(db_session, client, "OV4")
    res = _override(client, fx, day, day_mode="PARTIAL_DAY")
    assert res.status_code == 422, res.text
    assert "remaining_half_status is required" in res.text


def test_unmarked_override_rejects_statuses(db_session: Session, client: TestClient):
    fx, day = _setup(db_session, client, "OV5")
    res = _override(client, fx, day, day_mode="UNMARKED", full_day_status="PRESENT")
    assert res.status_code == 422, res.text
    assert "No status may be supplied" in res.text


def test_full_day_on_leave_override_is_readable_everywhere(db_session: Session, client: TestClient):
    fx, day = _setup(db_session, client, "OV6")

    res = _override(client, fx, day, day_mode="FULL_DAY", full_day_status="ON_LEAVE")
    assert res.status_code == 200, res.text

    daily = client.get(
        f"/api/v1/reports/daily?batch_id={fx.batch.id}&report_date={day.isoformat()}",
        headers=auth_header(fx.admin_token),
    )
    assert daily.status_code == 200, daily.text
    assert daily.json()["summary"]["on_leave"] == 1.0

    mine = client.get("/api/v1/attendance/my", headers=auth_header(fx.learner_token))
    assert mine.status_code == 200, mine.text
    statuses = [
        d["status"]
        for period in mine.json()
        for d in period["calendar_days"]
        if d["date"] == day.isoformat()
    ]
    assert statuses == ["ON_LEAVE"]


def test_legacy_row_with_null_status_does_not_crash_reports(db_session: Session, client: TestClient):
    fx, day = _setup(db_session, client, "OV7")
    db_session.add(
        Attendance(
            learner_id=fx.learner.id,
            batch_id=fx.batch.id,
            attendance_date=day,
            day_mode=DayMode.FULL_DAY,
            full_day_status=None,
        )
    )
    db_session.commit()

    daily = client.get(
        f"/api/v1/reports/daily?batch_id={fx.batch.id}&report_date={day.isoformat()}",
        headers=auth_header(fx.admin_token),
    )
    assert daily.status_code == 200, daily.text
    learner_row = next(r for r in daily.json()["learners"] if r["learner_id"] == fx.learner.id)
    assert learner_row["status"] == "UNMARKED"

    mine = client.get("/api/v1/attendance/my", headers=auth_header(fx.learner_token))
    assert mine.status_code == 200, mine.text
    statuses = [
        d["status"]
        for period in mine.json()
        for d in period["calendar_days"]
        if d["date"] == day.isoformat()
    ]
    assert statuses == ["UNMARKED"]


def test_unmarked_override_clears_a_marked_day(db_session: Session, client: TestClient):
    fx, day = _setup(db_session, client, "OV8")

    marked = client.post(
        "/api/v1/attendance/mark",
        headers=auth_header(fx.admin_token),
        json={
            "batch_id": fx.batch.id,
            "attendance_date": day.isoformat(),
            "items": [{"learner_id": fx.learner.id, "full_day_status": "PRESENT"}],
        },
    )
    assert marked.status_code == 200, marked.text

    res = _override(client, fx, day, day_mode="UNMARKED")
    assert res.status_code == 200, res.text

    row = _row(db_session, fx, day)
    assert row is not None  # never deleted
    assert row.day_mode == DayMode.UNMARKED
    assert row.full_day_status is None

    audits = db_session.scalars(
        select(AttendanceAuditLog).where(
            AttendanceAuditLog.attendance_id == row.id,
            AttendanceAuditLog.action_type == "ADMIN_OVERRIDE",
        )
    ).all()
    assert audits
    assert audits[-1].previous_status == "PRESENT"
    assert audits[-1].new_status is None


def test_partial_day_override_is_stored_and_reported(db_session: Session, client: TestClient):
    fx, day = _setup(db_session, client, "OV9")

    res = _override(
        client, fx, day, day_mode="PARTIAL_DAY", remaining_half_status="PRESENT"
    )
    assert res.status_code == 200, res.text

    row = _row(db_session, fx, day)
    assert row.day_mode == DayMode.PARTIAL_DAY
    assert row.remaining_half_status == HalfDayAttendanceStatus.PRESENT
    assert row.full_day_status is None

    daily = client.get(
        f"/api/v1/reports/daily?batch_id={fx.batch.id}&report_date={day.isoformat()}",
        headers=auth_header(fx.admin_token),
    )
    assert daily.status_code == 200, daily.text
    learner_row = next(r for r in daily.json()["learners"] if r["learner_id"] == fx.learner.id)
    assert learner_row["status"].startswith("PARTIAL_DAY")
