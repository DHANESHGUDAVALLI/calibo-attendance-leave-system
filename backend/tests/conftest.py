import os
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

os.environ.setdefault("EMAIL_ENABLED", "false")
os.environ.setdefault("COOKIE_SECURE", "false")
# Keep the seeded Admin deterministic regardless of a developer's backend/.env.
# Environment variables take precedence over .env in pydantic-settings, so the
# suite never depends on local credentials.
os.environ.setdefault("SEED_ADMIN_EMAIL", "admin@calibo.ai")
os.environ.setdefault("SEED_ADMIN_USERNAME", "admin")
os.environ.setdefault("SEED_ADMIN_PASSWORD", "ChangeMe@123!")

from app.core.security import (
    auth_rate_limiter,
    password_reset_attempt_limiter,
    password_reset_request_limiter,
    password_reset_token_limiter,
)
from app.db.base import Base
from app.db.seed import seed_defaults
from app.db.session import get_db
from app.main import app


@pytest.fixture()
def db_session():
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, _):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    session = TestingSessionLocal()
    seed_defaults(session)
    auth_rate_limiter.reset()
    password_reset_request_limiter.reset()
    password_reset_attempt_limiter.reset()
    password_reset_token_limiter.reset()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(bind=engine)


@pytest.fixture()
def client(db_session: Session):
    def override_get_db():
        try:
            yield db_session
        finally:
            pass

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app, raise_server_exceptions=True) as c:
        yield c
    app.dependency_overrides.clear()


def login_as(client: TestClient, identifier: str, password: str) -> dict:
    res = client.post("/api/v1/auth/login", json={"identifier": identifier, "password": password})
    assert res.status_code == 200, res.text
    return res.json()


def auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}
