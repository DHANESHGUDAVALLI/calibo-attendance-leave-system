"""Application settings with production fail-closed secret validation.

Development convenience is preserved: when ``ENVIRONMENT`` is unset or one of the
known development values, the local fallbacks below keep working so a developer
can run the stack from ``backend/.env`` alone.

Any other ``ENVIRONMENT`` value (``production``, ``staging``, a typo, ...) is
treated as production and validated strictly: every secret must be supplied
explicitly and must not be a built-in development default or a ``CHANGE_ME``
placeholder. Validation messages name variables and reasons only - secret values
are never echoed, logged or included in the raised error.
"""

from functools import lru_cache
from urllib.parse import unquote, urlsplit

from pydantic import ValidationError, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Environments that may use the documented development fallbacks.
_DEV_ENVIRONMENTS = {"development", "dev", "local", "test", "testing"}

_PLACEHOLDER_PREFIXES = ("change_me", "change-me")

# Known development literals. Compared for equality only; never logged.
_DEV_DATABASE_PASSWORDS = {"calibo_dev_password"}
_DEV_JWT_SECRETS = {"dev-only-change-me-in-production-64-chars-minimum-secret-key-value"}
_DEV_S3_KEYS = {"minioadmin"}
_DEV_SEED_PASSWORDS = {"ChangeMe@123!"}

_LOCAL_HOSTS = {"localhost", "127.0.0.1", "0.0.0.0", "::1", "[::1]"}
_LOCAL_MAIL_HOSTS = {"localhost", "127.0.0.1", "::1", "mailpit"}
_DEV_FROM_EMAIL_SUFFIX = "@calibo-academy.local"

JWT_SECRET_MIN_LENGTH = 32
SEED_ADMIN_PASSWORD_MIN_LENGTH = 12

# The only symmetric algorithm the token implementation supports.
SUPPORTED_JWT_ALGORITHM = "HS256"

SUPPORTED_STORAGE_BACKENDS = {"local", "s3"}


class ConfigError(RuntimeError):
    """Raised when settings are missing or unsafe for the current environment.

    The message lists variable names and reasons only - never their values.
    """


def _looks_like_placeholder(value: str | None) -> bool:
    normalized = (value or "").strip().lower()
    return any(normalized.startswith(prefix) for prefix in _PLACEHOLDER_PREFIXES)


def unwrap_database_password(database_url: str | None) -> str | None:
    """Return the password component of a SQLAlchemy DSN, or ``None``.

    Parsing (instead of substring matching) keeps percent-encoded passwords and
    unusual URL shapes working and avoids false positives on host/database names.
    """
    if not database_url:
        return None
    try:
        parts = urlsplit(database_url)
    except ValueError:
        return None
    if parts.password is None:
        return None
    return unquote(parts.password)


def validate_seed_admin_password(password: str | None, *, production: bool) -> list[str]:
    """Return safe, value-free problems with the configured seed Admin password."""

    problems: list[str] = []
    candidate = password or ""
    if not candidate.strip():
        return ["SEED_ADMIN_PASSWORD must be set explicitly before the Admin account is seeded."]
    if _looks_like_placeholder(candidate):
        problems.append("SEED_ADMIN_PASSWORD must not be a CHANGE_ME placeholder.")
    if production:
        if candidate in _DEV_SEED_PASSWORDS:
            problems.append(
                "SEED_ADMIN_PASSWORD must not be the built-in development default."
            )
        if len(candidate) < SEED_ADMIN_PASSWORD_MIN_LENGTH:
            problems.append(
                f"SEED_ADMIN_PASSWORD must be at least {SEED_ADMIN_PASSWORD_MIN_LENGTH} characters long."
            )
        # Imported lazily: ``app.core.security`` imports this module, so a
        # module-level import would create a circular import.
        from app.core.security import validate_password_complexity

        problems.extend(
            f"SEED_ADMIN_PASSWORD: {error}"
            for error in validate_password_complexity(candidate)
        )
    return problems


def _secret_problems(name: str, value: str | None, *, dev_values: set[str]) -> list[str]:
    candidate = (value or "").strip()
    if not candidate:
        return [f"{name} must be set explicitly in this environment."]
    if _looks_like_placeholder(candidate):
        return [f"{name} must not be a CHANGE_ME placeholder."]
    if candidate in dev_values:
        return [f"{name} must not be a built-in development default."]
    return []


def _hostname(origin: str | None) -> str | None:
    if not origin:
        return None
    try:
        return (urlsplit(origin).hostname or "").lower() or None
    except ValueError:
        return None


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    APP_NAME: str = "Calibo AI Academy — Attendance & Leave Management"
    API_V1_PREFIX: str = "/api/v1"
    ENVIRONMENT: str = "development"

    DATABASE_URL: str = "postgresql+psycopg://calibo:calibo_dev_password@localhost:5432/calibo_attendance"

    JWT_SECRET_KEY: str = "dev-only-change-me-in-production-64-chars-minimum-secret-key-value"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 15
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7
    COOKIE_SECURE: bool = False
    COOKIE_SAMESITE: str = "lax"
    # Comma-separated IP addresses or CIDRs of reverse proxies whose forwarded
    # client-IP headers (X-Forwarded-For / X-Real-IP) are trusted. Empty means
    # forwarded headers are ignored and the direct peer address is used.
    TRUSTED_PROXIES: str = ""
    PASSWORD_RESET_EXPIRE_MINUTES: int = 15
    ACCOUNT_LOCKOUT_ATTEMPTS: int = 5
    ACCOUNT_LOCKOUT_MINUTES: int = 15

    S3_ENDPOINT_URL: str = "http://localhost:9000"
    S3_ACCESS_KEY_ID: str = "minioadmin"
    S3_SECRET_ACCESS_KEY: str = "minioadmin"
    S3_BUCKET_NAME: str = "calibo-leave-documents"
    S3_REGION: str = "us-east-1"
    S3_PRESIGNED_URL_EXPIRE_SECONDS: int = 300

    # Private document storage: "local" (filesystem, dev) or "s3" (S3-compatible, prod).
    STORAGE_BACKEND: str = "local"
    LOCAL_STORAGE_ROOT: str = "storage/leave-documents"

    SMTP_HOST: str = "localhost"
    SMTP_PORT: int = 1025
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_FROM_EMAIL: str = "noreply@calibo-academy.local"
    SMTP_USE_TLS: bool = False
    EMAIL_ENABLED: bool = False

    FRONTEND_ORIGIN: str = "http://localhost:5173"

    SEED_ADMIN_EMAIL: str = "admin@calibo.ai"
    SEED_ADMIN_USERNAME: str = "admin"
    # No default: the seed step refuses to create the Admin account without an
    # explicitly supplied password, so it can never fall back to a weak value.
    SEED_ADMIN_PASSWORD: str = ""

    @property
    def is_production(self) -> bool:
        """True for every environment that is not explicitly a development one."""
        return (self.ENVIRONMENT or "").strip().lower() not in _DEV_ENVIRONMENTS

    @property
    def storage_backend(self) -> str:
        return (self.STORAGE_BACKEND or "").strip().lower()

    @property
    def database_password(self) -> str | None:
        return unwrap_database_password(self.DATABASE_URL)

    @model_validator(mode="after")
    def _enforce_production_secrets(self) -> "Settings":
        """Fail closed for non-development environments.

        Collects every problem so operators see the complete list at once, while
        reporting only variable names and safe reasons.
        """
        if not self.is_production:
            return self

        problems: list[str] = []

        database_password = self.database_password
        if database_password is None or not database_password.strip():
            problems.append(
                "DATABASE_URL must embed an explicit, non-empty database password."
            )
        elif _looks_like_placeholder(database_password):
            problems.append("DATABASE_URL password must not be a CHANGE_ME placeholder.")
        elif database_password in _DEV_DATABASE_PASSWORDS:
            problems.append("DATABASE_URL password must not be a built-in development default.")

        jwt_secret = (self.JWT_SECRET_KEY or "").strip()
        jwt_problems = _secret_problems(
            "JWT_SECRET_KEY", jwt_secret, dev_values=_DEV_JWT_SECRETS
        )
        problems.extend(jwt_problems)
        if not jwt_problems and len(jwt_secret) < JWT_SECRET_MIN_LENGTH:
            problems.append(
                f"JWT_SECRET_KEY must be at least {JWT_SECRET_MIN_LENGTH} characters long."
            )

        if (self.JWT_ALGORITHM or "").strip() != SUPPORTED_JWT_ALGORITHM:
            problems.append(
                f"JWT_ALGORITHM must be {SUPPORTED_JWT_ALGORITHM} in production."
            )

        problems.extend(validate_seed_admin_password(self.SEED_ADMIN_PASSWORD, production=True))

        if not self.COOKIE_SECURE:
            problems.append("COOKIE_SECURE must be true in production.")

        origin_host = _hostname(self.FRONTEND_ORIGIN)
        if origin_host is None:
            problems.append("FRONTEND_ORIGIN must be a valid absolute URL in production.")
        elif origin_host in _LOCAL_HOSTS:
            problems.append("FRONTEND_ORIGIN must not point at localhost in production.")

        if self.storage_backend not in SUPPORTED_STORAGE_BACKENDS:
            problems.append(
                "STORAGE_BACKEND must be one of: " + ", ".join(sorted(SUPPORTED_STORAGE_BACKENDS)) + "."
            )
        elif self.storage_backend == "s3":
            problems.extend(
                _secret_problems(
                    "S3_ACCESS_KEY_ID", self.S3_ACCESS_KEY_ID, dev_values=_DEV_S3_KEYS
                )
            )
            problems.extend(
                _secret_problems(
                    "S3_SECRET_ACCESS_KEY", self.S3_SECRET_ACCESS_KEY, dev_values=_DEV_S3_KEYS
                )
            )
            if not (self.S3_BUCKET_NAME or "").strip():
                problems.append("S3_BUCKET_NAME must be set when STORAGE_BACKEND=s3.")

        if self.EMAIL_ENABLED:
            smtp_host = (self.SMTP_HOST or "").strip()
            if not smtp_host or smtp_host.lower() in _LOCAL_MAIL_HOSTS:
                problems.append(
                    "SMTP_HOST must point at a real mail server when EMAIL_ENABLED=true."
                )
            problems.extend(
                _secret_problems("SMTP_PASSWORD", self.SMTP_PASSWORD, dev_values=set())
            )
            from_email = (self.SMTP_FROM_EMAIL or "").strip()
            if not from_email or from_email.lower().endswith(_DEV_FROM_EMAIL_SUFFIX):
                problems.append(
                    "SMTP_FROM_EMAIL must be a real sender address when EMAIL_ENABLED=true."
                )

        if not problems:
            return self

        details = "\n".join(f"  - {problem}" for problem in problems)
        raise ValueError(
            f"Production configuration is incomplete (ENVIRONMENT={self.ENVIRONMENT}).\n"
            f"{details}\n"
            "Set these variables explicitly in the environment (see .env.example). "
            "Values are never echoed back."
        )


def _format_validation_error(exc: ValidationError) -> str:
    """Render a validation error with variable names and reasons only.

    ``exc.errors()`` carries the raw input (and, for value errors, the offending
    context) - neither is ever read here, so no secret can leak into logs.
    """
    lines: list[str] = []
    for error in exc.errors(include_url=False, include_input=False):
        location = ".".join(
            str(part) for part in error.get("loc", ()) if part != "<root>"
        )
        message = str(error.get("msg", "")).removeprefix("Value error, ").strip()
        if location:
            lines.append(f"{location}: {message}")
        elif message:
            lines.append(message)
    if not lines:
        lines.append("Invalid configuration.")
    return "\n".join(lines)


def dev_fallback_secrets_in_use(settings: "Settings") -> list[str]:
    """Names of settings still using a documented development fallback.

    Returns names only, so the caller can log them without exposing values.
    """
    names: list[str] = []
    if settings.database_password in _DEV_DATABASE_PASSWORDS:
        names.append("DATABASE_URL")
    if (settings.JWT_SECRET_KEY or "").strip() in _DEV_JWT_SECRETS:
        names.append("JWT_SECRET_KEY")
    if settings.storage_backend == "s3":
        if (settings.S3_ACCESS_KEY_ID or "").strip() in _DEV_S3_KEYS:
            names.append("S3_ACCESS_KEY_ID")
        if (settings.S3_SECRET_ACCESS_KEY or "").strip() in _DEV_S3_KEYS:
            names.append("S3_SECRET_ACCESS_KEY")
    seed_password = settings.SEED_ADMIN_PASSWORD or ""
    if (
        not seed_password.strip()
        or seed_password in _DEV_SEED_PASSWORDS
        or _looks_like_placeholder(seed_password)
    ):
        names.append("SEED_ADMIN_PASSWORD")
    return names


@lru_cache
def get_settings() -> Settings:
    try:
        return Settings()
    except ValidationError as exc:
        # ``from None`` keeps pydantic's exception (and its captured inputs) out
        # of tracebacks; only the redacted summary is raised.
        raise ConfigError(_format_validation_error(exc)) from None
