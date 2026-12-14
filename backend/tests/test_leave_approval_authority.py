"""Leave approval authority: ADMIN_ONLY default vs configurable TRAINER_ENABLED.

Covers the finalized business decision that leave approval is configurable between
``ADMIN_ONLY`` and ``TRAINER_ENABLED``, that ``ADMIN_ONLY`` is the seeded default,
and that Admin always retains approval authority.
"""

from datetime import date, timedelta

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.models.academy import Batch, Course, Learner, LearnerBatch, Trainer, TrainerBatch
from app.models.enums import AssignmentStatus, BatchStatus, UserRole
from app.models.user import User
from tests.conftest import auth_header, login_as

ADMIN_CREDENTIALS = ("admin@calibo.ai", "ChangeMe@123!")
TRAINER_CREDENTIALS = ("tr_auth", "Trainer@123!")
LEARNER_CREDENTIALS = ("l_auth", "Learner@123!")

TRAINER_ENABLED_SETTINGS = {
    "leave_approval_authority": "TRAINER_ENABLED",
    "past_leave_max_days": 7,
    "trainer_correction_days": 3,
    "default_weekly_offs": [5, 6],
    "pending_leave_reminder_hours": 48,
    "email_notification_preferences": {
        "ACCOUNT_CREATED": True,
        "LEAVE_SUBMITTED": True,
        "LEAVE_DECISION": True,
        "LEAVE_REVOKED": True,
        "ATTENDANCE_CORRECTED": True,
        "BATCH_TRANSFER": True,
        "HOLIDAY_UPDATED": True,
        "PENDING_LEAVE_REMINDER": True,
        "PASSWORD_RESET": True,
    },
}

ADMIN_ONLY_DENIAL = "Leave approval is currently restricted to Administrators."


def _latest_working_day() -> date:
    day = date.today()
    while day.weekday() in {5, 6}:
        day -= timedelta(days=1)
    return day


def _seed_academy(db: Session) -> dict:
    leave_date = _latest_working_day()

    course = Course(course_code="AUTH101", course_name="Authority Course", is_active=True)
    db.add(course)
    db.flush()

    batch = Batch(
        batch_code="B-AUTH-1",
        batch_name="Authority Batch",
        course_id=course.id,
        start_date=leave_date - timedelta(days=30),
        end_date=leave_date + timedelta(days=30),
        status=BatchStatus.ACTIVE,
    )
    db.add(batch)
    db.flush()

    trainer_user = User(
        email="tr_auth@calibo.ai",
        username=TRAINER_CREDENTIALS[0],
        password_hash=hash_password(TRAINER_CREDENTIALS[1]),
        role=UserRole.TRAINER,
        is_active=True,
        must_change_password=False,
    )
    learner_user = User(
        email="l_auth@calibo.ai",
        username=LEARNER_CREDENTIALS[0],
        password_hash=hash_password(LEARNER_CREDENTIALS[1]),
        role=UserRole.LEARNER,
        is_active=True,
        must_change_password=False,
    )
    db.add_all([trainer_user, learner_user])
    db.flush()

    trainer = Trainer(
        user_id=trainer_user.id,
        trainer_code="TRN-AUTH",
        full_name="Authority Trainer",
        mobile_number="9000000001",
    )
    learner = Learner(
        user_id=learner_user.id,
        learner_code="LRN-AUTH",
        full_name="Authority Learner",
        mobile_number="9000000002",
        joining_date=leave_date - timedelta(days=30),
    )
    db.add_all([trainer, learner])
    db.flush()

    db.add(TrainerBatch(trainer_id=trainer.id, batch_id=batch.id, is_active=True))
    db.add(
        LearnerBatch(
            learner_id=learner.id,
            batch_id=batch.id,
            course_id=course.id,
            effective_start_date=leave_date - timedelta(days=30),
            status=AssignmentStatus.ACTIVE,
        )
    )
    db.commit()
    return {"leave_date": leave_date}


def _tokens(client: TestClient) -> dict[str, str]:
    return {
        "admin": login_as(client, *ADMIN_CREDENTIALS)["access_token"],
        "trainer": login_as(client, *TRAINER_CREDENTIALS)["access_token"],
        "learner": login_as(client, *LEARNER_CREDENTIALS)["access_token"],
    }


def _apply_full_day_leave(client: TestClient, learner_token: str, leave_date: date) -> int:
    res = client.post(
        "/api/v1/leaves",
        headers=auth_header(learner_token),
        data={
            "leave_type": "FULL_DAY",
            "from_date": leave_date.isoformat(),
            "to_date": leave_date.isoformat(),
            "reason": "Medical appointment",
        },
    )
    assert res.status_code == 201, res.text
    return res.json()["id"]


def test_admin_only_blocks_trainer_approval_and_admin_retains_authority(
    db_session: Session, client: TestClient
):
    ctx = _seed_academy(db_session)
    tok = _tokens(client)

    settings = client.get("/api/v1/admin/settings", headers=auth_header(tok["admin"]))
    assert settings.status_code == 200, settings.text
    assert settings.json()["leave_approval_authority"] == "ADMIN_ONLY"

    leave_id = _apply_full_day_leave(client, tok["learner"], ctx["leave_date"])

    denied = client.post(
        f"/api/v1/leaves/{leave_id}/approve",
        headers=auth_header(tok["trainer"]),
        json={"remarks": "Trainer approval"},
    )
    assert denied.status_code == 403, denied.text
    assert denied.json()["detail"] == ADMIN_ONLY_DENIAL

    denied_reject = client.post(
        f"/api/v1/leaves/{leave_id}/reject",
        headers=auth_header(tok["trainer"]),
        json={"remarks": "Trainer rejection"},
    )
    assert denied_reject.status_code == 403, denied_reject.text

    after_denial = client.get(f"/api/v1/leaves/{leave_id}", headers=auth_header(tok["admin"]))
    assert after_denial.status_code == 200, after_denial.text
    assert after_denial.json()["status"] == "PENDING"

    unchanged = client.get("/api/v1/admin/settings", headers=auth_header(tok["admin"]))
    assert unchanged.json()["leave_approval_authority"] == "ADMIN_ONLY"

    approved = client.post(
        f"/api/v1/leaves/{leave_id}/approve",
        headers=auth_header(tok["admin"]),
        json={"remarks": "Approved by Admin"},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "APPROVED"


def test_trainer_enabled_authority_still_allows_trainer_approval(
    db_session: Session, client: TestClient
):
    ctx = _seed_academy(db_session)
    tok = _tokens(client)

    enable = client.put(
        "/api/v1/admin/settings",
        headers=auth_header(tok["admin"]),
        json=TRAINER_ENABLED_SETTINGS,
    )
    assert enable.status_code == 200, enable.text
    assert enable.json()["leave_approval_authority"] == "TRAINER_ENABLED"

    leave_id = _apply_full_day_leave(client, tok["learner"], ctx["leave_date"])

    approved = client.post(
        f"/api/v1/leaves/{leave_id}/approve",
        headers=auth_header(tok["trainer"]),
        json={"remarks": "Approved by Trainer"},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "APPROVED"
