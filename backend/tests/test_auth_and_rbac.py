from fastapi.testclient import TestClient

from tests.conftest import auth_header, login_as


def test_admin_login_refresh_rotation_and_logout(client: TestClient):
    data = login_as(client, "admin@calibo.ai", "ChangeMe@123!")
    assert data["user"]["role"] == "ADMIN"
    token1 = data["access_token"]

    # Refresh rotates cookie and returns new access token
    r_ref = client.post("/api/v1/auth/refresh")
    assert r_ref.status_code == 200
    token2 = r_ref.json()["access_token"]
    assert token2

    # Logout revokes session
    r_out = client.post("/api/v1/auth/logout", headers=auth_header(token2))
    assert r_out.status_code == 200

    # Refresh after logout fails
    r_ref2 = client.post("/api/v1/auth/refresh")
    assert r_ref2.status_code == 401


def test_account_lockout_after_5_failed_attempts(client: TestClient):
    for _ in range(5):
        res = client.post(
            "/api/v1/auth/login",
            json={"identifier": "admin@calibo.ai", "password": "WrongPassword1!"},
        )
        assert res.status_code == 401

    # Even valid password is blocked during 15-minute lockout
    res_locked = client.post(
        "/api/v1/auth/login",
        json={"identifier": "admin@calibo.ai", "password": "ChangeMe@123!"},
    )
    assert res_locked.status_code == 401


def test_forced_password_change_and_rbac_enforcement(client: TestClient):
    admin_tok = login_as(client, "admin@calibo.ai", "ChangeMe@123!")["access_token"]

    # Create course + batch
    c_res = client.post(
        "/api/v1/admin/courses",
        headers=auth_header(admin_tok),
        json={"course_code": "AI101", "course_name": "AI Engineering"},
    )
    assert c_res.status_code == 201
    course_id = c_res.json()["id"]

    b_res = client.post(
        "/api/v1/admin/batches",
        headers=auth_header(admin_tok),
        json={
            "batch_name": "AI Academy Batch-1",
            "course_id": course_id,
            "start_date": "2026-01-01",
            "end_date": "2026-12-31",
        },
    )
    assert b_res.status_code == 201
    batch_id = b_res.json()["id"]

    # Create trainer
    t_res = client.post(
        "/api/v1/admin/trainers",
        headers=auth_header(admin_tok),
        json={
            "full_name": "Trainer One",
            "email": "trainer1@calibo.ai",
            "username": "trainer1",
            "mobile_number": "9999999999",
            "temporary_password": "TempPass@123",
            "batch_ids": [batch_id],
        },
    )
    assert t_res.status_code == 201

    t_login = login_as(client, "trainer1", "TempPass@123")
    assert t_login["user"]["must_change_password"] is True
    t_tok = t_login["access_token"]

    # Trainer cannot access Admin endpoints
    r_forbidden = client.get("/api/v1/admin/courses", headers=auth_header(t_tok))
    assert r_forbidden.status_code == 403

    # Trainer changes password (cannot reuse current password)
    r_reuse = client.post(
        "/api/v1/auth/change-password",
        headers=auth_header(t_tok),
        json={"current_password": "TempPass@123", "new_password": "TempPass@123"},
    )
    assert r_reuse.status_code == 400

    r_ok = client.post(
        "/api/v1/auth/change-password",
        headers=auth_header(t_tok),
        json={"current_password": "TempPass@123", "new_password": "NewPass@1234"},
    )
    assert r_ok.status_code == 200
    t_login2 = login_as(client, "trainer1", "NewPass@1234")
    assert t_login2["user"]["must_change_password"] is False
