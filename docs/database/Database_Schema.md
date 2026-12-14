# Database Schema Documentation

## Overview
- **Engine:** PostgreSQL 16 (with Alembic migrations in `backend/alembic/`).
- **Integrity Rules:**
  - All primary keys are integer/bigint surrogate keys.
  - No hard deletes on users, batches, `learner_batches`, `attendance`, `leave_applications`, or audit logs.
  - Partial unique index on `learner_batches(learner_id) WHERE status = 'ACTIVE'` ensures an active learner has at most one active batch at a time.
  - Unique constraint on `attendance(learner_id, batch_id, attendance_date)` prevents duplicate daily records.
  - Unique active holiday constraint prevents duplicate holidays for the same `(holiday_date, scope, batch_id)`.

## Table Groups
1. **Identity & Security:** `users`, `refresh_tokens`, `password_reset_tokens`, `security_audit_logs`.
2. **Academy Structure:** `courses`, `batches`, `trainers`, `learners`, `trainer_batches`, `learner_batches`.
3. **Calendar:** `holidays`, `holiday_audit_logs`, `system_settings`.
4. **Attendance & Leave:** `attendance`, `attendance_leave_links`, `attendance_audit_logs`, `leave_applications`, `leave_documents`, `leave_approvals`.
5. **Notifications & Jobs:** `notifications`, `email_delivery_logs`, `scheduled_jobs`.

## Attendance State Layers
`attendance` stores the same day twice:

- **Base state** (`base_day_mode`, `base_full_day_status`, `base_leave_session`,
  `base_remaining_half_status`, `base_leave_application_id`, `base_marked_by`,
  `base_marked_at`) — the day exactly as it would be if no leave were approved.
  Only non-leave writers change it: initial marking, Trainer corrections and Admin
  overrides. `base_day_mode` is nullable only so rows created before this
  mechanism can be initialised lazily from their oldest leave link.
- **Effective state** (`day_mode`, `full_day_status`, `leave_session`,
  `remaining_half_status`, `leave_application_id`) — the derived view every report
  reads. It is recomputed from the base state plus the active
  `attendance_leave_links` rows.

`attendance_leave_links` is the authoritative record of which leave applications
affect a day. The `previous_*` snapshot columns are kept as an audit trail;
restoration uses the base state, so a correction made between two approvals is
never replaced by an older snapshot. `attendance_leave_links.leave_application_id`
is `ON DELETE RESTRICT`: a linked leave application cannot be hard-deleted, which
protects the link/snapshot history.

See `backend/app/models/` for exact column definitions, types, and indexes.
