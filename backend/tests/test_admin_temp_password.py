"""One-time temporary-password delivery for Admin provisioning and resets.

Covers the P0.3 requirements:
* the generated temporary password is returned exactly once (provisioning + reset),
* only the Argon2id hash is stored, never plaintext,
* existing refresh sessions are revoked on reset and forced password change stays on,
* non-Admin roles cannot provision or reset accounts,
* list/profile/audit responses never expose the temporary password.
"""

from datetime import date, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import validate_password_complexity, verify_password
from app.models.academy import Batch, Course
from app.models.enums import BatchStatus
from app.models.notification import EmailDeliveryLog, Notification
from app.models.user import RefreshToken, SecurityAuditLog, User
from tests.conftest import auth_header, login_as

ADMIN_CREDENTIALS = ("admin@calibo.ai", "ChangeMe@123!")


def _admin_token(client: TestClient) -> str:
    return login_as(client, *ADMIN_CREDENTIALS)["access_token"]


def _seed_academy(db: Session) -> dict:
    today = date.today()
    course = Course(course_code="TMP101", course_name="Temp Password Course", is_active=True)
    db.add(course)
    db.flush()
    batch = Batch(
        batch_code="B-TMP-1",
        batch_name="Temp Password Batch",
        course_id=course.id,
        start_date=today - timedelta(days=10),
        end_date=today + timedelta(days=30),
        status=BatchStatus.ACTIVE,
    )
    db.add(batch)
    db.commit()
    return {"course_id": course.id, "batch_id": batch.id}


def _create_trainer(
    client: TestClient, admin_token: str, batch_id: int, username: str, **extra
) -> dict:
    payload = {
        "full_name": "Temp Trainer",
        "email": f"{username}@calibo.ai",
        "username": username,
        "mobile_number": "9990001111",
        "batch_ids": [batch_id],
    }
    payload.update(extra)
    res = client.post("/api/v1/admin/trainers", headers=auth_header(admin_token), json=payload)
    assert res.status_code == 201, res.text
    return res.json()


def _create_learner(
    client: TestClient, admin_token: str, batch_id: int, username: str, **extra
) -> dict:
    payload = {
        "full_name": "Temp Learner",
        "email": f"{username}@calibo.ai",
        "username": username,
        "mobile_number": "9990002222",
        "joining_date": date.today().isoformat(),
        "batch_id": batch_id,
    }
    payload.update(extra)
    res = client.post("/api/v1/admin/learners", headers=auth_header(admin_token), json=payload)
    assert res.status_code == 201, res.text
    return res.json()


def _user_by_username(db: Session, username: str) -> User:
    user = db.scalar(select(User).where(User.username == username))
    assert user is not None
    return user


def _assert_only_hash_stored(db: Session, user: User, plaintext: str) -> None:
    db.refresh(user)
    assert user.password_hash.startswith("$argon2id$"), "password must be stored as Argon2id"
    assert plaintext != user.password_hash
    assert plaintext not in user.password_hash
    assert verify_password(plaintext, user.password_hash) is True
    for column in User.__table__.columns:
        value = getattr(user, column.name)
        assert plaintext != value, f"plaintext password leaked into users.{column.name}"


def _assert_no_password_leak(db: Session, plaintext: str) -> None:
    """No notification, email log or audit record may contain the plaintext."""
    for notification in db.scalars(select(Notification)).all():
        assert plaintext not in notification.title
        assert plaintext not in notification.message
    for log in db.scalars(select(EmailDeliveryLog)).all():
        assert plaintext not in (log.body_text or "")
        assert plaintext not in (log.subject or "")
    for audit in db.scalars(select(SecurityAuditLog)).all():
        assert plaintext not in str(audit.event_type)
        assert plaintext not in str(audit.details)


def test_trainer_provisioning_returns_generated_password_exactly_once(
    db_session: Session, client: TestClient
):
    ctx = _seed_academy(db_session)
    admin_token = _admin_token(client)

    body = _create_trainer(client, admin_token, ctx["batch_id"], "temp_trn_gen")

    assert "temporary_password" in body
    password = body["temporary_password"]
    assert isinstance(password, str) and len(password) >= 8
    assert validate_password_complexity(password) == []
    assert body["username"] == "temp_trn_gen"
    assert body["is_active"] is True

    user = _user_by_username(db_session, "temp_trn_gen")
    assert user.must_change_password is True
    _assert_only_hash_stored(db_session, user, password)
    _assert_no_password_leak(db_session, password)

    # The list endpoint is a different response model and must not echo it back.
    listed = client.get("/api/v1/admin/trainers", headers=auth_header(admin_token))
    assert listed.status_code == 200
    for item in listed.json():
        assert "temporary_password" not in item
        assert "password_hash" not in item
    assert password not in listed.text

    # Neither does the authenticated profile of the newly provisioned user.
    trainer_token = login_as(client, "temp_trn_gen", password)["access_token"]
    me = client.get("/api/v1/auth/me", headers=auth_header(trainer_token))
    assert me.status_code == 200
    assert "temporary_password" not in me.json()
    assert "password_hash" not in me.json()
    assert password not in me.text


def test_learner_provisioning_returns_admin_supplied_password_once(
    db_session: Session, client: TestClient
):
    ctx = _seed_academy(db_session)
    admin_token = _admin_token(client)
    supplied = "Learner@Temp1"

    body = _create_learner(
        client, admin_token, ctx["batch_id"], "temp_lrn_gen", temporary_password=supplied
    )

    assert body["temporary_password"] == supplied
    user = _user_by_username(db_session, "temp_lrn_gen")
    assert user.must_change_password is True
    _assert_only_hash_stored(db_session, user, supplied)
    _assert_no_password_leak(db_session, supplied)

    listed = client.get("/api/v1/admin/learners", headers=auth_header(admin_token))
    assert listed.status_code == 200
    for item in listed.json():
        assert "temporary_password" not in item
        assert "password_hash" not in item
    assert supplied not in listed.text


def test_admin_trainer_reset_returns_password_once_revokes_sessions_and_forces_change(
    db_session: Session, client: TestClient
):
    ctx = _seed_academy(db_session)
    admin_token = _admin_token(client)
    original = "Original@Temp1"
    new_password = "ResetTrainer@Temp1"

    trainer = _create_trainer(
        client, admin_token, ctx["batch_id"], "temp_trn_reset", temporary_password=original
    )
    user = _user_by_username(db_session, "temp_trn_reset")

    # Simulate a user who already completed the forced change, with a live session.
    user.must_change_password = False
    db_session.commit()
    login_as(client, "temp_trn_reset", original)
    db_session.expire_all()
    assert db_session.scalar(
        select(RefreshToken).where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
    )

    res = client.post(
        f"/api/v1/admin/trainers/{trainer['id']}/reset-password",
        headers=auth_header(admin_token),
        json={"temporary_password": new_password},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["temporary_password"] == new_password
    assert "must change password" in body["message"].lower()

    db_session.expire_all()
    refreshed = db_session.get(User, user.id)
    assert refreshed.must_change_password is True
    assert refreshed.failed_login_attempts == 0
    assert refreshed.locked_until is None
    _assert_only_hash_stored(db_session, refreshed, new_password)
    assert verify_password(original, refreshed.password_hash) is False

    sessions = db_session.scalars(
        select(RefreshToken).where(RefreshToken.user_id == user.id)
    ).all()
    assert sessions, "the pre-reset session should be recorded"
    assert all(token.revoked_at is not None for token in sessions)

    old_login = client.post(
        "/api/v1/auth/login", json={"identifier": "temp_trn_reset", "password": original}
    )
    assert old_login.status_code == 401

    new_login = login_as(client, "temp_trn_reset", new_password)
    assert new_login["user"]["must_change_password"] is True
    _assert_no_password_leak(db_session, new_password)

    audit = db_session.scalars(
        select(SecurityAuditLog).where(SecurityAuditLog.event_type == "ADMIN_PASSWORD_RESET")
    ).all()
    assert audit, "reset must be audited"
    assert all(new_password not in str(entry.details) for entry in audit)


def test_admin_learner_reset_returns_password_once_and_forces_change(
    db_session: Session, client: TestClient
):
    ctx = _seed_academy(db_session)
    admin_token = _admin_token(client)
    original = "Original@Temp2"
    new_password = "ResetLearner@Temp1"

    learner = _create_learner(
        client, admin_token, ctx["batch_id"], "temp_lrn_reset", temporary_password=original
    )
    user = _user_by_username(db_session, "temp_lrn_reset")
    user.must_change_password = False
    db_session.commit()
    login_as(client, "temp_lrn_reset", original)

    res = client.post(
        f"/api/v1/admin/learners/{learner['id']}/reset-password",
        headers=auth_header(admin_token),
        json={"temporary_password": new_password},
    )
    assert res.status_code == 200, res.text
    assert res.json()["temporary_password"] == new_password

    db_session.expire_all()
    refreshed = db_session.get(User, user.id)
    assert refreshed.must_change_password is True
    _assert_only_hash_stored(db_session, refreshed, new_password)
    sessions = db_session.scalars(
        select(RefreshToken).where(RefreshToken.user_id == user.id)
    ).all()
    assert sessions and all(token.revoked_at is not None for token in sessions)

    assert login_as(client, "temp_lrn_reset", new_password)["user"]["must_change_password"] is True


def test_non_admin_roles_cannot_provision_or_reset(db_session: Session, client: TestClient):
    ctx = _seed_academy(db_session)
    admin_token = _admin_token(client)
    trainer = _create_trainer(client, admin_token, ctx["batch_id"], "temp_trn_rbac")
    learner = _create_learner(
        client, admin_token, ctx["batch_id"], "temp_lrn_rbac", temporary_password="Rbactest@Temp1"
    )
    trainer_token = login_as(client, "temp_trn_rbac", trainer["temporary_password"])["access_token"]
    learner_token = login_as(client, "temp_lrn_rbac", "Rbactest@Temp1")["access_token"]

    trainer_payload = {
        "full_name": "Not Allowed",
        "email": "nope@calibo.ai",
        "username": "nope",
        "mobile_number": "9990003333",
        "batch_ids": [ctx["batch_id"]],
    }
    learner_payload = {
        "full_name": "Not Allowed",
        "email": "nope2@calibo.ai",
        "username": "nope2",
        "mobile_number": "9990004444",
        "joining_date": date.today().isoformat(),
        "batch_id": ctx["batch_id"],
    }
    reset_payload = {"temporary_password": "ShouldNotWork@1"}

    for token in (trainer_token, learner_token):
        headers = auth_header(token)
        assert client.post("/api/v1/admin/trainers", headers=headers, json=trainer_payload).status_code == 403
        assert client.post("/api/v1/admin/learners", headers=headers, json=learner_payload).status_code == 403
        assert (
            client.post(
                f"/api/v1/admin/trainers/{trainer['id']}/reset-password",
                headers=headers,
                json=reset_payload,
            ).status_code
            == 403
        )
        assert (
            client.post(
                f"/api/v1/admin/learners/{learner['id']}/reset-password",
                headers=headers,
                json=reset_payload,
            ).status_code
            == 403
        )

    for method_path, payload in (
        ("/api/v1/admin/trainers", trainer_payload),
        ("/api/v1/admin/learners", learner_payload),
    ):
        assert client.post(method_path, json=payload).status_code == 401

    # The rejected attempts must not have created accounts or changed the password.
    db_session.expire_all()
    assert db_session.scalar(select(User).where(User.username == "nope")) is None
    assert db_session.scalar(select(User).where(User.username == "nope2")) is None
    assert verify_password("Rbactest@Temp1", _user_by_username(db_session, "temp_lrn_rbac").password_hash)
