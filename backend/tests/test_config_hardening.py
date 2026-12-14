"""P0.6 security-configuration hardening tests.

Deterministic by construction: every test clears the managed environment keys and
builds ``Settings(_env_file=None)`` so a developer's ``backend/.env`` can never
influence the outcome. No test prints, logs or asserts on a secret value.
"""

from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

import app.core.config as config_module
import app.db.seed as seed_module
from app.core.config import (
    ConfigError,
    Settings,
    dev_fallback_secrets_in_use,
    get_settings,
    unwrap_database_password,
    validate_seed_admin_password,
)
from app.core.security import verify_password
from app.models.user import User

REPO_ROOT = Path(__file__).resolve().parents[2]
ENV_EXAMPLE = REPO_ROOT / ".env.example"

# Every variable the hardening logic inspects, cleared before each test.
MANAGED_KEYS = (
    "ENVIRONMENT",
    "DATABASE_URL",
    "POSTGRES_USER",
    "POSTGRES_PASSWORD",
    "POSTGRES_DB",
    "JWT_SECRET_KEY",
    "COOKIE_SECURE",
    "STORAGE_BACKEND",
    "LOCAL_STORAGE_ROOT",
    "S3_ENDPOINT_URL",
    "S3_ACCESS_KEY_ID",
    "S3_SECRET_ACCESS_KEY",
    "S3_BUCKET_NAME",
    "S3_REGION",
    "EMAIL_ENABLED",
    "SMTP_HOST",
    "SMTP_PORT",
    "SMTP_USER",
    "SMTP_PASSWORD",
    "SMTP_FROM_EMAIL",
    "SMTP_USE_TLS",
    "FRONTEND_ORIGIN",
    "SEED_ADMIN_EMAIL",
    "SEED_ADMIN_USERNAME",
    "SEED_ADMIN_PASSWORD",
)

# Distinctive, obviously-fake values used only to prove they are never echoed.
PROD_DB_PASSWORD = "prod-only-db-password-9f3a"
PROD_DB_URL = f"postgresql+psycopg://calibo:{PROD_DB_PASSWORD}@db.internal:5432/calibo_attendance"
PROD_JWT = "prod-only-jwt-signing-secret-0123456789abcdefghij"
PROD_SEED_PASSWORD = "Prod-Only-Seed-Passw0rd!"
PROD_FRONTEND = "https://attendance.calibo.ai"

PROD_ENV = {
    "ENVIRONMENT": "production",
    "DATABASE_URL": PROD_DB_URL,
    "JWT_SECRET_KEY": PROD_JWT,
    "SEED_ADMIN_PASSWORD": PROD_SEED_PASSWORD,
    "COOKIE_SECURE": "true",
    "STORAGE_BACKEND": "local",
    "FRONTEND_ORIGIN": PROD_FRONTEND,
    "EMAIL_ENABLED": "false",
}


def _configure(monkeypatch: pytest.MonkeyPatch, env: dict[str, str]) -> None:
    for key in MANAGED_KEYS:
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)


def _settings(monkeypatch: pytest.MonkeyPatch, env: dict[str, str]) -> Settings:
    _configure(monkeypatch, env)
    return Settings(_env_file=None)


def _prod(monkeypatch: pytest.MonkeyPatch, **overrides: str) -> Settings:
    env = dict(PROD_ENV)
    env.update(overrides)
    return _settings(monkeypatch, env)


def _prod_error(monkeypatch: pytest.MonkeyPatch, **overrides: str) -> tuple[str, str]:
    """Return ``(redacted_message, raw_exception_text)`` for a rejected config."""
    env = dict(PROD_ENV)
    env.update(overrides)
    _configure(monkeypatch, env)
    with pytest.raises(ValidationError) as excinfo:
        Settings(_env_file=None)
    return config_module._format_validation_error(excinfo.value), str(excinfo.value)


# ---------------------------------------------------------------------------
# Development compatibility
# ---------------------------------------------------------------------------

def test_development_constructs_without_any_explicit_secret(monkeypatch):
    settings = _settings(monkeypatch, {"ENVIRONMENT": "development"})

    assert settings.is_production is False
    # The weak seed-password default is gone: nothing is silently provided.
    assert settings.SEED_ADMIN_PASSWORD == ""


def test_documented_development_environment_names_are_accepted(monkeypatch):
    for name in ("development", "dev", "local", "test", "testing", "DEVELOPMENT"):
        settings = _settings(monkeypatch, {"ENVIRONMENT": name})
        assert settings.is_production is False, name


def test_development_keeps_documented_fallbacks(monkeypatch):
    settings = _settings(monkeypatch, {"ENVIRONMENT": "development"})

    assert settings.database_password is not None
    assert settings.JWT_SECRET_KEY
    assert settings.storage_backend == "local"


# ---------------------------------------------------------------------------
# Production: required secrets and fail-closed behaviour
# ---------------------------------------------------------------------------

def test_production_accepts_complete_configuration(monkeypatch):
    settings = _prod(monkeypatch)

    assert settings.is_production is True
    assert settings.EMAIL_ENABLED is False


@pytest.mark.parametrize(
    "environment",
    ["production", "staging", "prod", "Production", "qa"],
)
def test_non_development_environments_fail_closed(monkeypatch, environment):
    message, _ = _prod_error(monkeypatch, ENVIRONMENT=environment, JWT_SECRET_KEY="")

    assert "JWT_SECRET_KEY" in message
    assert f"ENVIRONMENT={environment}" in message


def test_production_rejects_development_jwt_secret(monkeypatch):
    dev_literal = Settings.model_fields["JWT_SECRET_KEY"].default
    message, _ = _prod_error(monkeypatch, JWT_SECRET_KEY=dev_literal)

    assert "JWT_SECRET_KEY" in message
    assert "built-in development default" in message


def test_production_rejects_short_jwt_secret(monkeypatch):
    message, _ = _prod_error(monkeypatch, JWT_SECRET_KEY="too-short-jwt-secret")

    assert "JWT_SECRET_KEY" in message
    assert "at least 32 characters" in message


def test_production_rejects_changeme_jwt_placeholder(monkeypatch):
    message, _ = _prod_error(monkeypatch, JWT_SECRET_KEY="CHANGE_ME_RANDOM_64_CHAR_SECRET")

    assert "JWT_SECRET_KEY" in message
    assert "CHANGE_ME placeholder" in message


@pytest.mark.parametrize("algorithm", ["none", "HS384", "HS512", "RS256", "", "hs256"])
def test_production_rejects_unsupported_jwt_algorithm(monkeypatch, algorithm):
    message, _ = _prod_error(monkeypatch, JWT_ALGORITHM=algorithm)

    assert "JWT_ALGORITHM must be HS256" in message


def test_production_accepts_hs256_jwt_algorithm(monkeypatch):
    settings = _prod(monkeypatch, JWT_ALGORITHM="HS256")

    assert settings.JWT_ALGORITHM == "HS256"
    assert settings.is_production is True


def test_production_rejects_development_database_password(monkeypatch):
    url = "postgresql+psycopg://calibo:calibo_dev_password@localhost:5432/calibo_attendance"
    message, _ = _prod_error(monkeypatch, DATABASE_URL=url)

    assert "DATABASE_URL" in message
    assert "built-in development default" in message


def test_production_rejects_percent_encoded_development_password(monkeypatch):
    # Parsed and unquoted, not substring-matched against the raw URL.
    url = "postgresql+psycopg://calibo:calibo%5Fdev%5Fpassword@localhost:5432/calibo_attendance"
    message, _ = _prod_error(monkeypatch, DATABASE_URL=url)

    assert "DATABASE_URL" in message
    assert "built-in development default" in message


def test_production_rejects_database_url_without_password(monkeypatch):
    message, _ = _prod_error(
        monkeypatch, DATABASE_URL="postgresql+psycopg://calibo@db.internal:5432/calibo_attendance"
    )

    assert "DATABASE_URL" in message
    assert "explicit, non-empty database password" in message


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+psycopg://calibo:@db.internal/db",
        "postgresql+psycopg://calibo:%20%20%20@db.internal/db",  # percent-encoded blanks
        "postgresql+psycopg://calibo:   @db.internal/db",  # literal blanks
    ],
)
def test_production_rejects_empty_or_blank_database_password(monkeypatch, url):
    message, _ = _prod_error(monkeypatch, DATABASE_URL=url)

    assert "DATABASE_URL" in message
    assert "explicit, non-empty database password" in message
    # The rejected value itself is never echoed.
    assert "db.internal/db" not in message


def test_production_accepts_url_encoded_database_password(monkeypatch):
    settings = _prod(
        monkeypatch,
        DATABASE_URL="postgresql+psycopg://calibo:p%40ss%20word@db.internal/db",
    )

    assert settings.is_production is True
    assert settings.database_password == "p@ss word"  # decoding preserved


def test_production_rejects_changeme_database_password(monkeypatch):
    url = "postgresql+psycopg://calibo:CHANGE_ME_DB_PASSWORD@localhost:5432/calibo_attendance"
    message, _ = _prod_error(monkeypatch, DATABASE_URL=url)

    assert "DATABASE_URL" in message
    assert "CHANGE_ME placeholder" in message


@pytest.mark.parametrize(
    "seed_password, expected_reason",
    [
        ("", "must be set explicitly"),
        ("CHANGE_ME_SEED_ADMIN_PASSWORD", "CHANGE_ME placeholder"),
        ("Short1!", "must be at least 12 characters long"),
    ],
)
def test_production_rejects_weak_seed_admin_password(monkeypatch, seed_password, expected_reason):
    message, _ = _prod_error(monkeypatch, SEED_ADMIN_PASSWORD=seed_password)

    assert "SEED_ADMIN_PASSWORD" in message
    assert expected_reason in message


def test_production_enforces_seed_password_complexity_policy(monkeypatch):
    message, _ = _prod_error(monkeypatch, SEED_ADMIN_PASSWORD="alllowercasepassword")

    assert "SEED_ADMIN_PASSWORD" in message
    assert "uppercase" in message


def test_production_requires_cookie_secure(monkeypatch):
    message, _ = _prod_error(monkeypatch, COOKIE_SECURE="false")

    assert "COOKIE_SECURE must be true" in message


@pytest.mark.parametrize(
    "origin",
    ["http://localhost:5173", "http://127.0.0.1:5173", "https://localhost"],
)
def test_production_rejects_localhost_frontend_origin(monkeypatch, origin):
    message, _ = _prod_error(monkeypatch, FRONTEND_ORIGIN=origin)

    assert "FRONTEND_ORIGIN" in message
    assert "must not point at localhost" in message


def test_production_rejects_invalid_frontend_origin(monkeypatch):
    message, _ = _prod_error(monkeypatch, FRONTEND_ORIGIN="not-a-url")

    assert "FRONTEND_ORIGIN" in message
    assert "valid absolute URL" in message


def test_production_requires_s3_credentials_only_for_s3_backend(monkeypatch):
    # Local backend: the S3 defaults are irrelevant.
    local = _prod(monkeypatch, STORAGE_BACKEND="local")
    assert local.storage_backend == "local"

    message, _ = _prod_error(monkeypatch, STORAGE_BACKEND="s3")
    assert "S3_ACCESS_KEY_ID" in message
    assert "S3_SECRET_ACCESS_KEY" in message

    s3 = _prod(
        monkeypatch,
        STORAGE_BACKEND="s3",
        S3_ACCESS_KEY_ID="prod-only-access-key-id",
        S3_SECRET_ACCESS_KEY="prod-only-secret-access-key",
        S3_BUCKET_NAME="calibo-prod-documents",
    )
    assert s3.storage_backend == "s3"


def test_production_rejects_unsupported_storage_backend(monkeypatch):
    message, _ = _prod_error(monkeypatch, STORAGE_BACKEND="nfs")

    assert "STORAGE_BACKEND must be one of" in message


def test_production_requires_smtp_credentials_only_when_email_enabled(monkeypatch):
    # Email disabled: SMTP defaults are irrelevant.
    assert _prod(monkeypatch).EMAIL_ENABLED is False

    message, _ = _prod_error(monkeypatch, EMAIL_ENABLED="true")
    assert "SMTP_HOST" in message
    assert "SMTP_PASSWORD" in message
    assert "SMTP_FROM_EMAIL" in message

    enabled = _prod(
        monkeypatch,
        EMAIL_ENABLED="true",
        SMTP_HOST="smtp.example.com",
        SMTP_PASSWORD="prod-only-smtp-password",
        SMTP_FROM_EMAIL="no-reply@calibo.ai",
    )
    assert enabled.EMAIL_ENABLED is True


# ---------------------------------------------------------------------------
# No secret value may ever surface in an error or log line
# ---------------------------------------------------------------------------

def test_validation_errors_never_include_secret_values(monkeypatch):
    distinctive_db_password = "CHANGE_ME_should_never_be_echoed_9f3a"
    distinctive_jwt = "short-but-distinctive-jwt-9f3a"
    message, _ = _prod_error(
        monkeypatch,
        DATABASE_URL=(
            "postgresql+psycopg://calibo:"
            f"{distinctive_db_password}@db.internal:5432/calibo_attendance"
        ),
        JWT_SECRET_KEY=distinctive_jwt,
        SEED_ADMIN_PASSWORD="weak-seed-9f3a",
    )

    for secret in (distinctive_db_password, distinctive_jwt, "weak-seed-9f3a"):
        assert secret not in message

    # pydantic's own exception text can echo the raw input; the redacted
    # formatter (the only text the application ever surfaces) must not.
    assert "input_value" not in message
    assert "input_type" not in message
    assert "input=" not in message


def test_get_settings_raises_redacted_config_error(monkeypatch):
    _configure(monkeypatch, {**PROD_ENV, "JWT_SECRET_KEY": "too-short-jwt-secret"})
    get_settings.cache_clear()
    try:
        with pytest.raises(ConfigError) as excinfo:
            get_settings()
    finally:
        get_settings.cache_clear()

    message = str(excinfo.value)
    assert "JWT_SECRET_KEY" in message
    assert "too-short-jwt-secret" not in message
    # ``raise ... from None``: pydantic's exception (which carries the raw input)
    # is never chained onto the surfaced error.
    assert excinfo.value.__cause__ is None
    assert excinfo.value.__suppress_context__ is True


# ---------------------------------------------------------------------------
# Seed Admin password can never fall back silently
# ---------------------------------------------------------------------------

def _seed_with(monkeypatch: pytest.MonkeyPatch, **env: str) -> None:
    _configure(monkeypatch, env)
    built = Settings(_env_file=None)
    # Isolate from the cached application settings used elsewhere in the suite.
    monkeypatch.setattr(seed_module, "get_settings", lambda: built)


def test_seed_refuses_missing_password_and_creates_no_admin(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
):
    _seed_with(
        monkeypatch,
        ENVIRONMENT="development",
        SEED_ADMIN_EMAIL="guard_empty@calibo.ai",
        SEED_ADMIN_USERNAME="guard_empty",
    )

    with pytest.raises(RuntimeError) as excinfo:
        seed_module.seed_defaults(db_session)

    assert "SEED_ADMIN_PASSWORD" in str(excinfo.value)
    assert (
        db_session.scalar(select(User).where(User.email == "guard_empty@calibo.ai")) is None
    )


def test_seed_refuses_placeholder_password(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
):
    _seed_with(
        monkeypatch,
        ENVIRONMENT="development",
        SEED_ADMIN_EMAIL="guard_placeholder@calibo.ai",
        SEED_ADMIN_USERNAME="guard_placeholder",
        SEED_ADMIN_PASSWORD="CHANGE_ME_SEED_ADMIN_PASSWORD",
    )

    with pytest.raises(RuntimeError) as excinfo:
        seed_module.seed_defaults(db_session)

    assert "CHANGE_ME" in str(excinfo.value)
    assert (
        db_session.scalar(
            select(User).where(User.email == "guard_placeholder@calibo.ai")
        )
        is None
    )


def test_seed_accepts_explicit_development_password(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
):
    password = "Explicit-Dev-Passw0rd!"
    _seed_with(
        monkeypatch,
        ENVIRONMENT="development",
        SEED_ADMIN_EMAIL="guard_ok@calibo.ai",
        SEED_ADMIN_USERNAME="guard_ok",
        SEED_ADMIN_PASSWORD=password,
    )

    seed_module.seed_defaults(db_session)

    created = db_session.scalar(select(User).where(User.email == "guard_ok@calibo.ai"))
    assert created is not None
    assert created.role.value == "ADMIN"
    assert verify_password(password, created.password_hash)


def test_seed_password_rule_helper_is_environment_aware():
    assert validate_seed_admin_password("", production=False)
    assert validate_seed_admin_password("CHANGE_ME_SEED_ADMIN_PASSWORD", production=False)
    # Development keeps accepting the historical explicit value.
    assert validate_seed_admin_password("ChangeMe@123!", production=False) == []
    # Production rejects it as a built-in default.
    assert validate_seed_admin_password("ChangeMe@123!", production=True)


# ---------------------------------------------------------------------------
# Development fallback warning (names only)
# ---------------------------------------------------------------------------

def test_dev_fallback_warning_lists_names_only(monkeypatch):
    settings = _settings(monkeypatch, {"ENVIRONMENT": "development"})
    names = dev_fallback_secrets_in_use(settings)

    assert names == ["DATABASE_URL", "JWT_SECRET_KEY", "SEED_ADMIN_PASSWORD"]
    assert all(name.replace("_", "").isalpha() and name.isupper() for name in names)

    joined = ", ".join(names)
    for value in (
        settings.JWT_SECRET_KEY,
        settings.database_password or "",
        settings.SEED_ADMIN_PASSWORD,
    ):
        assert value == "" or value not in joined


def test_dev_fallback_warning_includes_s3_only_for_s3_backend(monkeypatch):
    dev = _settings(monkeypatch, {"ENVIRONMENT": "development", "STORAGE_BACKEND": "s3"})
    names = dev_fallback_secrets_in_use(dev)
    assert "S3_ACCESS_KEY_ID" in names
    assert "S3_SECRET_ACCESS_KEY" in names


def test_dev_fallback_warning_is_empty_in_production(monkeypatch):
    assert dev_fallback_secrets_in_use(_prod(monkeypatch)) == []


def test_startup_logs_fallback_warning_without_values(monkeypatch, caplog):
    import logging

    from fastapi.testclient import TestClient

    import app.main as main_module

    dev = _settings(monkeypatch, {"ENVIRONMENT": "development"})
    monkeypatch.setattr(main_module, "settings", dev)

    with caplog.at_level(logging.WARNING, logger="app.startup"):
        with TestClient(main_module.app):
            pass

    warning = " ".join(record.getMessage() for record in caplog.records)
    assert "JWT_SECRET_KEY" in warning
    assert "SEED_ADMIN_PASSWORD" in warning
    # Variable names only - the values themselves never reach the log.
    assert dev.JWT_SECRET_KEY not in warning
    assert (dev.database_password or "") not in warning
    assert (dev.SEED_ADMIN_PASSWORD or "\0") not in warning


# ---------------------------------------------------------------------------
# Database URL parsing (no fragile substring matching)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "url, expected",
    [
        ("postgresql+psycopg://calibo:secret@localhost:5432/db", "secret"),
        ("postgresql://calibo:sec%40ret@localhost/db", "sec@ret"),
        ("postgresql+psycopg://calibo@localhost/db", None),
        ("postgresql+psycopg://calibo:@localhost/db", ""),
        ("", None),
        ("not-a-url", None),
        # Host or database names that merely contain the dev literal are not
        # reported as the dev password.
        ("postgresql://u:realpass@calibo_dev_password-host:5432/calibo_dev_password", "realpass"),
    ],
)
def test_unwrap_database_password(url, expected):
    assert unwrap_database_password(url) == expected


# ---------------------------------------------------------------------------
# .env.example template
# ---------------------------------------------------------------------------

def _parse_env_example() -> dict[str, str]:
    parsed: dict[str, str] = {}
    for line in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        parsed[key.strip()] = value.strip()
    return parsed


def test_env_example_has_placeholders_only():
    parsed = _parse_env_example()

    assert parsed["DATABASE_URL"].startswith("postgresql+psycopg://")
    assert "CHANGE_ME" in parsed["DATABASE_URL"]
    for key in (
        "POSTGRES_PASSWORD",
        "JWT_SECRET_KEY",
        "S3_ACCESS_KEY_ID",
        "S3_SECRET_ACCESS_KEY",
        "SEED_ADMIN_PASSWORD",
    ):
        assert parsed[key].startswith("CHANGE_ME"), key
    assert parsed["SMTP_PASSWORD"] == ""
    assert parsed["EMAIL_ENABLED"].lower() == "false"


def test_env_example_cannot_boot_production_as_is(monkeypatch):
    parsed = _parse_env_example()
    env = {key: parsed[key] for key in parsed if key in MANAGED_KEYS}
    env["ENVIRONMENT"] = "production"
    _configure(monkeypatch, env)

    with pytest.raises(ValidationError) as excinfo:
        Settings(_env_file=None)

    message = config_module._format_validation_error(excinfo.value)
    for expected in ("DATABASE_URL", "JWT_SECRET_KEY", "SEED_ADMIN_PASSWORD", "COOKIE_SECURE"):
        assert expected in message
