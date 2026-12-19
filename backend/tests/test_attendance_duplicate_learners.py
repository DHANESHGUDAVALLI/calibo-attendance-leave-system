"""Duplicate learner IDs in attendance marking payloads must be rejected.

AT-01 regression coverage: duplicate ``learner_id`` entries are rejected before
any attendance row or audit log is created or modified, while unique learner
IDs continue to work as before.
"""

from datetime import date, timedelta

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.models.academy import Learner, LearnerBatch
from app.models.attendance import Attendance, AttendanceAuditLog
from app.models.enums import AssignmentStatus, FullDayStatus, UserRole
from app.models.user import User
from app.schemas.attendance import AttendanceMarkItem
from app.services.attendance_service import mark_batch_attendance
from tests.conftest import auth_header
from tests.test_leave_date_bounds import build_fixture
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


def _add_second_learner(db_session: Session, fx, code: str, start_date: date) -> Learner:
    user = User(
        email=f"lr2_{code.lower()}@calibo.ai",
        username=f"lr2_{code.lower()}",
        password_hash=hash_password("Learner@123!"),
        role=UserRole.LEARNER,
        is_active=True,
        must_change_password=False,
    )
    db_session.add(user)
    db_session.flush()

    learner = Learner(
        user_id=user.id,
        learner_code=f"LRN2-{code}",
        full_name=f"{code} Learner Two",
        mobile_number="9444400003",
        joining_date=start_date,
    )
    db_session.add(learner)
    db_session.flush()
    db_session.add(
        LearnerBatch(
            learner_id=learner.id,
            batch_id=fx.batch.id,
            course_id=fx.batch.course_id,
            effective_start_date=start_date,
            status=AssignmentStatus.ACTIVE,
        )
    )
    db_session.commit()
    return learner


def _mark(client: TestClient, fx, day: date, items: list[dict]):
    return client.post(
        "/api/v1/attendance/mark",
        headers=auth_header(fx.admin_token),
        json={
            "batch_id": fx.batch.id,
            "attendance_date": day.isoformat(),
            "items": items,
        },
    )


def _attendance_rows(db_session: Session, fx, day: date) -> list[Attendance]:
    return list(
        db_session.scalars(
            select(Attendance).where(
                Attendance.batch_id == fx.batch.id,
                Attendance.attendance_date == day,
            )
        ).all()
    )


def _audit_rows(db_session: Session, fx, day: date) -> list[AttendanceAuditLog]:
    return list(
        db_session.scalars(
            select(AttendanceAuditLog).where(
                AttendanceAuditLog.batch_id == fx.batch.id,
                AttendanceAuditLog.attendance_date == day,
            )
        ).all()
    )


def test_duplicate_learner_ids_rejected_without_creating_records(
    db_session: Session, client: TestClient
):
    fx, day = _setup(db_session, client, "DUP1")

    res = _mark(
        client,
        fx,
        day,
        [
            {"learner_id": fx.learner.id, "full_day_status": "PRESENT"},
            {"learner_id": fx.learner.id, "full_day_status": "ABSENT"},
        ],
    )

    assert res.status_code in (400, 422), res.text
    assert "Duplicate learner_id" in res.text
    assert _attendance_rows(db_session, fx, day) == []
    assert _audit_rows(db_session, fx, day) == []


def test_duplicate_learner_ids_rejected_without_modifying_existing_records(
    db_session: Session, client: TestClient
):
    fx, day = _setup(db_session, client, "DUP2")

    created = _mark(
        client,
        fx,
        day,
        [{"learner_id": fx.learner.id, "full_day_status": "PRESENT"}],
    )
    assert created.status_code == 200, created.text
    assert created.json() == {"updated": 1}

    rows = _attendance_rows(db_session, fx, day)
    audits = _audit_rows(db_session, fx, day)
    assert len(rows) == 1
    assert len(audits) == 1
    original_row_id = rows[0].id
    original_audit_id = audits[0].id

    rejected = _mark(
        client,
        fx,
        day,
        [
            {"learner_id": fx.learner.id, "full_day_status": "ABSENT"},
            {"learner_id": fx.learner.id, "full_day_status": "LATE"},
        ],
    )

    assert rejected.status_code in (400, 422), rejected.text
    assert "Duplicate learner_id" in rejected.text

    db_session.expire_all()
    rows_after = _attendance_rows(db_session, fx, day)
    audits_after = _audit_rows(db_session, fx, day)
    assert len(rows_after) == 1
    assert rows_after[0].id == original_row_id
    assert rows_after[0].day_mode.value == "FULL_DAY"
    assert rows_after[0].full_day_status == FullDayStatus.PRESENT
    assert len(audits_after) == 1
    assert audits_after[0].id == original_audit_id


def test_unique_learner_ids_still_mark_attendance(
    db_session: Session, client: TestClient
):
    fx, day = _setup(db_session, client, "DUP3")
    second = _add_second_learner(
        db_session, fx, "DUP3", fx.assignment.effective_start_date
    )

    res = _mark(
        client,
        fx,
        day,
        [
            {"learner_id": fx.learner.id, "full_day_status": "PRESENT"},
            {"learner_id": second.id, "full_day_status": "LATE"},
        ],
    )

    assert res.status_code == 200, res.text
    assert res.json() == {"updated": 2}

    rows = _attendance_rows(db_session, fx, day)
    audits = _audit_rows(db_session, fx, day)
    assert len(rows) == 2
    assert len(audits) == 2
    by_learner = {row.learner_id: row.full_day_status for row in rows}
    assert by_learner == {
        fx.learner.id: FullDayStatus.PRESENT,
        second.id: FullDayStatus.LATE,
    }


def test_service_rejects_duplicate_learners_before_mutations(
    db_session: Session, client: TestClient
):
    fx, day = _setup(db_session, client, "DUP4")
    admin = db_session.scalar(select(User).where(User.username == "admin"))

    with pytest.raises(HTTPException) as exc_info:
        mark_batch_attendance(
            db=db_session,
            actor=admin,
            batch_id=fx.batch.id,
            attendance_date=day,
            items=[
                AttendanceMarkItem(learner_id=fx.learner.id, full_day_status=FullDayStatus.PRESENT),
                AttendanceMarkItem(learner_id=fx.learner.id, full_day_status=FullDayStatus.ABSENT),
            ],
        )

    assert exc_info.value.status_code == 400
    assert "Duplicate learner_id" in str(exc_info.value.detail)
    assert _attendance_rows(db_session, fx, day) == []
    assert _audit_rows(db_session, fx, day) == []
