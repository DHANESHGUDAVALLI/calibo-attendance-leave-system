# API Design & OpenAPI Documentation

Base URL: `/api/v1`
Interactive Swagger UI: `/docs` (OpenAPI JSON at `/openapi.json`)

## 1. Authentication & Profile (`/auth`)
- `POST /auth/login` — Email/username + password → returns Access JWT + sets `HttpOnly` Refresh Token cookie. Enforces 5-attempt / 15-min lockout & IP rate limit.
- `POST /auth/refresh` — Rotates Refresh Token cookie, returns new Access JWT. Detects reuse and revokes token family.
- `POST /auth/logout` — Revokes current refresh token session & clears cookie.
- `POST /auth/change-password` — Validates current password, enforces complexity & no-reuse, clears `must_change_password`, revokes all active sessions.
- `POST /auth/forgot-password` — Sends time-limited OTP/reset link via email (generic response).
- `POST /auth/reset-password` — Verifies OTP/token, sets new password, revokes all active sessions.
- `GET /auth/me` — Current authenticated user profile.

## 2. Admin Master Data & Settings (`/admin`)
- `GET/POST/PATCH /admin/courses`, `POST /admin/courses/{id}/toggle-status`
- `GET/POST/PATCH /admin/batches`, `POST /admin/batches/{id}/toggle-status`
- `GET/POST/PATCH /admin/trainers`, `POST /admin/trainers/{id}/toggle-status`, `POST /admin/trainers/{id}/reset-password`
- `GET/POST/PATCH /admin/learners`, `POST /admin/learners/{id}/toggle-status`, `POST /admin/learners/{id}/reset-password`
- `POST /admin/batches/{id}/assign-trainers`
- `POST /admin/learners/{id}/transfer-batch` (supports immediate or scheduled `effective_date >= today`)
- `GET/PUT /admin/settings` (approval authority, past leave days, trainer correction days, default weekly offs, reminder hours, email prefs)
- `GET /admin/dashboard`

## 3. Holidays (`/holidays`)
- `GET /holidays`
- `POST /holidays/preview-impact` — Returns affected attendance & leave counts before Admin confirms.
- `POST /holidays`, `PATCH /holidays/{id}`, `POST /holidays/{id}/deactivate`

## 4. Attendance (`/attendance`)
- `GET /attendance/sheet?batch_id=&date=` — Returns active learners on `date`, existing status, and approved leave/half-day locks.
- `POST /attendance/mark` — Bulk mark/correct for a batch & date (enforces Trainer correction window, future-date block, leave protection, and mandatory correction reason).
- `POST /attendance/admin-override` — Admin-only override for approved-leave attendance with mandatory reason.
  - On a day **without** active approved leave the payload is stored verbatim as both the effective and the base state.
  - On a day **with** active approved leave the half covered by the leave is owned by that application: `FULL_DAY`/`UNMARKED` replace the underlying base state, while `HALF_DAY_LEAVE`/`PARTIAL_DAY` correct the *uncovered* half. The effective row is recomputed from base + active links, so the correction is applied when the leave is revoked and approved leave is never silently overwritten. To change the covered half, revoke the leave instead.
- `GET /attendance/history` & `GET /attendance/audit-logs`
- `GET /attendance/my` — Learner personal daily/monthly calendar & stats (per active/historical batch).

## 5. Leave Management (`/leaves`)
- `POST /leaves` — Learner submits Full-Day or Half-Day (`FIRST_HALF`/`SECOND_HALF`) leave + optional multipart document (`.pdf`/`.jpg`/`.jpeg`/`.png`, <= 5 MB).
- `GET /leaves` — Role-scoped list with filters (batch, learner, status, date range).
- `GET /leaves/{id}` — Details + approval history + document metadata.
- `GET /leaves/{id}/document-url` — Short-lived signed download URL for the supporting document (RBAC-checked): an S3 presigned URL when `STORAGE_BACKEND=s3`, or an API-served HMAC-signed URL when `STORAGE_BACKEND=local`.
- `GET /leaves/documents/download?token=...` - Serves a locally stored document for a valid, unexpired signed token (local adapter only).
- `POST /leaves/{id}/cancel` — Learner cancels `PENDING` leave.
- `POST /leaves/{id}/approve` / `POST /leaves/{id}/reject` — Trainer (if enabled) or Admin.
- `POST /leaves/{id}/revoke` — Admin-only revocation of `APPROVED` leave with mandatory reason.

## 6. Notifications (`/notifications`)
- `GET /notifications` & `GET /notifications/unread-count`
- `POST /notifications/{id}/read` & `POST /notifications/read-all`

## 7. Reports & Exports (`/reports`)
- `GET /reports/daily`, `GET /reports/monthly`, `GET /reports/learner/{id}`, `GET /reports/batch-wise`
- `GET /reports/export?report_type=&format=xlsx|csv&...` — Streams `.xlsx` or `.csv` within caller's RBAC scope.
