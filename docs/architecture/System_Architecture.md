# System Architecture Documentation

## 1. High-Level Architecture
The system follows a **layered modular monolith** architecture:
- **Presentation Layer (`frontend/`):** React + TypeScript SPA served via Vite, communicating over HTTPS/JSON with the FastAPI backend using Axios + TanStack Query. Access JWT is stored in memory; Refresh Token is managed via `HttpOnly` cookie.
- **API Layer (`backend/app/api/`):** FastAPI routers with Pydantic v2 validation, dependency-injected RBAC guards (`ADMIN`, `TRAINER`, `LEARNER`), and IP rate limiting.
- **Domain Service Layer (`backend/app/services/`):**
  - `calendar_service`: Academy & batch working-day resolution.
  - `attendance_calc_service`: Fractional & weighted attendance percentage engine.
  - `attendance_service`: Marking, correction windows, leave protection, and audit logging.
  - `leave_service`: Leave submission, overlap checks, approval/rejection/revocation, private document storage (local or S3).
  - `transfer_service`: Immediate & scheduled batch transfers, pending-leave cancellation, history preservation.
  - `notification_service`: In-app notification creation + async email dispatch with retry tracking.
  - `report_service` & `export_service`: Role-scoped reports and `.xlsx`/`.csv` generation.
- **Persistence & Infrastructure:**
  - **PostgreSQL:** Relational data, `scheduled_jobs`, `email_delivery_logs`, and audit logs.
  - **Private Document Storage:** Supporting leave documents are private and accessed only via short-lived signed URLs. The storage adapter is selected with `STORAGE_BACKEND`:
    - `local` (development default): files on disk under `LOCAL_STORAGE_ROOT`, served by the API through HMAC-signed, expiring download URLs (no filesystem path exposed).
    - `s3` (production): S3-compatible object storage with presigned URLs.
    Document metadata always stays in PostgreSQL (`leave_documents`).
  - **APScheduler:** In-process scheduler executing idempotent batch transfers, pending-leave reminders, and email retries, backed by `scheduled_jobs` in PostgreSQL.
