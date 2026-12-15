"""Date-integrity rules for learner onboarding and batch transfers.

BRD §3.5/§10 require a learner to belong to exactly one active batch at a time,
and every assignment must sit inside that batch's date window. These tests pin
the validation added for:

* ``POST /admin/learners``  - ``joining_date`` must fall inside the assigned batch,
* ``PATCH /admin/learners`` - a changed ``joining_date`` must stay inside the
  learner's current batch,
* ``POST /admin/learners/{id}/transfer-batch`` - ``effective_date`` must fall
  inside the target batch and must leave a valid interval in the current batch.

Every rejection is also asserted to persist nothing: no user, learner,
assignment, or scheduled job may be created by an invalid request.
"""

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.academy import Batch, Course, Learner, LearnerBatch
from app.models.enums import AssignmentStatus, BatchStatus
from app.models.notification import ScheduledJob
from app.models.user import User
from tests.conftest import auth_header, login_as

ADMIN_CREDENTIALS = ("admin@calibo.ai", "ChangeMe@123!")


def _admin_headers(client: TestClient) -> dict[str, str]:
    return auth_header(login_as(client, *ADMIN_CREDENTIALS)["access_token"])


def _seed_course_and_batches(db: Session) -> tuple[Course, Batch]:
    """Create one course and the learner's current batch.

    Current batch: started 20 days ago, ends in 10 days.
    """
    today = date.today()
    course = Course(course_code="PY101", course_name="Python Foundations", is_active=True)
    db.add(course)
    db.flush()
    current = Batch(
        batch_code="B-CUR",
        batch_name="Current Batch",
        course_id=course.id,
        start_date=today - timedelta(days=20),
        end_date=today + timedelta(days=10),
        status=BatchStatus.ACTIVE,
    )
    db.add(current)
    db.commit()
    return course, current


def _make_target_batch(
    db: Session, course: Course, *, start_offset: int, end_offset: int, code: str = "B-TGT"
) -> Batch:
    today = date.today()
    batch = Batch(
        batch_code=code,
        batch_name=f"Target {code}",
        course_id=course.id,
        start_date=today + timedelta(days=start_offset),
        end_date=today + timedelta(days=end_offset),
        status=BatchStatus.ACTIVE,
    )
    db.add(batch)
    db.commit()
    return batch


def _create_learner(
    client: TestClient,
    headers: dict[str, str],
    *,
    batch_id: int,
    joining_date: date,
    suffix: str = "one",
):
    return client.post(
        "/api/v1/admin/learners",
        headers=headers,
        json={
            "full_name": f"Learner {suffix}",
            "email": f"learner_{suffix}@calibo.ai",
            "username": f"learner_{suffix}",
            "mobile_number": "9999999999",
            "joining_date": joining_date.isoformat(),
            "batch_id": batch_id,
        },
    )


def _count(db: Session, model) -> int:
    db.expire_all()
    return db.scalar(select(func.count()).select_from(model)) or 0


def _snapshot(db: Session) -> dict[str, int]:
    return {
        "users": _count(db, User),
        "learners": _count(db, Learner),
        "assignments": _count(db, LearnerBatch),
        "jobs": _count(db, ScheduledJob),
    }


def _assert_unchanged(db: Session, snapshot: dict[str, int]) -> None:
    assert _snapshot(db) == snapshot


# --- Learner creation -------------------------------------------------------


@pytest.mark.parametrize("offset_days", [-30, 30], ids=["before_batch_start", "after_batch_end"])
def test_create_learner_rejects_joining_date_outside_batch(
    db_session: Session, client: TestClient, offset_days: int
):
    _, current = _seed_course_and_batches(db_session)
    headers = _admin_headers(client)
    joining = date.today() + timedelta(days=offset_days)
    before = _snapshot(db_session)

    res = _create_learner(client, headers, batch_id=current.id, joining_date=joining)

    assert res.status_code == 400, res.text
    assert "Joining date must fall within the assigned batch dates" in res.json()["detail"]
    _assert_unchanged(db_session, before)


def test_create_learner_accepts_joining_date_inside_batch(db_session: Session, client: TestClient):
    _, current = _seed_course_and_batches(db_session)
    headers = _admin_headers(client)
    joining = date.today() - timedelta(days=15)

    res = _create_learner(client, headers, batch_id=current.id, joining_date=joining)

    assert res.status_code == 201, res.text
    learner_id = res.json()["id"]
    assignment = db_session.scalar(
        select(LearnerBatch).where(LearnerBatch.learner_id == learner_id)
    )
    assert assignment is not None
    assert assignment.status == AssignmentStatus.ACTIVE
    assert assignment.effective_start_date == joining


# --- Learner update ---------------------------------------------------------


@pytest.mark.parametrize("offset_days", [-30, 30], ids=["before_batch_start", "after_batch_end"])
def test_update_learner_rejects_joining_date_outside_current_batch(
    db_session: Session, client: TestClient, offset_days: int
):
    _, current = _seed_course_and_batches(db_session)
    headers = _admin_headers(client)
    original = date.today() - timedelta(days=15)
    created = _create_learner(client, headers, batch_id=current.id, joining_date=original)
    assert created.status_code == 201, created.text
    learner_id = created.json()["id"]

    res = client.patch(
        f"/api/v1/admin/learners/{learner_id}",
        headers=headers,
        json={"joining_date": (date.today() + timedelta(days=offset_days)).isoformat()},
    )

    assert res.status_code == 400, res.text
    assert "current batch dates" in res.json()["detail"]
    db_session.expire_all()
    assert db_session.get(Learner, learner_id).joining_date == original


def test_update_learner_accepts_joining_date_inside_current_batch(
    db_session: Session, client: TestClient
):
    _, current = _seed_course_and_batches(db_session)
    headers = _admin_headers(client)
    created = _create_learner(
        client, headers, batch_id=current.id, joining_date=date.today() - timedelta(days=15)
    )
    assert created.status_code == 201, created.text
    learner_id = created.json()["id"]
    new_joining = date.today() - timedelta(days=10)

    res = client.patch(
        f"/api/v1/admin/learners/{learner_id}",
        headers=headers,
        json={"joining_date": new_joining.isoformat()},
    )

    assert res.status_code == 200, res.text
    assert res.json()["joining_date"] == new_joining.isoformat()


# --- Transfers --------------------------------------------------------------


def test_transfer_rejects_effective_date_after_target_batch_end(
    db_session: Session, client: TestClient
):
    course, current = _seed_course_and_batches(db_session)
    headers = _admin_headers(client)
    created = _create_learner(
        client, headers, batch_id=current.id, joining_date=date.today() - timedelta(days=15)
    )
    learner_id = created.json()["id"]
    target = _make_target_batch(db_session, course, start_offset=-5, end_offset=20)
    effective = date.today() + timedelta(days=25)
    before = _snapshot(db_session)

    res = client.post(
        f"/api/v1/admin/learners/{learner_id}/transfer-batch",
        headers=headers,
        json={"target_batch_id": target.id, "effective_date": effective.isoformat()},
    )

    assert res.status_code == 400, res.text
    assert "within the target batch dates" in res.json()["detail"]
    _assert_unchanged(db_session, before)


def test_transfer_rejects_effective_date_before_target_batch_start(
    db_session: Session, client: TestClient
):
    course, current = _seed_course_and_batches(db_session)
    headers = _admin_headers(client)
    created = _create_learner(
        client, headers, batch_id=current.id, joining_date=date.today() - timedelta(days=15)
    )
    learner_id = created.json()["id"]
    # Target batch starts in 5 days; a transfer in 2 days would land before it.
    target = _make_target_batch(db_session, course, start_offset=5, end_offset=40)
    effective = date.today() + timedelta(days=2)
    before = _snapshot(db_session)

    res = client.post(
        f"/api/v1/admin/learners/{learner_id}/transfer-batch",
        headers=headers,
        json={"target_batch_id": target.id, "effective_date": effective.isoformat()},
    )

    assert res.status_code == 400, res.text
    assert "within the target batch dates" in res.json()["detail"]
    _assert_unchanged(db_session, before)


def test_transfer_rejects_effective_date_after_current_batch_end(
    db_session: Session, client: TestClient
):
    course, current = _seed_course_and_batches(db_session)
    headers = _admin_headers(client)
    created = _create_learner(
        client, headers, batch_id=current.id, joining_date=date.today() - timedelta(days=15)
    )
    learner_id = created.json()["id"]
    target = _make_target_batch(db_session, course, start_offset=-5, end_offset=60)
    # Current batch ends in 10 days, so a transfer in 15 days leaves a gap.
    effective = date.today() + timedelta(days=15)
    before = _snapshot(db_session)

    res = client.post(
        f"/api/v1/admin/learners/{learner_id}/transfer-batch",
        headers=headers,
        json={"target_batch_id": target.id, "effective_date": effective.isoformat()},
    )

    assert res.status_code == 400, res.text
    assert "current batch end date" in res.json()["detail"]
    _assert_unchanged(db_session, before)


def test_transfer_rejects_effective_date_on_assignment_start(
    db_session: Session, client: TestClient
):
    course, current = _seed_course_and_batches(db_session)
    headers = _admin_headers(client)
    today = date.today()
    created = _create_learner(client, headers, batch_id=current.id, joining_date=today)
    learner_id = created.json()["id"]
    target = _make_target_batch(db_session, course, start_offset=-5, end_offset=60)
    before = _snapshot(db_session)

    res = client.post(
        f"/api/v1/admin/learners/{learner_id}/transfer-batch",
        headers=headers,
        json={"target_batch_id": target.id, "effective_date": today.isoformat()},
    )

    assert res.status_code == 400, res.text
    assert "after the current batch assignment start date" in res.json()["detail"]
    _assert_unchanged(db_session, before)


def test_transfer_valid_future_date_creates_scheduled_job(
    db_session: Session, client: TestClient
):
    course, current = _seed_course_and_batches(db_session)
    headers = _admin_headers(client)
    created = _create_learner(
        client, headers, batch_id=current.id, joining_date=date.today() - timedelta(days=15)
    )
    learner_id = created.json()["id"]
    target = _make_target_batch(db_session, course, start_offset=-5, end_offset=60)
    effective = date.today() + timedelta(days=3)

    res = client.post(
        f"/api/v1/admin/learners/{learner_id}/transfer-batch",
        headers=headers,
        json={"target_batch_id": target.id, "effective_date": effective.isoformat()},
    )

    assert res.status_code == 200, res.text
    assert res.json()["status"] == "SCHEDULED"
    db_session.expire_all()
    scheduled = db_session.scalars(
        select(LearnerBatch).where(
            LearnerBatch.learner_id == learner_id,
            LearnerBatch.status == AssignmentStatus.SCHEDULED,
        )
    ).all()
    assert len(scheduled) == 1
    assert scheduled[0].batch_id == target.id
    assert scheduled[0].effective_start_date == effective
    assert _count(db_session, ScheduledJob) == 1


def test_transfer_valid_immediate_date_completes(db_session: Session, client: TestClient):
    course, current = _seed_course_and_batches(db_session)
    headers = _admin_headers(client)
    created = _create_learner(
        client, headers, batch_id=current.id, joining_date=date.today() - timedelta(days=15)
    )
    learner_id = created.json()["id"]
    target = _make_target_batch(db_session, course, start_offset=-5, end_offset=60)
    today = date.today()

    res = client.post(
        f"/api/v1/admin/learners/{learner_id}/transfer-batch",
        headers=headers,
        json={"target_batch_id": target.id, "effective_date": today.isoformat()},
    )

    assert res.status_code == 200, res.text
    assert res.json()["status"] == "COMPLETED"
    db_session.expire_all()
    previous = db_session.get(LearnerBatch, current_lb_id(db_session, learner_id, current.id))
    assert previous.status == AssignmentStatus.ENDED
    assert previous.effective_end_date == today - timedelta(days=1)
    active = db_session.scalars(
        select(LearnerBatch).where(
            LearnerBatch.learner_id == learner_id,
            LearnerBatch.status == AssignmentStatus.ACTIVE,
        )
    ).all()
    assert len(active) == 1
    assert active[0].batch_id == target.id
    assert active[0].effective_start_date == today
    assert _count(db_session, ScheduledJob) == 0


def current_lb_id(db: Session, learner_id: int, batch_id: int) -> int:
    row = db.scalar(
        select(LearnerBatch).where(
            LearnerBatch.learner_id == learner_id,
            LearnerBatch.batch_id == batch_id,
        )
    )
    assert row is not None
    return row.id
