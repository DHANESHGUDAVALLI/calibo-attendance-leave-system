# System Diagrams — Calibo AI Academy Attendance & Leave Management System

## 1. Use Case Diagram

```mermaid
flowchart LR
    Admin["Admin"]
    Trainer["Trainer"]
    Learner["Learner"]

    subgraph System["Calibo Attendance & Leave System"]
        UC1["Manage Courses, Batches & Holidays"]
        UC2["Provision & Manage Trainers / Learners"]
        UC3["Assign & Transfer Learner Batches"]
        UC4["Configure System Settings"]
        UC5["Mark & Correct Daily Attendance"]
        UC6["Apply for Full-Day / Half-Day Leave"]
        UC7["Approve / Reject / Revoke Leave"]
        UC8["View Dashboards & Calendar"]
        UC9["Generate & Export Reports (.xlsx / .csv)"]
        UC10["Receive In-App & Email Notifications"]
    end

    Admin --> UC1
    Admin --> UC2
    Admin --> UC3
    Admin --> UC4
    Admin --> UC5
    Admin --> UC7
    Admin --> UC8
    Admin --> UC9
    Admin --> UC10

    Trainer --> UC5
    Trainer --> UC7
    Trainer --> UC8
    Trainer --> UC9
    Trainer --> UC10

    Learner --> UC6
    Learner --> UC8
    Learner --> UC9
    Learner --> UC10
```

## 2. Data Flow Diagram — Level 0 (Context Diagram)

```mermaid
flowchart LR
    Admin["Admin"] -->|Master Data, Holidays, Overrides, Reports| Core["Calibo Attendance & Leave System"]
    Core -->|Dashboards, Reports, Exports, Audit Logs| Admin

    Trainer["Trainer"] -->|Daily Attendance, Corrections, Leave Decisions| Core
    Core -->|Assigned Batches, Leave Requests, Reports, Notifications| Trainer

    Learner["Learner"] -->|Leave Applications, Supporting Docs| Core
    Core -->|Attendance Calendar, Percentage, Leave Status, Notifications| Learner

    Core -->|Store / Sign URLs| S3["Private Document Storage (Local / S3)"]
    Core -->|SMTP Dispatch| Email["Email Provider"]
```

## 3. Data Flow Diagram — Level 1 (Core Processes)

```mermaid
flowchart TD
    U["Authenticated User"] --> P1["1.0 Auth & RBAC"]
    P1 --> DB[(PostgreSQL)]

    U --> P2["2.0 Master Data & Batch Transfer"]
    P2 --> DB
    P2 --> P6["6.0 Notification & Scheduler"]

    U --> P3["3.0 Calendar & Holiday Service"]
    P3 --> DB

    U --> P4["4.0 Attendance Marking & Calculation"]
    P3 --> P4
    P4 --> DB

    U --> P5["5.0 Leave Workflow & Document Service"]
    P3 --> P5
    P5 --> S3["Private Document Storage (Local / S3)"]
    P5 --> P4
    P5 --> P6

    P6 --> DB
    P6 --> SMTP["SMTP Email"]

    U --> P7["7.0 Reporting & Export Engine"]
    P4 --> P7
    DB --> P7
```

## 4. Entity Relationship (ER) Diagram

```mermaid
erDiagram
    users ||--o| trainers : "profile"
    users ||--o| learners : "profile"
    users ||--o{ refresh_tokens : "sessions"
    users ||--o{ notifications : "receives"

    courses ||--o{ batches : "contains"
    batches ||--o{ trainer_batches : "assigned"
    trainers ||--o{ trainer_batches : "teaches"

    batches ||--o{ learner_batches : "enrolls"
    learners ||--o{ learner_batches : "history"
    courses ||--o{ learner_batches : "inherited"

    learners ||--o{ attendance : "records"
    batches ||--o{ attendance : "daily"
    attendance ||--o{ attendance_audit_logs : "audited"

    learners ||--o{ leave_applications : "submits"
    batches ||--o{ leave_applications : "scoped"
    leave_applications ||--o{ leave_documents : "attachments"
    leave_applications ||--o{ leave_approvals : "decisions"
    leave_applications ||--o{ attendance : "updates"

    batches ||--o{ holidays : "batch_holidays"
    holidays ||--o{ holiday_audit_logs : "audited"
```
