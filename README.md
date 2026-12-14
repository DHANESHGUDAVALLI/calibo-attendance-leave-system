# Calibo AI Academy — Attendance and Leave Management System

A full-stack, role-based web application for managing batches, courses, trainers, learners, daily attendance, half-day/full-day leave workflows, holidays, notifications, and attendance reports/exports for **Calibo AI Academy**.

## Tech Stack
- **Backend:** Python 3.12, FastAPI, SQLAlchemy 2.0, Alembic, PostgreSQL, Pydantic v2, Argon2id, JWT (Access + Rotated Refresh Tokens), APScheduler, pluggable private document storage (local filesystem or S3-compatible via `boto3`), `openpyxl`.
- **Frontend:** React 18+, TypeScript, Vite, Tailwind CSS, shadcn/ui, Lucide React, Recharts, React Router, TanStack Query, Axios, React Hook Form, Zod.

## Monorepo Structure
- `backend/` — FastAPI REST API, domain services, Alembic migrations, APScheduler jobs, `pytest` suite.
- `frontend/` — React + TypeScript SPA with Light/Dark theme system.
- `docs/` — BRD analysis, RTM, architecture, Mermaid diagrams (Use Case, DFD, ER), database schema, API design, wireframes, test docs, and user/deployment guides.

## Quick Start (Local)
1. Copy `.env.example` to `.env` **at the repository root** (read by `docker compose` for `POSTGRES_PASSWORD` / `S3_*`) and to `backend/.env` (read by the FastAPI app), then fill in every `CHANGE_ME` value. `docker compose up -d` no longer starts PostgreSQL or MinIO with built-in default credentials — the passwords must be supplied explicitly. Local document storage defaults to `STORAGE_BACKEND=local` (files under `backend/storage/`); switch to `STORAGE_BACKEND=s3` with the `S3_*` variables for object storage.
2. See [User_and_Deployment_Guide.md](docs/user-guide/User_and_Deployment_Guide.md) for backend migrations, admin seeding, and frontend startup commands.

> **ENVIRONMENT is a security switch.** Local development uses `ENVIRONMENT=development`. Production deployments **must** explicitly set `ENVIRONMENT=production`: without it the production security validation never activates and the development fallbacks stay accepted. With it, the backend **fails fast at startup** when required settings are missing, are `CHANGE_ME` placeholders, or are development defaults (see the [deployment guide](docs/user-guide/User_and_Deployment_Guide.md#2-production-deployment-notes)).
