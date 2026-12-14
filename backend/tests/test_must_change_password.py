from datetime import date, timedelta

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.academy import Batch, Course
from app.models.enums import BatchStatus
from tests.conftest import auth_header, login_as

ADMIN_CREDENTIALS = ("admin@calibo.ai", "ChangeMe@123!")
TEMP_PASSWORD = "TempPass@123"
NEW_PASSWORD = "NewSecret@456"


def _admin_token(client: TestClient) -> str:
    return login_as(client, *ADMIN_CREDENTIALS)["access_token"]


def _provision_trainer(client: TestClient, username: str = "tr_forced", email: str = "tr_forced@calibo.ai") -> None:
    res = client.post(
        "/api/v1/admin/trainers",
        headers=auth_header(_admin_token(client)),
        json={
            "full_name": "Forced Trainer",
            "email": email,
            "username": username,
            "mobile_number": "9876500001",
            "temporary_password": TEMP_PASSWORD,
        },
    )
    assert res.status_code == 201, res.text


def _active_batch(db_session: Session) -> Batch:
    course = Course(course_code="FORCED101", course_name="Forced Change", is_active=True)
    db_session.add(course)
    db_session.flush()
    batch = Batch(
        batch_code="B-FORCED-1",
        batch_name="Forced Batch",
        course_id=course.id,
        start_date=date.today() - timedelta(days=5),
        end_date=date.today() + timedelta(days=60),
        status=BatchStatus.ACTIVE,
    )
    db_session.add(batch)
    db_session.commit()
    return batch


def _provision_learner(client: TestClient, batch_id: int, username: str = "lr_forced") -> None:
    res = client.post(
        "/api/v1/admin/learners",
        headers=auth_header(_admin_token(client)),
        json={
            "full_name": "Forced Learner",
            "email": f"{username}@calibo.ai",
            "username": username,
            "mobile_number": "9876500002",
            "joining_date": (date.today() - timedelta(days=5)).isoformat(),
            "batch_id": batch_id,
            "temporary_password": TEMP_PASSWORD,
        },
    )
    assert res.status_code == 201, res.text


def test_provisioned_trainer_blocked_until_password_changed(client: TestClient):
    _provision_trainer(client)

    token = login_as(client, "tr_forced", TEMP_PASSWORD)
    assert token["user"]["must_change_password"] is True
    headers = auth_header(token["access_token"])

    blocked = client.get("/api/v1/attendance/trainer/batches", headers=headers)
    assert blocked.status_code == 403
    assert blocked.json()["detail"] == "PASSWORD_CHANGE_REQUIRED"

    # Admin-only routes are blocked by the same guard (RBAC inherits it).
    assert client.get("/api/v1/admin/courses", headers=headers).status_code == 403

    # Allowlisted routes keep working so the client can recover.
    me = client.get("/api/v1/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["must_change_password"] is True

    changed = client.post(
        "/api/v1/auth/change-password",
        headers=headers,
        json={"current_password": TEMP_PASSWORD, "new_password": NEW_PASSWORD},
    )
    assert changed.status_code == 200, changed.text

    relogin = login_as(client, "tr_forced", NEW_PASSWORD)
    assert relogin["user"]["must_change_password"] is False
    allowed = client.get("/api/v1/attendance/trainer/batches", headers=auth_header(relogin["access_token"]))
    assert allowed.status_code == 200


def test_provisioned_learner_blocked_on_learner_routes(db_session: Session, client: TestClient):
    batch = _active_batch(db_session)
    _provision_learner(client, batch.id)

    token = login_as(client, "lr_forced", TEMP_PASSWORD)
    headers = auth_header(token["access_token"])

    for path in ("/api/v1/leaves", "/api/v1/attendance/my"):
        res = client.get(path, headers=headers)
        assert res.status_code == 403, (path, res.text)
        assert res.json()["detail"] == "PASSWORD_CHANGE_REQUIRED"

    assert client.get("/api/v1/auth/me", headers=headers).status_code == 200


def test_refresh_reports_pending_password_change(client: TestClient):
    _provision_trainer(client, username="tr_refresh", email="tr_refresh@calibo.ai")
    login_as(client, "tr_refresh", TEMP_PASSWORD)

    refreshed = client.post("/api/v1/auth/refresh")
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["user"]["must_change_password"] is True


def test_users_without_temp_password_are_unaffected(client: TestClient):
    token = login_as(client, *ADMIN_CREDENTIALS)
    assert token["user"]["must_change_password"] is False
    assert client.get("/api/v1/admin/courses", headers=auth_header(token["access_token"])).status_code == 200
