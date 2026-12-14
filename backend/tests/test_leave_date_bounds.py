from datetime import date, timedelta

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.models.academy import Batch, Course, Learner, LearnerBatch
from app.models.enums import AssignmentStatus, BatchStatus, UserRole
from app.models.user import User
from tests.conftest import auth_header, login_as


def next_weekday(reference: date, weekday: int) -> date:
    delta = (weekday - reference.weekday()) % 7
    return reference + timedelta(days=delta or 7)


class LeaveFixture:
    def __init__(self, learner, batch, assignment, learner_token, admin_token, trainer_token):
        self.learner = learner
        self.batch = batch
        self.assignment = assignment
        self.learner_token = learner_token
        self.admin_token = admin_token
        self.trainer_token = trainer_token


def build_fixture(
    db_session: Session,
    client: TestClient,
    *,
    code: str = "BND",
    learner_start: date | None = None,
    learner_end: date | None = None,
    batch_start: date | None = None,
    batch_end: date | None = None,
) -> LeaveFixture:
    today = date.today()
    learner_start = learner_start or (today - timedelta(days=30))
    batch_start = batch_start or (today - timedelta(days=60))
    batch_end = batch_end or (today + timedelta(days=60))

    course = Course(course_code=f"{code}101", course_name=f"{code} Course", is_active=True)
    db_session.add(course)
    db_session.flush()
    batch = Batch(
        batch_code=f"B-{code}-1",
        batch_name=f"{code} Batch",
        course_id=course.id,
        start_date=batch_start,
        end_date=batch_end,
        status=BatchStatus.ACTIVE,
    )
    db_session.add(batch)
    db_session.flush()

    trainer_user = User(
        email=f"tr_{code.lower()}@calibo.ai",
        username=f"tr_{code.lower()}",
        password_hash=hash_password("Trainer@123!"),
        role=UserRole.TRAINER,
        is_active=True,
        must_change_password=False,
    )
    learner_user = User(
        email=f"lr_{code.lower()}@calibo.ai",
        username=f"lr_{code.lower()}",
        password_hash=hash_password("Learner@123!"),
        role=UserRole.LEARNER,
        is_active=True,
        must_change_password=False,
    )
    db_session.add_all([trainer_user, learner_user])
    db_session.flush()

    from app.models.academy import Trainer, TrainerBatch

    trainer = Trainer(
        user_id=trainer_user.id,
        trainer_code=f"TRN-{code}",
        full_name=f"{code} Trainer",
        mobile_number="9444400001",
    )
    learner = Learner(
        user_id=learner_user.id,
        learner_code=f"LRN-{code}",
        full_name=f"{code} Learner",
        mobile_number="9444400002",
        joining_date=learner_start,
    )
    db_session.add_all([trainer, learner])
    db_session.flush()
    db_session.add(TrainerBatch(trainer_id=trainer.id, batch_id=batch.id, is_active=True))
    assignment = LearnerBatch(
        learner_id=learner.id,
        batch_id=batch.id,
        course_id=course.id,
        effective_start_date=learner_start,
        effective_end_date=learner_end,
        status=AssignmentStatus.ACTIVE,
    )
    db_session.add(assignment)
    db_session.commit()

    return LeaveFixture(
        learner=learner,
        batch=batch,
        assignment=assignment,
        learner_token=login_as(client, f"lr_{code.lower()}", "Learner@123!")["access_token"],
        admin_token=login_as(client, "admin@calibo.ai", "ChangeMe@123!")["access_token"],
        trainer_token=login_as(client, f"tr_{code.lower()}", "Trainer@123!")["access_token"],
    )


def apply_leave(
    client: TestClient,
    fx: LeaveFixture,
    from_date: date,
    to_date: date | None = None,
    *,
    leave_type: str = "FULL_DAY",
    half_day_session: str | None = None,
    reason: str = "Family function",
):
    data = {
        "leave_type": leave_type,
        "from_date": from_date.isoformat(),
        "to_date": (to_date or from_date).isoformat(),
        "reason": reason,
    }
    if half_day_session:
        data["half_day_session"] = half_day_session
    return client.post("/api/v1/leaves", headers=auth_header(fx.learner_token), data=data)


def test_leave_before_effective_assignment_start_is_rejected(db_session: Session, client: TestClient):
    monday = next_weekday(date.today(), 0)
    fx = build_fixture(
        db_session,
        client,
        code="BND1",
        learner_start=monday,
        batch_start=monday - timedelta(days=30),
    )

    res = apply_leave(client, fx, monday - timedelta(days=7))
    assert res.status_code == 400, res.text
    assert "effective batch assignment date" in res.json()["detail"]


def test_leave_after_batch_end_is_rejected(db_session: Session, client: TestClient):
    monday = next_weekday(date.today(), 0)
    fx = build_fixture(
        db_session,
        client,
        code="BND2",
        batch_start=monday - timedelta(days=30),
        batch_end=monday + timedelta(days=20),
    )

    res = apply_leave(client, fx, monday, monday + timedelta(days=21))
    assert res.status_code == 400, res.text
    assert "cannot end after" in res.json()["detail"].lower()


def test_leave_after_assignment_end_is_rejected(db_session: Session, client: TestClient):
    monday = next_weekday(date.today(), 0)
    fx = build_fixture(
        db_session,
        client,
        code="BND3",
        learner_end=monday + timedelta(days=3),
    )

    res = apply_leave(client, fx, monday, monday + timedelta(days=10))
    assert res.status_code == 400, res.text
    assert "cannot end after" in res.json()["detail"].lower()


def test_half_day_leave_on_weekly_off_is_rejected(db_session: Session, client: TestClient):
    saturday = next_weekday(date.today(), 5)
    fx = build_fixture(db_session, client, code="BND4")

    res = apply_leave(client, fx, saturday, leave_type="HALF_DAY", half_day_session="FIRST_HALF")
    assert res.status_code == 400, res.text
    assert "not a working day" in res.json()["detail"].lower()


def test_full_day_leave_counts_only_working_days_within_window(db_session: Session, client: TestClient):
    friday = next_weekday(date.today(), 4)
    monday_after = friday + timedelta(days=3)
    fx = build_fixture(db_session, client, code="BND5")

    res = apply_leave(client, fx, friday, monday_after)
    assert res.status_code == 201, res.text
    # Friday + Monday are working days; the weekend in between is not counted.
    assert res.json()["working_days_count"] == 2


def test_approval_blocked_when_assignment_no_longer_covers_the_range(
    db_session: Session, client: TestClient
):
    monday = next_weekday(date.today(), 0)
    fx = build_fixture(db_session, client, code="BND6")

    res = apply_leave(client, fx, monday)
    assert res.status_code == 201, res.text
    leave_id = res.json()["id"]

    # The learner's assignment is ended before the leave date after submission.
    fx.assignment.effective_end_date = monday - timedelta(days=1)
    fx.assignment.status = AssignmentStatus.ENDED
    db_session.commit()

    approval = client.post(
        f"/api/v1/leaves/{leave_id}/approve",
        headers=auth_header(fx.admin_token),
        json={"remarks": "ok"},
    )
    assert approval.status_code == 400, approval.text
    assert "no longer fit within the learner's effective batch assignment" in approval.json()["detail"]
