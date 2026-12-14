"""Phase 1.1 regression tests: attendance base-state restoration.

The attendance row keeps a *base state* (the day as if no leave were approved)
separate from the effective state derived from the active leave links. These
tests lock the behaviour required after the Phase 1 verification found that a
revocation restored the oldest leave snapshot instead of the latest valid state.
"""

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.attendance import Attendance, AttendanceLeaveLink
from app.models.enums import (
    DayMode,
    FullDayStatus,
    HalfDayAttendanceStatus,
    HalfDaySession,
)
from app.models.leave import LeaveApplication
from app.services.attendance_calc_service import calculate_learner_assignment_metrics
from app.services.attendance_state import EffectiveState, apply_remaining_half_to_base
from app.services.leave_attendance_sync import list_active_links
from tests.conftest import auth_header
from tests.test_leave_date_bounds import apply_leave, build_fixture
from tests.test_leave_half_day_multi import last_weekday


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _setup(db_session: Session, client: TestClient, code: str, *, mark_present: bool = True):
    day = last_weekday(date.today(), 0)
    fx = build_fixture(
        db_session,
        client,
        code=code,
        learner_start=day - timedelta(days=30),
        batch_start=day - timedelta(days=45),
        batch_end=day + timedelta(days=30),
    )
    if mark_present:
        _mark_full_day(client, fx, day, "PRESENT")
    return fx, day


def _recent_weekday(reference: date) -> date:
    """A weekday inside the default 3-day trainer correction window."""
    for delta in range(0, 4):
        cur = reference - timedelta(days=delta)
        if cur.weekday() < 5:
            return cur
    raise AssertionError("no weekday within the trainer correction window")


def _mark_full_day(
    client: TestClient, fx, day: date, status: str, *, token: str | None = None, reason: str = "correction"
):
    return client.post(
        "/api/v1/attendance/mark",
        headers=auth_header(token or fx.admin_token),
        json={
            "batch_id": fx.batch.id,
            "attendance_date": day.isoformat(),
            "items": [{"learner_id": fx.learner.id, "full_day_status": status, "reason": reason}],
        },
    )


def _mark_remaining(
    client: TestClient, fx, day: date, status: str, *, token: str | None = None, reason: str = "correction"
):
    return client.post(
        "/api/v1/attendance/mark",
        headers=auth_header(token or fx.admin_token),
        json={
            "batch_id": fx.batch.id,
            "attendance_date": day.isoformat(),
            "items": [{"learner_id": fx.learner.id, "remaining_half_status": status, "reason": reason}],
        },
    )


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


def _submit_half(client: TestClient, fx, day: date, session: str) -> int:
    res = apply_leave(client, fx, day, leave_type="HALF_DAY", half_day_session=session)
    assert res.status_code == 201, res.text
    return res.json()["id"]


def _submit_full(client: TestClient, fx, day: date) -> int:
    res = apply_leave(client, fx, day, leave_type="FULL_DAY")
    assert res.status_code == 201, res.text
    return res.json()["id"]


def _approve(client: TestClient, fx, leave_id: int) -> None:
    res = client.post(
        f"/api/v1/leaves/{leave_id}/approve",
        headers=auth_header(fx.admin_token),
        json={"remarks": "approved"},
    )
    assert res.status_code == 200, res.text


def _revoke(client: TestClient, fx, leave_id: int) -> None:
    res = client.post(
        f"/api/v1/leaves/{leave_id}/revoke",
        headers=auth_header(fx.admin_token),
        json={"reason": "Correction"},
    )
    assert res.status_code == 200, res.text


def _row(db_session: Session, fx, day: date) -> Attendance:
    row = db_session.scalar(
        select(Attendance).where(
            Attendance.learner_id == fx.learner.id,
            Attendance.batch_id == fx.batch.id,
            Attendance.attendance_date == day,
        )
    )
    assert row is not None
    return row


def _base(row: Attendance) -> tuple:
    return (
        row.base_day_mode,
        row.base_full_day_status,
        row.base_leave_session,
        row.base_remaining_half_status,
    )


# ---------------------------------------------------------------------------
# Pure base-state helper
# ---------------------------------------------------------------------------


def test_remaining_half_correction_becomes_a_partial_day_base():
    base = EffectiveState(day_mode=DayMode.FULL_DAY, full_day_status=FullDayStatus.PRESENT)
    corrected = apply_remaining_half_to_base(base, HalfDayAttendanceStatus.LATE)
    assert corrected.day_mode == DayMode.PARTIAL_DAY
    assert corrected.remaining_half_status == HalfDayAttendanceStatus.LATE
    assert corrected.full_day_status is None


def test_remaining_half_correction_keeps_partial_day_shape():
    base = EffectiveState(
        day_mode=DayMode.PARTIAL_DAY, remaining_half_status=HalfDayAttendanceStatus.PRESENT
    )
    corrected = apply_remaining_half_to_base(base, HalfDayAttendanceStatus.ABSENT)
    assert corrected.day_mode == DayMode.PARTIAL_DAY
    assert corrected.remaining_half_status == HalfDayAttendanceStatus.ABSENT


# ---------------------------------------------------------------------------
# The Phase 1 verification bug
# ---------------------------------------------------------------------------


def test_admin_correction_between_two_leaves_survives_revocation(
    db_session: Session, client: TestClient
):
    """approve → revoke → admin correction → approve → revoke keeps ABSENT."""
    fx, day = _setup(db_session, client, "BST1")

    first = _submit_half(client, fx, day, "FIRST_HALF")
    _approve(client, fx, first)
    _revoke(client, fx, first)

    assert _row(db_session, fx, day).full_day_status == FullDayStatus.PRESENT

    res = _override(client, fx, day, day_mode="FULL_DAY", full_day_status="ABSENT")
    assert res.status_code == 200, res.text
    row = _row(db_session, fx, day)
    assert (row.day_mode, row.full_day_status) == (DayMode.FULL_DAY, FullDayStatus.ABSENT)
    assert _base(row) == (DayMode.FULL_DAY, FullDayStatus.ABSENT, None, None)

    second = _submit_half(client, fx, day, "SECOND_HALF")
    _approve(client, fx, second)
    row = _row(db_session, fx, day)
    # The remaining (first) half keeps the corrected ABSENT.
    assert row.day_mode == DayMode.HALF_DAY_LEAVE
    assert row.leave_session == HalfDaySession.SECOND_HALF
    assert row.remaining_half_status == HalfDayAttendanceStatus.ABSENT

    _revoke(client, fx, second)
    row = _row(db_session, fx, day)
    assert (row.day_mode, row.full_day_status) == (DayMode.FULL_DAY, FullDayStatus.ABSENT)
    assert _base(row) == (DayMode.FULL_DAY, FullDayStatus.ABSENT, None, None)

    # The correction is still what the reports see.
    metrics = calculate_learner_assignment_metrics(
        db_session, fx.assignment, fx.batch, period_start=day, period_end=day, as_of_date=day
    )
    assert metrics.absent_days == 1.0
    assert metrics.present_days == 0.0


# ---------------------------------------------------------------------------
# Two-half ordering
# ---------------------------------------------------------------------------


def test_first_half_then_second_half_restores_the_base_state(
    db_session: Session, client: TestClient
):
    fx, day = _setup(db_session, client, "BST2")

    first = _submit_half(client, fx, day, "FIRST_HALF")
    second = _submit_half(client, fx, day, "SECOND_HALF")
    _approve(client, fx, first)
    _approve(client, fx, second)

    row = _row(db_session, fx, day)
    assert (row.day_mode, row.full_day_status) == (DayMode.FULL_DAY, FullDayStatus.ON_LEAVE)
    assert row.leave_application_id is None  # neither application owns the day
    assert len(list_active_links(db_session, row.id)) == 2

    _revoke(client, fx, first)
    row = _row(db_session, fx, day)
    assert row.day_mode == DayMode.HALF_DAY_LEAVE
    assert row.leave_session == HalfDaySession.SECOND_HALF
    assert row.remaining_half_status == HalfDayAttendanceStatus.PRESENT

    _revoke(client, fx, second)
    row = _row(db_session, fx, day)
    assert (row.day_mode, row.full_day_status) == (DayMode.FULL_DAY, FullDayStatus.PRESENT)
    assert row.leave_application_id is None


def test_second_half_then_first_half_restores_the_base_state(
    db_session: Session, client: TestClient
):
    fx, day = _setup(db_session, client, "BST3")

    second = _submit_half(client, fx, day, "SECOND_HALF")
    first = _submit_half(client, fx, day, "FIRST_HALF")
    _approve(client, fx, second)
    _approve(client, fx, first)

    row = _row(db_session, fx, day)
    assert (row.day_mode, row.full_day_status) == (DayMode.FULL_DAY, FullDayStatus.ON_LEAVE)

    _revoke(client, fx, second)
    row = _row(db_session, fx, day)
    assert row.day_mode == DayMode.HALF_DAY_LEAVE
    assert row.leave_session == HalfDaySession.FIRST_HALF
    assert row.leave_application_id == first
    assert row.remaining_half_status == HalfDayAttendanceStatus.PRESENT

    _revoke(client, fx, first)
    row = _row(db_session, fx, day)
    assert (row.day_mode, row.full_day_status) == (DayMode.FULL_DAY, FullDayStatus.PRESENT)


def test_revoking_one_half_preserves_the_other_and_the_base(
    db_session: Session, client: TestClient
):
    fx, day = _setup(db_session, client, "BST4")

    first = _submit_half(client, fx, day, "FIRST_HALF")
    second = _submit_half(client, fx, day, "SECOND_HALF")
    _approve(client, fx, first)
    _approve(client, fx, second)

    _revoke(client, fx, second)
    row = _row(db_session, fx, day)
    assert row.day_mode == DayMode.HALF_DAY_LEAVE
    assert row.leave_session == HalfDaySession.FIRST_HALF
    assert row.leave_application_id == first
    assert _base(row) == (DayMode.FULL_DAY, FullDayStatus.PRESENT, None, None)

    remaining = list_active_links(db_session, row.id)
    assert len(remaining) == 1
    assert remaining[0].leave_application_id == first
    assert remaining[0].is_active is True


# ---------------------------------------------------------------------------
# Remaining-half corrections
# ---------------------------------------------------------------------------


def test_remaining_half_correction_survives_revocation(db_session: Session, client: TestClient):
    fx, day = _setup(db_session, client, "BST5")

    leave_id = _submit_half(client, fx, day, "FIRST_HALF")
    _approve(client, fx, leave_id)

    res = _mark_remaining(client, fx, day, "LATE")
    assert res.status_code == 200, res.text

    row = _row(db_session, fx, day)
    assert row.remaining_half_status == HalfDayAttendanceStatus.LATE

    _revoke(client, fx, leave_id)
    row = _row(db_session, fx, day)
    # The covered half is gone; the independently recorded half is preserved.
    assert row.day_mode == DayMode.PARTIAL_DAY
    assert row.remaining_half_status == HalfDayAttendanceStatus.LATE
    assert _base(row) == (DayMode.PARTIAL_DAY, None, None, HalfDayAttendanceStatus.LATE)


def test_remaining_half_correction_on_an_unmarked_day_survives_revocation(
    db_session: Session, client: TestClient
):
    fx, day = _setup(db_session, client, "BST6", mark_present=False)

    leave_id = _submit_half(client, fx, day, "FIRST_HALF")
    _approve(client, fx, leave_id)

    res = _mark_remaining(client, fx, day, "PRESENT")
    assert res.status_code == 200, res.text

    _revoke(client, fx, leave_id)
    row = _row(db_session, fx, day)
    assert row.day_mode == DayMode.PARTIAL_DAY
    assert row.remaining_half_status == HalfDayAttendanceStatus.PRESENT
    assert _base(row) == (DayMode.PARTIAL_DAY, None, None, HalfDayAttendanceStatus.PRESENT)


# ---------------------------------------------------------------------------
# Full-day behaviour is unchanged
# ---------------------------------------------------------------------------


def test_full_day_leave_revocation_restores_the_base_state(db_session: Session, client: TestClient):
    fx, day = _setup(db_session, client, "BST7")

    leave_id = _submit_full(client, fx, day)
    _approve(client, fx, leave_id)

    row = _row(db_session, fx, day)
    assert (row.day_mode, row.full_day_status) == (DayMode.FULL_DAY, FullDayStatus.ON_LEAVE)
    assert row.leave_application_id == leave_id

    _revoke(client, fx, leave_id)
    row = _row(db_session, fx, day)
    assert (row.day_mode, row.full_day_status) == (DayMode.FULL_DAY, FullDayStatus.PRESENT)
    assert row.leave_application_id is None


def test_full_day_leave_after_an_admin_correction_restores_the_correction(
    db_session: Session, client: TestClient
):
    fx, day = _setup(db_session, client, "BST8")

    first = _submit_full(client, fx, day)
    _approve(client, fx, first)
    _revoke(client, fx, first)

    res = _override(client, fx, day, day_mode="FULL_DAY", full_day_status="LATE")
    assert res.status_code == 200, res.text

    second = _submit_full(client, fx, day)
    _approve(client, fx, second)
    _revoke(client, fx, second)

    row = _row(db_session, fx, day)
    assert (row.day_mode, row.full_day_status) == (DayMode.FULL_DAY, FullDayStatus.LATE)


def test_mark_correction_between_two_leaves_survives_revocation(
    db_session: Session, client: TestClient
):
    """The normal (non-override) correction path maintains the base state too."""
    fx, day = _setup(db_session, client, "BST12")

    first = _submit_half(client, fx, day, "FIRST_HALF")
    _approve(client, fx, first)
    _revoke(client, fx, first)

    res = _mark_full_day(client, fx, day, "ABSENT", reason="present in class but left early")
    assert res.status_code == 200, res.text

    second = _submit_half(client, fx, day, "SECOND_HALF")
    _approve(client, fx, second)
    row = _row(db_session, fx, day)
    assert row.remaining_half_status == HalfDayAttendanceStatus.ABSENT

    _revoke(client, fx, second)
    row = _row(db_session, fx, day)
    assert (row.day_mode, row.full_day_status) == (DayMode.FULL_DAY, FullDayStatus.ABSENT)


def test_full_day_override_during_active_leave_updates_the_base_not_the_leave(
    db_session: Session, client: TestClient
):
    """Approved leave still wins in the effective view; the override is kept."""
    fx, day = _setup(db_session, client, "BST13")

    leave_id = _submit_half(client, fx, day, "FIRST_HALF")
    _approve(client, fx, leave_id)

    res = _override(client, fx, day, day_mode="FULL_DAY", full_day_status="ABSENT")
    assert res.status_code == 200, res.text

    row = _row(db_session, fx, day)
    assert row.day_mode == DayMode.HALF_DAY_LEAVE
    assert row.leave_session == HalfDaySession.FIRST_HALF
    assert row.leave_application_id == leave_id
    # The uncovered half carries the override.
    assert row.remaining_half_status == HalfDayAttendanceStatus.ABSENT
    assert _base(row) == (DayMode.FULL_DAY, FullDayStatus.ABSENT, None, None)

    _revoke(client, fx, leave_id)
    row = _row(db_session, fx, day)
    assert (row.day_mode, row.full_day_status) == (DayMode.FULL_DAY, FullDayStatus.ABSENT)


# ---------------------------------------------------------------------------
# Leave coverage cannot be edited through the attendance endpoints
# ---------------------------------------------------------------------------


def test_trainer_cannot_rewrite_the_half_covered_by_leave(
    db_session: Session, client: TestClient
):
    day = _recent_weekday(date.today())
    fx = build_fixture(
        db_session,
        client,
        code="BST9",
        learner_start=day - timedelta(days=30),
        batch_start=day - timedelta(days=45),
        batch_end=day + timedelta(days=30),
    )
    assert _mark_full_day(client, fx, day, "PRESENT").status_code == 200

    leave_id = _submit_half(client, fx, day, "FIRST_HALF")
    _approve(client, fx, leave_id)

    # A full-day status alone cannot replace the leave-covered half.
    res = _mark_full_day(client, fx, day, "ABSENT", token=fx.trainer_token)
    assert res.status_code == 400, res.text
    row = _row(db_session, fx, day)
    assert row.day_mode == DayMode.HALF_DAY_LEAVE
    assert row.leave_session == HalfDaySession.FIRST_HALF
    assert row.leave_application_id == leave_id

    # The uncovered half is the only thing a Trainer can correct.
    res = _mark_remaining(client, fx, day, "LATE", token=fx.trainer_token)
    assert res.status_code == 200, res.text
    row = _row(db_session, fx, day)
    assert row.day_mode == DayMode.HALF_DAY_LEAVE
    assert row.leave_session == HalfDaySession.FIRST_HALF
    assert row.remaining_half_status == HalfDayAttendanceStatus.LATE


def test_trainer_cannot_mark_a_full_day_leave(db_session: Session, client: TestClient):
    day = _recent_weekday(date.today())
    fx = build_fixture(
        db_session,
        client,
        code="BST10",
        learner_start=day - timedelta(days=30),
        batch_start=day - timedelta(days=45),
        batch_end=day + timedelta(days=30),
    )

    leave_id = _submit_full(client, fx, day)
    _approve(client, fx, leave_id)

    res = _mark_full_day(client, fx, day, "PRESENT", token=fx.trainer_token)
    assert res.status_code == 403, res.text
    assert "approved leave" in res.json()["detail"].lower()

    row = _row(db_session, fx, day)
    assert (row.day_mode, row.full_day_status) == (DayMode.FULL_DAY, FullDayStatus.ON_LEAVE)


# ---------------------------------------------------------------------------
# Foreign-key safety
# ---------------------------------------------------------------------------


def test_leave_application_with_links_cannot_be_deleted(db_session: Session, client: TestClient):
    fx, day = _setup(db_session, client, "BST11")

    leave_id = _submit_half(client, fx, day, "FIRST_HALF")
    _approve(client, fx, leave_id)

    leave = db_session.get(LeaveApplication, leave_id)
    assert leave is not None

    with pytest.raises(IntegrityError):
        db_session.delete(leave)
        db_session.flush()
    db_session.rollback()

    # Nothing was destroyed: the application and its restore snapshot survive.
    assert db_session.get(LeaveApplication, leave_id) is not None
    assert (
        db_session.scalar(
            select(func.count(AttendanceLeaveLink.id)).where(
                AttendanceLeaveLink.leave_application_id == leave_id
            )
        )
        == 1
    )
