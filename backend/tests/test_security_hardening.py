"""P0 security-hardening regression tests.

Covers: malformed Argon2 hashes, trusted-proxy client IP extraction, refresh/logout
rate limits, password-reset OTP controls, and Origin/CSRF validation.
"""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session
from starlette.requests import Request

import app.api.deps as deps_module
import app.services.auth_service as auth_service_module
from app.api.deps import get_client_ip
from app.core.config import get_settings
from app.core.security import hash_password, hash_token, verify_password
from app.models.user import PasswordResetToken, SecurityAuditLog, User
from app.services.auth_service import (
    create_password_reset_otp,
    reset_password_with_otp,
)
from tests.conftest import login_as

ADMIN_EMAIL = "admin@calibo.ai"
ADMIN_PASSWORD = "ChangeMe@123!"
NEW_PASSWORD = "NewSecure@1234"


# ---------------------------------------------------------------------------
# 1. Password verification handles malformed / invalid hashes safely
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "bad_hash",
    [
        "",
        "not-an-argon2-hash",
        "$argon2id$v=19$m=65536,t=3,p=4$notbase64",
        "$2b$12$invalidbcrypthashvalue",
        "$argon2i$v=19$m=16,t=2,p=1$c2FsdA$bad",
        None,
    ],
)
def test_verify_password_handles_malformed_hashes_safely(bad_hash):
    assert verify_password("Password@123", bad_hash) is False


def test_verify_password_still_accepts_valid_hashes():
    hashed = hash_password("Password@123")

    assert verify_password("Password@123", hashed) is True
    assert verify_password("Wrong@123", hashed) is False


def test_login_with_corrupt_password_hash_returns_401(
    client: TestClient, db_session: Session
):
    admin = db_session.scalar(select(User).where(User.email == ADMIN_EMAIL))
    assert admin is not None
    admin.password_hash = "corrupt-not-an-argon2-hash"
    db_session.commit()

    res = client.post(
        "/api/v1/auth/login",
        json={"identifier": ADMIN_EMAIL, "password": ADMIN_PASSWORD},
    )

    assert res.status_code == 401
    assert "detail" in res.json()


# ---------------------------------------------------------------------------
# 2. Client IP extraction only trusts forwarded headers from trusted proxies
# ---------------------------------------------------------------------------

class _SettingsStub:
    def __init__(self, trusted_proxies: str) -> None:
        self.TRUSTED_PROXIES = trusted_proxies


def _configure_trusted_proxies(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    monkeypatch.setattr(
        deps_module,
        "get_settings",
        lambda: _SettingsStub(raw),
    )


def _make_request(
    client_host: str | None, headers: dict[str, str] | None = None
) -> Request:
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/auth/refresh",
        "headers": [
            (key.lower().encode("latin-1"), value.encode("latin-1"))
            for key, value in (headers or {}).items()
        ],
        "client": (client_host, 12345) if client_host is not None else None,
        "scheme": "http",
        "server": ("testserver", 80),
        "query_string": b"",
        "root_path": "",
    }
    return Request(scope)


def test_forwarded_header_ignored_when_no_trusted_proxies(
    monkeypatch: pytest.MonkeyPatch,
):
    _configure_trusted_proxies(monkeypatch, "")
    request = _make_request(
        "203.0.113.10",
        {"x-forwarded-for": "198.51.100.1", "x-real-ip": "198.51.100.2"},
    )

    assert get_client_ip(request) == "203.0.113.10"


def test_forwarded_header_ignored_when_direct_peer_is_not_trusted(
    monkeypatch: pytest.MonkeyPatch,
):
    _configure_trusted_proxies(monkeypatch, "10.0.0.0/8")
    request = _make_request("203.0.113.10", {"x-forwarded-for": "198.51.100.1"})

    assert get_client_ip(request) == "203.0.113.10"


def test_forwarded_header_honored_from_trusted_proxy(
    monkeypatch: pytest.MonkeyPatch,
):
    _configure_trusted_proxies(monkeypatch, "10.0.0.0/8")
    request = _make_request("10.0.0.5", {"x-forwarded-for": "198.51.100.20"})

    assert get_client_ip(request) == "198.51.100.20"


def test_forwarded_chain_uses_rightmost_untrusted_address(
    monkeypatch: pytest.MonkeyPatch,
):
    _configure_trusted_proxies(monkeypatch, "10.0.0.0/8, 192.168.0.0/16")
    # Attacker-prepended 1.2.3.4 must be ignored; the proxy-appended client
    # address is the rightmost untrusted entry.
    request = _make_request(
        "10.0.0.5",
        {"x-forwarded-for": "1.2.3.4, 198.51.100.30, 192.168.1.9"},
    )

    assert get_client_ip(request) == "198.51.100.30"


def test_malformed_forwarded_chain_fails_closed_to_direct_peer(
    monkeypatch: pytest.MonkeyPatch,
):
    _configure_trusted_proxies(monkeypatch, "10.0.0.0/8")
    request = _make_request("10.0.0.5", {"x-forwarded-for": "not-an-ip"})

    assert get_client_ip(request) == "10.0.0.5"


def test_invalid_trusted_proxy_configuration_trusts_nothing(
    monkeypatch: pytest.MonkeyPatch,
):
    _configure_trusted_proxies(monkeypatch, "not-a-cidr, 999.999.999.999")
    request = _make_request("203.0.113.10", {"x-forwarded-for": "198.51.100.1"})

    assert get_client_ip(request) == "203.0.113.10"


def test_x_real_ip_used_only_from_trusted_proxy(
    monkeypatch: pytest.MonkeyPatch,
):
    _configure_trusted_proxies(monkeypatch, "10.0.0.0/8")
    trusted = _make_request("10.0.0.5", {"x-real-ip": "198.51.100.44"})
    untrusted = _make_request("203.0.113.10", {"x-real-ip": "198.51.100.44"})

    assert get_client_ip(trusted) == "198.51.100.44"
    assert get_client_ip(untrusted) == "203.0.113.10"


def test_login_audit_ignores_spoofed_forwarded_header(
    client: TestClient, db_session: Session
):
    res = client.post(
        "/api/v1/auth/login",
        headers={"x-forwarded-for": "198.51.100.99"},
        json={"identifier": ADMIN_EMAIL, "password": ADMIN_PASSWORD},
    )
    assert res.status_code == 200

    log = db_session.scalar(
        select(SecurityAuditLog)
        .where(SecurityAuditLog.event_type == "LOGIN_SUCCESS")
        .order_by(SecurityAuditLog.id.desc())
    )
    assert log is not None
    assert log.ip_address
    assert log.ip_address != "198.51.100.99"


# ---------------------------------------------------------------------------
# 3. Refresh and logout rate limiting
# ---------------------------------------------------------------------------

def test_refresh_endpoint_is_rate_limited(client: TestClient):
    for _ in range(20):
        res = client.post("/api/v1/auth/refresh")
        assert res.status_code == 401

    limited = client.post("/api/v1/auth/refresh")
    assert limited.status_code == 429


def test_logout_endpoint_is_rate_limited(client: TestClient):
    for _ in range(20):
        res = client.post("/api/v1/auth/logout")
        assert res.status_code == 200

    limited = client.post("/api/v1/auth/logout")
    assert limited.status_code == 429


# ---------------------------------------------------------------------------
# 4. Password reset OTP: single active token, per-token and account limits
# ---------------------------------------------------------------------------

def _active_reset_tokens(db_session: Session, user_id: int) -> list[PasswordResetToken]:
    return list(
        db_session.scalars(
            select(PasswordResetToken).where(
                PasswordResetToken.user_id == user_id,
                PasswordResetToken.used_at.is_(None),
            )
        ).all()
    )


def test_only_one_otp_can_be_active_and_old_otp_is_invalidated(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
):
    otps = iter(["111111", "222222", "333333"])
    monkeypatch.setattr(
        auth_service_module, "generate_otp", lambda length=6: next(otps)
    )

    user, otp1 = create_password_reset_otp(db_session, ADMIN_EMAIL)
    assert user is not None and otp1 == "111111"
    user2, otp2 = create_password_reset_otp(db_session, ADMIN_EMAIL)
    assert user2 is not None and otp2 == "222222"

    active = _active_reset_tokens(db_session, user.id)
    assert len(active) == 1
    all_tokens = db_session.scalars(
        select(PasswordResetToken).where(PasswordResetToken.user_id == user.id)
    ).all()
    assert len(all_tokens) == 2
    assert sum(1 for t in all_tokens if t.used_at is not None) == 1

    with pytest.raises(HTTPException) as exc:
        reset_password_with_otp(db_session, ADMIN_EMAIL, otp1, NEW_PASSWORD)
    assert exc.value.status_code == 400

    # The newest OTP still works.
    reset_password_with_otp(db_session, ADMIN_EMAIL, otp2, NEW_PASSWORD)
    db_session.refresh(user)
    assert verify_password(NEW_PASSWORD, user.password_hash) is True


class _RecordingSession:
    """Delegating Session wrapper that records statements passed to scalar()."""

    def __init__(self, session: Session) -> None:
        self._session = session
        self.scalar_statements = []

    def scalar(self, statement, *args, **kwargs):
        self.scalar_statements.append(statement)
        return self._session.scalar(statement, *args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._session, name)


def test_reset_password_locks_user_before_otp_token_postgresql(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(
        auth_service_module, "generate_otp", lambda length=6: "123456"
    )
    user, otp = create_password_reset_otp(db_session, ADMIN_EMAIL)
    assert user is not None and otp == "123456"

    recorder = _RecordingSession(db_session)
    reset_password_with_otp(recorder, ADMIN_EMAIL, otp, NEW_PASSWORD)

    # SQLite ignores FOR UPDATE, so compile the captured statements with the
    # PostgreSQL dialect to assert lock order and lock clauses.
    assert len(recorder.scalar_statements) == 2
    compiled = [
        str(statement.compile(dialect=postgresql.dialect()))
        for statement in recorder.scalar_statements
    ]
    assert "FROM users" in compiled[0]
    assert "FOR UPDATE" in compiled[0]
    assert "FROM password_reset_tokens" in compiled[1]
    assert "FOR UPDATE" in compiled[1]

    db_session.refresh(user)
    assert verify_password(NEW_PASSWORD, user.password_hash) is True


def test_successful_reset_invalidates_all_legacy_active_otps(
    db_session: Session,
):
    user = db_session.scalar(select(User).where(User.email == ADMIN_EMAIL))
    assert user is not None
    now = datetime.now(timezone.utc)
    legacy_old = PasswordResetToken(
        user_id=user.id,
        token_hash=hash_token("111111"),
        expires_at=now + timedelta(minutes=15),
        created_at=now - timedelta(minutes=2),
    )
    legacy_new = PasswordResetToken(
        user_id=user.id,
        token_hash=hash_token("222222"),
        expires_at=now + timedelta(minutes=15),
        created_at=now - timedelta(minutes=1),
    )
    db_session.add_all([legacy_old, legacy_new])
    db_session.commit()
    assert len(_active_reset_tokens(db_session, user.id)) == 2

    # The newest active token performs a successful reset.
    reset_password_with_otp(db_session, ADMIN_EMAIL, "222222", NEW_PASSWORD)
    db_session.refresh(user)
    assert verify_password(NEW_PASSWORD, user.password_hash) is True

    # Every legacy unused token for the user is invalidated in the same reset.
    assert _active_reset_tokens(db_session, user.id) == []
    all_tokens = db_session.scalars(
        select(PasswordResetToken).where(PasswordResetToken.user_id == user.id)
    ).all()
    assert len(all_tokens) == 2
    assert all(token.used_at is not None for token in all_tokens)

    # The older legacy OTP can no longer be replayed.
    with pytest.raises(HTTPException) as exc:
        reset_password_with_otp(db_session, ADMIN_EMAIL, "111111", "AnotherPass@1234")
    assert exc.value.status_code == 400


def test_otp_request_is_throttled_per_account(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
):
    otps = iter(["111111", "222222", "333333", "444444"])
    monkeypatch.setattr(
        auth_service_module, "generate_otp", lambda length=6: next(otps)
    )

    for expected in ("111111", "222222", "333333"):
        user, otp = create_password_reset_otp(db_session, ADMIN_EMAIL)
        assert user is not None
        assert otp == expected

    throttled_user, throttled_otp = create_password_reset_otp(db_session, ADMIN_EMAIL)
    assert throttled_user is None
    assert throttled_otp is None
    all_tokens = db_session.scalars(select(PasswordResetToken)).all()
    assert len(all_tokens) == 3


def test_otp_per_token_attempt_limit_invalidates_token(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(
        auth_service_module, "generate_otp", lambda length=6: "123456"
    )
    user, otp = create_password_reset_otp(db_session, ADMIN_EMAIL)
    assert user is not None and otp == "123456"
    token = _active_reset_tokens(db_session, user.id)[0]

    for _ in range(5):
        with pytest.raises(HTTPException) as exc:
            reset_password_with_otp(db_session, ADMIN_EMAIL, "000000", NEW_PASSWORD)
        assert exc.value.status_code == 400

    # Sixth attempt exceeds the per-token limit and invalidates the token.
    with pytest.raises(HTTPException) as exc:
        reset_password_with_otp(db_session, ADMIN_EMAIL, "000000", NEW_PASSWORD)
    assert exc.value.status_code == 429

    db_session.refresh(token)
    assert token.used_at is not None

    # Even the correct OTP can no longer be used after the token is burned.
    with pytest.raises(HTTPException) as exc:
        reset_password_with_otp(db_session, ADMIN_EMAIL, otp, NEW_PASSWORD)
    assert exc.value.status_code == 400


def test_otp_reset_attempts_are_throttled_per_account(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(
        auth_service_module, "generate_otp", lambda length=6: "123456"
    )
    create_password_reset_otp(db_session, ADMIN_EMAIL)

    for _ in range(10):
        with pytest.raises(HTTPException) as exc:
            reset_password_with_otp(db_session, ADMIN_EMAIL, "000000", NEW_PASSWORD)
        assert exc.value.status_code in (400, 429)

    with pytest.raises(HTTPException) as exc:
        reset_password_with_otp(db_session, ADMIN_EMAIL, "000000", NEW_PASSWORD)
    assert exc.value.status_code == 429
    assert "Too many password reset attempts" in str(exc.value.detail)


# ---------------------------------------------------------------------------
# 5. Origin / CSRF validation for cookie-based refresh and logout
# ---------------------------------------------------------------------------

def _frontend_origin() -> str:
    return get_settings().FRONTEND_ORIGIN.rstrip("/")


def test_refresh_accepts_matching_origin(client: TestClient):
    login_as(client, ADMIN_EMAIL, ADMIN_PASSWORD)

    res = client.post(
        "/api/v1/auth/refresh",
        headers={"Origin": _frontend_origin()},
    )

    assert res.status_code == 200


def test_refresh_accepts_matching_referer_without_origin(client: TestClient):
    login_as(client, ADMIN_EMAIL, ADMIN_PASSWORD)

    res = client.post(
        "/api/v1/auth/refresh",
        headers={"Referer": f"{_frontend_origin()}/dashboard"},
    )

    assert res.status_code == 200


def test_refresh_allows_request_without_origin_headers(client: TestClient):
    login_as(client, ADMIN_EMAIL, ADMIN_PASSWORD)

    res = client.post("/api/v1/auth/refresh")

    assert res.status_code == 200


def test_refresh_rejects_untrusted_origin_without_rotating_session(
    client: TestClient,
):
    login_as(client, ADMIN_EMAIL, ADMIN_PASSWORD)

    rejected = client.post(
        "/api/v1/auth/refresh",
        headers={"Origin": "https://evil.example"},
    )
    assert rejected.status_code == 403

    # The session cookie was not consumed/rotated by the rejected request.
    accepted = client.post(
        "/api/v1/auth/refresh",
        headers={"Origin": _frontend_origin()},
    )
    assert accepted.status_code == 200


@pytest.mark.parametrize("origin", ["null", "https://evil.example", "not-a-url"])
def test_refresh_rejects_invalid_or_foreign_origins(client: TestClient, origin: str):
    login_as(client, ADMIN_EMAIL, ADMIN_PASSWORD)

    res = client.post("/api/v1/auth/refresh", headers={"Origin": origin})

    assert res.status_code == 403


def test_logout_rejects_untrusted_origin_and_preserves_session(client: TestClient):
    login_as(client, ADMIN_EMAIL, ADMIN_PASSWORD)

    rejected = client.post(
        "/api/v1/auth/logout",
        headers={"Origin": "https://evil.example"},
    )
    assert rejected.status_code == 403

    # Session is still usable after the blocked logout attempt.
    still_valid = client.post(
        "/api/v1/auth/refresh",
        headers={"Origin": _frontend_origin()},
    )
    assert still_valid.status_code == 200

    logout = client.post(
        "/api/v1/auth/logout",
        headers={"Origin": _frontend_origin()},
    )
    assert logout.status_code == 200

    after_logout = client.post(
        "/api/v1/auth/refresh",
        headers={"Origin": _frontend_origin()},
    )
    assert after_logout.status_code == 401
