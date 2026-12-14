# AGENTS.md — Calibo AI Academy Attendance & Leave Management System

## Project Overview
Monorepo for the Calibo AI Academy Attendance and Leave Management System, built from `docs/requirements/Calibo_AI_Academy_Attendance&Leavetracking.docx` and the finalized implementation plan.

## Repository Layout
- `backend/`: FastAPI + SQLAlchemy 2.0 + Alembic + PostgreSQL + APScheduler + S3-compatible storage.
- `frontend/`: React + TypeScript + Vite + Tailwind CSS + shadcn/ui + TanStack Query + Axios + React Hook Form + Zod + Recharts.
- `docs/`: Requirements, architecture, diagrams, database schema, API docs, wireframes, testing, and user/deployment guides.

## Core Engineering Rules
- **Backend-Enforced Business Logic:** All RBAC, attendance calculation, half-day leave math, correction windows, batch transfer rules, and report scoping must be enforced on the backend.
- **No Hard Deletes:** Preserve historical users, batches, `learner_batches` assignments, attendance, leave applications, approvals, and audit logs.
- **Centralized Services:**
  - `calendar_service`: single source of truth for weekly-offs and academy/batch holidays.
  - `attendance_calc_service`: weighted aggregates, fractional half-day math (`0.5`), unmarked/pending days up to today counted as not attended, future excluded, `N/A` on zero countable days.
- **Security:**
  - Public self-registration is disabled; Admin provisions Trainers and Learners with temporary passwords (`must_change_password = true`).
  - Argon2id password hashing; Access JWT (15 min, in-memory on client) + rotated Refresh Token (7 days, hashed in DB, HttpOnly cookie).
  - 5 failed logins → 15-minute lockout + IP rate limiting + `security_audit_logs`.
- **Testing:** Every business rule change must include `pytest` unit/integration coverage in `backend/tests/`.
