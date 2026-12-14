# UI Wireframes — Admin, Trainer, and Learner

All screens share a responsive AppShell (collapsible sidebar, top header with Light/Dark theme toggle, Notification Bell with unread badge, and User Profile menu).

## 1. Common Screens
- **Login Page:** Email/username + password, generic error banner, "Forgot Password?" link.
- **Force Change / Change Password Page:** Current password, new password with live 8-char complexity checklist, confirm password.
- **Forgot / Reset Password Page:** Step 1: Email input → Step 2: OTP/token + new password.
- **User Profile Page:** Role, code/ID, contact info, current batch/course (for Learner).

## 2. Admin Screens
- **Admin Dashboard:** 8 KPI cards (Total Learners, Trainers, Active Batches, Present Today, Absent Today, On Leave Today, Pending Leaves, Weighted Academy %) + Recharts batch-wise bar chart.
- **Courses & Batches:** Data tables, Create/Edit modals, Course selector on Batch, weekly-off override checkboxes, status toggle.
- **Trainers & Learners:** Provisioning modals (Learner requires Batch), Temp Password display/email notice, Reset Password & Activate/Deactivate actions, Batch Transfer modal (with future-approved-leave warning & effective date).
- **Holidays & Settings:** Academy/Batch holiday table, Impact Preview confirmation modal before saving; System Settings form.
- **Attendance & Leave Management:** Batch/date attendance grid with Admin override modal; Leave queue with Approve/Reject/Revoke & Document Preview modal.
- **Reports:** Tabbed Daily / Monthly / Individual Learner / Batch-wise views with `.xlsx` and `.csv` export buttons.

## 3. Trainer Screens
- **Trainer Dashboard:** Assigned batches count, total learners, today's summary, pending leaves, Recharts batch-wise %.
- **My Assigned Batches & Learner List:** Read-only batch cards & learner contact table.
- **Mark Attendance:** Batch + Date picker, learner rows with `Present`/`Absent`/`Late` radios, locked `On Leave` badge or `Half-Day Leave (First/Second Half)` + remaining-half selector, correction reason input when editing.
- **Leave Requests:** Pending/All filter, Document Preview modal, Approve/Reject with remarks (respecting global setting).
- **Batch Reports:** Daily, Monthly, Individual Learner, Batch-wise for assigned batches + `.xlsx`/`.csv` exports.

## 4. Learner Screens
- **Learner Dashboard:** Current Batch & Course header, KPI cards (Countable Working Days, Present, Absent, Approved Leave, Weighted % or `N/A`), Batch History switcher for past batches.
- **My Attendance & Monthly Calendar:** Color-coded calendar (`Green` Present, `Red` Absent, `Yellow` Late, `Blue` Approved Leave, `Purple/Split` Half-Day Leave, `Grey` Holiday/Weekly-off).
- **Apply for Leave:** `Full Day` (date range) or `Half Day` (single date + `First Half` / `Second Half`), reason, optional file dropzone (`.pdf`/`.jpg`/`.jpeg`/`.png`, <= 5 MB).
- **My Leave Applications:** Status badges (`Pending`, `Approved`, `Rejected`, `Cancelled`, `Revoked`), Cancel button on Pending, Document Preview.
- **Personal Reports:** Monthly & Individual report view + `.xlsx`/`.csv` export.
