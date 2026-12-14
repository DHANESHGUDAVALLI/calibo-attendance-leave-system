# Test Cases & Test Execution Report

## 1. Test Scope
- **Authentication, Token Rotation & Security (`backend/tests/test_auth_and_rbac.py`)**
  - Admin login, 15-min Access JWT, 7-day Refresh Token rotation, logout revocation, and post-logout refresh rejection.
  - 5-attempt failed login temporary account lockout (15 min).
  - Admin-provisioned Trainer forced password change on first login, password reuse prevention, and RBAC 403 enforcement.
- **Attendance Calculation, Half-Day Leave & Correction Windows (`backend/tests/test_attendance_and_half_day.py`)**
  - Unmarked working days up to today counted as Absent; future working days excluded.
  - Half-Day Leave (`FIRST_HALF`) + remaining half `PRESENT` (`0.5` approved leave exclusion + `0.5` countable day).
  - Weighted aggregate percentage across learners (`45.45%`).
  - Trainer 3-calendar-day correction window vs Admin unlimited window; mandatory reason on attendance edits.
- **Leave Revocation, Batch Transfers, Holidays & Exports (`backend/tests/test_leaves_transfers_holidays_reports.py`)**
  - Full-Day Leave approval, blocking batch transfer on unresolved future Approved Leave (`409`), Admin leave revocation restoring prior state.
  - Batch transfer auto-cancelling `PENDING` leaves with `"Cancelled due to batch transfer"`.
  - Academy holiday creation and `.csv` / `.xlsx` report export verification.

## 2. Automated Verification Commands
- Backend: `cd backend && .\.venv\Scripts\pytest.exe -v`
- Frontend typecheck & build: `cd frontend && npm run build`
