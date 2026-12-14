"""Local/S3 storage abstraction for private leave documents.

Covers the P0.4 requirements: upload + secure retrieval, validation preserved
(extension, magic bytes, MIME, 5 MB), RBAC on document access, metadata
persistence, signed-URL expiry/tampering, and safe filenames / path traversal.
"""

import base64
import json
import time
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import hash_password
from app.core.storage import (
    LocalStorageService,
    S3StorageService,
    StorageError,
    get_storage_service,
    sanitize_filename,
)
from app.main import app
from app.models.academy import Batch, Course, Learner, LearnerBatch, Trainer, TrainerBatch
from app.models.enums import AssignmentStatus, BatchStatus, UserRole
from app.models.leave import LeaveDocument
from app.models.user import User
from tests.conftest import auth_header, login_as

PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n"
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"JFIF\x00" + b"\x00" * 32


@pytest.fixture()
def storage_root(client: TestClient, tmp_path: Path) -> Path:
    """Point the app at a throwaway local storage root for this test."""
    root = tmp_path / "docs"
    app.dependency_overrides[get_storage_service] = lambda: LocalStorageService(root=root)
    yield root
    app.dependency_overrides.pop(get_storage_service, None)


def _latest_working_day() -> date:
    day = date.today()
    while day.weekday() in {5, 6}:
        day -= timedelta(days=1)
    return day


def _seed_academy(db: Session, client: TestClient) -> dict:
    today = date.today()
    leave_day = _latest_working_day()

    course = Course(course_code="DOC101", course_name="Storage Course", is_active=True)
    db.add(course)
    db.flush()
    batch = Batch(
        batch_code="B-DOC-1",
        batch_name="Storage Batch",
        course_id=course.id,
        start_date=today - timedelta(days=60),
        end_date=today + timedelta(days=60),
        status=BatchStatus.ACTIVE,
    )
    db.add(batch)
    db.flush()

    owner_user = User(
        email="doc_owner@calibo.ai",
        username="doc_owner",
        password_hash=hash_password("Owner@1234"),
        role=UserRole.LEARNER,
        is_active=True,
        must_change_password=False,
    )
    other_user = User(
        email="doc_other@calibo.ai",
        username="doc_other",
        password_hash=hash_password("Other@1234"),
        role=UserRole.LEARNER,
        is_active=True,
        must_change_password=False,
    )
    trainer_user = User(
        email="doc_trainer@calibo.ai",
        username="doc_trainer",
        password_hash=hash_password("Trainer@1234"),
        role=UserRole.TRAINER,
        is_active=True,
        must_change_password=False,
    )
    outsider_trainer_user = User(
        email="doc_outsider@calibo.ai",
        username="doc_outsider",
        password_hash=hash_password("Outsider@1234"),
        role=UserRole.TRAINER,
        is_active=True,
        must_change_password=False,
    )
    db.add_all([owner_user, other_user, trainer_user, outsider_trainer_user])
    db.flush()

    owner = Learner(
        user_id=owner_user.id,
        learner_code="LRN-DOC-1",
        full_name="Doc Owner",
        mobile_number="9111100001",
        joining_date=today - timedelta(days=30),
    )
    other = Learner(
        user_id=other_user.id,
        learner_code="LRN-DOC-2",
        full_name="Doc Other",
        mobile_number="9111100002",
        joining_date=today - timedelta(days=30),
    )
    trainer = Trainer(
        user_id=trainer_user.id,
        trainer_code="TRN-DOC-1",
        full_name="Doc Trainer",
        mobile_number="9111100003",
    )
    outsider = Trainer(
        user_id=outsider_trainer_user.id,
        trainer_code="TRN-DOC-2",
        full_name="Doc Outsider",
        mobile_number="9111100004",
    )
    db.add_all([owner, other, trainer, outsider])
    db.flush()

    db.add(
        LearnerBatch(
            learner_id=owner.id,
            batch_id=batch.id,
            course_id=course.id,
            effective_start_date=today - timedelta(days=30),
            status=AssignmentStatus.ACTIVE,
        )
    )
    db.add(
        LearnerBatch(
            learner_id=other.id,
            batch_id=batch.id,
            course_id=course.id,
            effective_start_date=today - timedelta(days=30),
            status=AssignmentStatus.ACTIVE,
        )
    )
    db.add(TrainerBatch(trainer_id=trainer.id, batch_id=batch.id, is_active=True))
    db.commit()

    return {
        "leave_day": leave_day,
        "owner": owner,
        "other": other,
        "owner_user_id": owner_user.id,
        "tokens": {
            "owner": login_as(client, "doc_owner", "Owner@1234")["access_token"],
            "other": login_as(client, "doc_other", "Other@1234")["access_token"],
            "trainer": login_as(client, "doc_trainer", "Trainer@1234")["access_token"],
            "outsider": login_as(client, "doc_outsider", "Outsider@1234")["access_token"],
            "admin": login_as(client, "admin@calibo.ai", "ChangeMe@123!")["access_token"],
        },
    }


def _apply_leave(
    client: TestClient,
    token: str,
    leave_day: date,
    content: bytes = PDF_BYTES,
    filename: str = "medical.pdf",
    content_type: str = "application/pdf",
):
    return client.post(
        "/api/v1/leaves",
        headers=auth_header(token),
        data={
            "leave_type": "FULL_DAY",
            "from_date": leave_day.isoformat(),
            "to_date": leave_day.isoformat(),
            "reason": "Medical appointment",
        },
        files={"document": (filename, content, content_type)},
    )


def _doc_row(db: Session, leave_id: int) -> LeaveDocument:
    return db.scalar(select(LeaveDocument).where(LeaveDocument.leave_application_id == leave_id))


def _token_for(root: Path, payload: dict) -> str:
    service = LocalStorageService(root=root)
    body = base64.urlsafe_b64encode(
        json.dumps(payload, separators=(",", ":")).encode("utf-8")
    ).rstrip(b"=").decode("ascii")
    return f"{body}.{service._signature(body)}"


# ---------------------------------------------------------------------------
# Upload + retrieval
# ---------------------------------------------------------------------------

def test_local_upload_retrieval_and_metadata_persistence(
    db_session: Session, client: TestClient, storage_root: Path
):
    ctx = _seed_academy(db_session, client)
    res = _apply_leave(client, ctx["tokens"]["owner"], ctx["leave_day"])
    assert res.status_code == 201, res.text
    body = res.json()

    docs = body["documents"]
    assert len(docs) == 1
    doc = docs[0]
    assert doc["original_filename"] == "medical.pdf"
    assert doc["mime_type"] == "application/pdf"
    assert doc["file_size_bytes"] == len(PDF_BYTES)
    # Response metadata must never leak storage internals.
    assert "s3_key" not in doc
    assert str(storage_root) not in res.text
    assert "leave-docs/" not in res.text

    row = _doc_row(db_session, body["id"])
    assert row is not None
    assert row.original_filename == "medical.pdf"
    assert row.mime_type == "application/pdf"
    assert row.file_size_bytes == len(PDF_BYTES)
    assert row.uploaded_by == ctx["owner_user_id"]
    assert row.s3_key.startswith("leave-docs/") and row.s3_key.endswith(".pdf")
    assert row.created_at is not None
    stored_file = storage_root / row.s3_key
    assert stored_file.is_file()
    assert stored_file.read_bytes() == PDF_BYTES

    url_res = client.get(
        f"/api/v1/leaves/{body['id']}/document-url", headers=auth_header(ctx["tokens"]["owner"])
    )
    assert url_res.status_code == 200, url_res.text
    payload = url_res.json()
    assert payload["filename"] == "medical.pdf"
    assert payload["mime_type"] == "application/pdf"
    url = payload["url"]
    assert "/api/v1/leaves/documents/download?token=" in url
    assert url.startswith("http")  # absolute so the browser can open it directly
    # No filesystem path or object key in the URL handed to the browser.
    assert str(storage_root) not in url
    assert "leave-docs" not in url
    assert row.s3_key not in url

    fetched = client.get(url)
    assert fetched.status_code == 200
    assert fetched.content == PDF_BYTES
    assert fetched.headers["content-type"] == "application/pdf"
    assert fetched.headers["content-disposition"].startswith("inline;")
    assert fetched.headers["cache-control"] == "private, no-store"

    attachment = client.get(
        f"/api/v1/leaves/{body['id']}/document-url",
        params={"download": True},
        headers=auth_header(ctx["tokens"]["owner"]),
    ).json()["url"]
    downloaded = client.get(attachment)
    assert downloaded.status_code == 200
    assert downloaded.headers["content-disposition"].startswith("attachment;")


def test_service_upload_read_delete_roundtrip(storage_root: Path):
    service = LocalStorageService(root=storage_root)
    key = service.upload_bytes(PNG_BYTES, ".png", "image/png")
    assert key.startswith("leave-docs/") and key.endswith(".png")
    assert service.read_bytes(key) == PNG_BYTES
    service.delete(key)
    with pytest.raises(StorageError):
        service.read_bytes(key)
    service.delete(key)  # idempotent


# ---------------------------------------------------------------------------
# Validation preserved
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "filename, content, content_type, expected",
    [
        ("malware.exe", PDF_BYTES, "application/pdf", "Unsupported file extension"),
        ("notes.txt", PDF_BYTES, "text/plain", "Unsupported file extension"),
        ("scan.pdf", JPEG_BYTES, "application/pdf", "does not match its extension"),
        ("scan.jpg", PDF_BYTES, "image/jpeg", "does not match its extension"),
        ("scan.png", PDF_BYTES, "image/png", "does not match its extension"),
        ("scan.pdf", PDF_BYTES, "text/plain", "Unsupported MIME type"),
    ],
)
def test_invalid_uploads_rejected(
    db_session: Session,
    client: TestClient,
    storage_root: Path,
    filename: str,
    content: bytes,
    content_type: str,
    expected: str,
):
    ctx = _seed_academy(db_session, client)
    res = _apply_leave(
        client, ctx["tokens"]["owner"], ctx["leave_day"], content=content,
        filename=filename, content_type=content_type,
    )
    assert res.status_code == 400, res.text
    assert expected in res.json()["detail"]

    # Nothing persisted: no leave application, no document, no stored bytes.
    assert client.get("/api/v1/leaves", headers=auth_header(ctx["tokens"]["owner"])).json() == []
    assert db_session.scalars(select(LeaveDocument)).all() == []
    assert not storage_root.exists() or not any(storage_root.rglob("*.*"))


def test_oversized_upload_rejected(db_session: Session, client: TestClient, storage_root: Path):
    ctx = _seed_academy(db_session, client)
    oversized = b"%PDF-1.4\n" + b"0" * (5 * 1024 * 1024)

    res = _apply_leave(client, ctx["tokens"]["owner"], ctx["leave_day"], content=oversized)

    assert res.status_code == 400, res.text
    assert "5 MB" in res.json()["detail"]
    assert db_session.scalars(select(LeaveDocument)).all() == []
    assert not storage_root.exists() or not any(storage_root.rglob("*.*"))


# ---------------------------------------------------------------------------
# Authorization / signed URL security
# ---------------------------------------------------------------------------

def test_document_access_requires_owner_or_assigned_staff(
    db_session: Session, client: TestClient, storage_root: Path
):
    ctx = _seed_academy(db_session, client)
    leave_id = _apply_leave(client, ctx["tokens"]["owner"], ctx["leave_day"]).json()["id"]

    def url_for(token: str | None) -> int:
        headers = auth_header(token) if token else {}
        return client.get(f"/api/v1/leaves/{leave_id}/document-url", headers=headers).status_code

    assert url_for(None) == 401
    assert url_for(ctx["tokens"]["other"]) == 403
    assert url_for(ctx["tokens"]["outsider"]) == 403
    assert url_for(ctx["tokens"]["trainer"]) == 200
    assert url_for(ctx["tokens"]["admin"]) == 200
    assert url_for(ctx["tokens"]["owner"]) == 200


def test_signed_url_rejects_tampering_expiry_and_unknown_keys(
    db_session: Session, client: TestClient, storage_root: Path
):
    ctx = _seed_academy(db_session, client)
    leave_id = _apply_leave(client, ctx["tokens"]["owner"], ctx["leave_day"]).json()["id"]
    key = _doc_row(db_session, leave_id).s3_key

    good = client.get(
        f"/api/v1/leaves/{leave_id}/document-url", headers=auth_header(ctx["tokens"]["owner"])
    ).json()["url"]
    token = good.split("token=", 1)[1]

    tampered = token[:-1] + ("0" if token[-1] != "0" else "1")
    assert client.get(f"/api/v1/leaves/documents/download?token={tampered}").status_code == 404
    assert client.get("/api/v1/leaves/documents/download?token=not-a-token").status_code == 404

    expired = _token_for(
        storage_root, {"k": key, "f": "medical.pdf", "i": True, "e": int(time.time()) - 5}
    )
    expired_res = client.get(f"/api/v1/leaves/documents/download?token={expired}")
    assert expired_res.status_code == 404
    assert "expired" in expired_res.json()["detail"]

    unknown_key = _token_for(
        storage_root,
        {"k": "leave-docs/deadbeef.pdf", "f": "x.pdf", "i": True, "e": int(time.time()) + 60},
    )
    assert client.get(f"/api/v1/leaves/documents/download?token={unknown_key}").status_code == 404

    traversal = _token_for(
        storage_root,
        {"k": "../../etc/passwd", "f": "passwd", "i": True, "e": int(time.time()) + 60},
    )
    assert client.get(f"/api/v1/leaves/documents/download?token={traversal}").status_code == 404


def test_traversal_paths_and_unsafe_prefixes_are_refused(storage_root: Path):
    service = LocalStorageService(root=storage_root)

    for bad_key in (
        "../../etc/passwd",
        "leave-docs/../../secret.pdf",
        "/etc/passwd",
        "leave-docs\\..\\secret.pdf",
        "",
    ):
        with pytest.raises(StorageError):
            service.read_bytes(bad_key)

    with pytest.raises(StorageError):
        service.upload_bytes(PDF_BYTES, ".pdf", "application/pdf", prefix="../escape")

    with pytest.raises(StorageError):
        service.upload_bytes(PDF_BYTES, ".exe", "application/pdf")


# ---------------------------------------------------------------------------
# Safe filenames
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "raw, expected",
    [
        ("../../evil.pdf", "evil.pdf"),
        ("..\\..\\evil.pdf", "evil.pdf"),
        ("C:\\temp\\scan.pdf", "scan.pdf"),
        ('weird"name\r\n.pdf', "weirdname.pdf"),
        ("", "document"),
        ("..", "document"),
    ],
)
def test_sanitize_filename(raw: str, expected: str):
    assert sanitize_filename(raw) == expected


def test_traversal_filename_does_not_escape_storage_root(
    db_session: Session, client: TestClient, storage_root: Path
):
    ctx = _seed_academy(db_session, client)
    res = _apply_leave(
        client, ctx["tokens"]["owner"], ctx["leave_day"], filename="../../evil.pdf"
    )
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["documents"][0]["original_filename"] == "evil.pdf"

    row = _doc_row(db_session, body["id"])
    assert ".." not in row.s3_key
    assert (storage_root / row.s3_key).is_file()
    assert not (storage_root.parent / "evil.pdf").exists()
    assert not (storage_root.parent.parent / "evil.pdf").exists()

    url = client.get(
        f"/api/v1/leaves/{body['id']}/document-url", headers=auth_header(ctx["tokens"]["owner"])
    ).json()["url"]
    fetched = client.get(url)
    assert fetched.status_code == 200
    assert "\r" not in fetched.headers["content-disposition"]
    assert "\n" not in fetched.headers["content-disposition"]
    assert '"evil.pdf"' in fetched.headers["content-disposition"]


# ---------------------------------------------------------------------------
# Adapter selection
# ---------------------------------------------------------------------------

def _fake_settings(**overrides) -> SimpleNamespace:
    base = {
        "STORAGE_BACKEND": "local",
        "LOCAL_STORAGE_ROOT": "storage/leave-documents",
        "S3_PRESIGNED_URL_EXPIRE_SECONDS": 300,
        "API_V1_PREFIX": "/api/v1",
        "JWT_SECRET_KEY": "test-secret",
        "S3_ENDPOINT_URL": "http://localhost:9000",
        "S3_ACCESS_KEY_ID": "test",
        "S3_SECRET_ACCESS_KEY": "test",
        "S3_BUCKET_NAME": "bucket",
        "S3_REGION": "us-east-1",
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def test_storage_backend_is_selected_by_configuration(monkeypatch):
    import app.core.storage as storage_module

    monkeypatch.setattr(storage_module, "get_settings", lambda: _fake_settings())
    assert isinstance(get_storage_service(), LocalStorageService)

    monkeypatch.setattr(
        storage_module, "get_settings", lambda: _fake_settings(STORAGE_BACKEND="s3")
    )
    assert isinstance(get_storage_service(), S3StorageService)

    monkeypatch.setattr(
        storage_module, "get_settings", lambda: _fake_settings(STORAGE_BACKEND="nope")
    )
    with pytest.raises(RuntimeError):
        get_storage_service()


def test_default_settings_use_local_backend():
    assert get_settings().STORAGE_BACKEND == "local"


def test_s3_adapter_preserves_presigned_url_behaviour(monkeypatch):
    import app.core.storage as storage_module

    calls: list[tuple] = []

    class FakeS3Client:
        def head_bucket(self, Bucket):  # noqa: N803 - boto3 signature
            calls.append(("head", Bucket))

        def put_object(self, **kwargs):
            calls.append(("put", kwargs["Key"], kwargs["ContentType"]))

        def get_object(self, Bucket, Key):  # noqa: N803
            return {"Body": SimpleNamespace(read=lambda: b"stored-bytes")}

        def delete_object(self, Bucket, Key):  # noqa: N803
            calls.append(("delete", Key))

        def generate_presigned_url(self, operation, Params, ExpiresIn):  # noqa: N803
            calls.append(("presign", operation, Params, ExpiresIn))
            return "https://s3.example/presigned-signature"

    monkeypatch.setattr(storage_module.boto3, "client", lambda *a, **k: FakeS3Client())
    service = S3StorageService()

    key = service.upload_bytes(PDF_BYTES, ".pdf", "application/pdf")
    assert key.startswith("leave-docs/") and key.endswith(".pdf")
    assert service.read_bytes(key) == b"stored-bytes"
    service.delete(key)

    url = service.generate_download_url(key, 'evil"name\r\n.pdf', inline=False)
    assert url == "https://s3.example/presigned-signature"
    operation, params, expires = calls[-1][1], calls[-1][2], calls[-1][3]
    assert operation == "get_object"
    assert params["Key"] == key
    disposition = params["ResponseContentDisposition"]
    assert disposition.startswith("attachment;")
    assert "\r" not in disposition and "\n" not in disposition and '"evil"' not in disposition
    assert expires == get_settings().S3_PRESIGNED_URL_EXPIRE_SECONDS

    # Old method name still works for backwards compatibility.
    assert service.generate_presigned_url(key, "x.pdf") == url
