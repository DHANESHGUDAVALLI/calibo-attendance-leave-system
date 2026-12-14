# User Guide & Deployment Guide

## 1. Local Development Setup

### Prerequisites
- Python 3.12+
- Node.js 20+ & npm 10+
- PostgreSQL 16 (or Docker Compose for PostgreSQL + MinIO + Mailpit)

### Environment Files
- `docker compose` reads the **repository-root** `.env` (`POSTGRES_PASSWORD`, `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY` for the MinIO root user). These are required: Compose exits with a clear error instead of starting PostgreSQL/MinIO with built-in default credentials.
- The FastAPI backend reads **`backend/.env`**. Both files are git-ignored; start from `.env.example`.
- The existing PostgreSQL data volume keeps the password it was initialised with. Changing `POSTGRES_PASSWORD` in `.env` does not rotate that password — update `DATABASE_URL` instead (never delete or re-initialise the volume).

### Backend Setup
```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate  |  Linux/macOS: source .venv/bin/activate
pip install -e ".[dev]"
alembic upgrade head
python -m app.db.seed      # requires SEED_ADMIN_PASSWORD to be set explicitly
uvicorn app.main:app --reload --port 8000
```

### Frontend Setup
```bash
cd frontend
npm install
npm run dev
```

### Document Storage (Local vs S3)
Leave documents stay private in both modes; only short-lived signed URLs are issued and metadata always remains in PostgreSQL (`leave_documents`).
- **Development (default):** `STORAGE_BACKEND=local` stores files under `LOCAL_STORAGE_ROOT` (default `backend/storage/leave-documents`, git-ignored) and serves them through `/api/v1/leaves/documents/download?token=...` using an expiring HMAC signature (no filesystem path is exposed).
- **Production:** `STORAGE_BACKEND=s3` stores objects in the S3-compatible bucket configured by `S3_ENDPOINT_URL`, `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY`, `S3_BUCKET_NAME`, `S3_REGION` and returns presigned URLs. Multi-instance deployments must use `s3` (or a shared filesystem for `local`).

## 2. Production Deployment Notes
- Set `ENVIRONMENT=production`. The backend then **fails fast at startup** with a redacted checklist (variable names only, never values) until all of the following are supplied explicitly and are not development defaults or `CHANGE_ME` placeholders:
  - `DATABASE_URL` with its own database password,
  - `JWT_SECRET_KEY` (minimum 32 characters; 64 recommended),
  - `SEED_ADMIN_PASSWORD` (minimum 12 characters, meets the password complexity policy),
  - `S3_ACCESS_KEY_ID` / `S3_SECRET_ACCESS_KEY` when `STORAGE_BACKEND=s3`,
  - `SMTP_PASSWORD` (plus a real `SMTP_HOST` / `SMTP_FROM_EMAIL`) when `EMAIL_ENABLED=true`.
- `COOKIE_SECURE=true` and a non-localhost `FRONTEND_ORIGIN` are also enforced in production. `STORAGE_BACKEND=s3` with private S3-compatible credentials (`S3_*`) is required for multi-instance deployments.
- Run behind HTTPS reverse proxy (Nginx / Caddy / Cloud Load Balancer).
- Run `alembic upgrade head` before starting `uvicorn` workers.
