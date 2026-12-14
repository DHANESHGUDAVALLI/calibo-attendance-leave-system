# BRD Analysis & Requirement Traceability Matrix (RTM)

## 1. Source Document
- Official BRD: `docs/requirements/Calibo_AI_Academy_Attendance&Leavetracking.docx`
- Supplemented by finalized business rules from the requirements interview.

## 2. Requirement Traceability Matrix (RTM)

| BRD ID | Requirement | Role(s) | Backend Module / Endpoint | Frontend Screen | Test Coverage |
| :--- | :--- | :--- | :--- | :--- | :--- |
| FR-01 | User authentication, first-login password change, forgot/reset password | All | `api/auth.py`, `services/auth_service.py` | Login, Forgot/Reset, Change Password | `test_auth.py` |
| FR-02 | Role-based access control & security audit logging | All | `core/security.py`, `api/deps.py` | Route guards | `test_rbac.py` |
| FR-03 | Admin dashboard (totals, today stats, weighted academy %) | Admin | `api/admin.py`, `services/attendance_calc_service.py` | Admin Dashboard | `test_dashboards.py` |
| FR-04 | Course & Batch management (create, update, status, weekly-off override) | Admin | `api/admin.py` | Courses & Batch Management | `test_admin_master.py` |
| FR-05 | Trainer management (provision, update, activate/deactivate) | Admin | `api/admin.py` | Trainer Management | `test_admin_master.py` |
| FR-06 | Learner management (provision with mandatory batch, activate/deactivate) | Admin | `api/admin.py` | Learner Management | `test_admin_master.py` |
| FR-07 | Trainer-batch assignment (multi-trainer equal permissions) | Admin | `api/admin.py` | Trainer Assignment | `test_admin_master.py` |
| FR-08 | Learner-batch assignment & scheduled/immediate transfers | Admin | `api/admin.py`, `services/transfer_service.py`, `jobs/scheduler.py` | Learner Assignment / Transfer | `test_transfers.py` |
| FR-09 | Daily attendance marking (Present/Absent/Late/On Leave + Half-Day) | Trainer, Admin | `api/attendance.py`, `services/attendance_service.py` | Mark Attendance | `test_attendance.py` |
| FR-10 | Attendance correction within Trainer window / Admin override + audit | Trainer, Admin | `services/attendance_service.py` | Attendance History / Management | `test_attendance.py` |
| FR-11 | Learner leave application (Full/Half-Day, First/Second Half, private document upload) | Learner | `api/leaves.py`, `services/leave_service.py` | Apply for Leave | `test_leaves.py` |
| FR-12 | Leave approval/rejection/revocation & configurable authority | Trainer, Admin | `api/leaves.py`, `services/leave_service.py` | Leave Requests / Management | `test_leaves.py` |
| FR-13 | Leave application history & cancellation | Learner, Trainer, Admin | `api/leaves.py` | My Leave Applications | `test_leaves.py` |
| FR-14 | Daily attendance reports | Admin, Trainer, Learner | `api/reports.py`, `services/report_service.py` | Daily Attendance Reports | `test_reports.py` |
| FR-15 | Monthly attendance reports (with mid-month transfer split) | Admin, Trainer, Learner | `api/reports.py`, `services/report_service.py` | Monthly Attendance Reports | `test_reports.py` |
| FR-16 | Attendance percentage calculation (fractional half-days, weighted aggregates) | All | `services/attendance_calc_service.py` | All Dashboards & Reports | `test_attendance_calc.py` |
| FR-17 | Individual learner reports (split by batch assignment period) | Admin, Trainer, Learner | `api/reports.py` | Individual Learner Reports | `test_reports.py` |
| FR-18 | Batch-wise reports | Admin, Trainer | `api/reports.py` | Batch Attendance Reports | `test_reports.py` |
| FR-19 | In-app notifications (60s poll) + async email + reminders | All | `api/notifications.py`, `services/notification_service.py` | Notification Bell & History | `test_notifications.py` |
| FR-20 | Excel (`.xlsx`) and CSV (`.csv`) report exports | Admin, Trainer, Learner | `api/reports.py`, `services/export_service.py` | Export Buttons on Reports | `test_reports.py` |
| NFR-HOL | Holiday & weekly-off calendar with impact preview & audit | Admin | `api/holidays.py`, `services/calendar_service.py` | Holiday Management | `test_calendar.py` |
