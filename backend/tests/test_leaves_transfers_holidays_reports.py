from datetime import date, timedelta
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.models.academy import Batch, Course, Learner, LearnerBatch, Trainer, TrainerBatch
from app.models.enums import AssignmentStatus, BatchStatus, UserRole
from app.models.user import User
from app.services.transfer_service import run_due_scheduled_transfers
from tests.conftest import auth_header, login_as


def _next_working_day(start: date) -> date:
    d = start
    while d.weekday() in {5, 6}:
        d += timedelta(days=1)
    return d


def test_leave_revocation_transfer_holiday_and_exports(db_session: Session, client: TestClient):
    today = date.today()
    work_d = _next_working_day(today)

    course = Course(course_code="ML201", course_name="Machine Learning", is_active=True)
    db_session.add(course)
    db_session.flush()

    b1 = Batch(
        batch_code="B-ML-1", batch_name="ML Batch 1", course_id=course.id,
        start_date=today - timedelta(days=10), end_date=today + timedelta(days=60), status=BatchStatus.ACTIVE,
    )
    b2 = Batch(
        batch_code="B-ML-2", batch_name="ML Batch 2", course_id=course.id,
        start_date=today - timedelta(days=10), end_date=today + timedelta(days=60), status=BatchStatus.ACTIVE,
    )
    db_session.add_all([b1, b2])
    db_session.flush()

    u_l = User(
        email="ml_l@calibo.ai", username="ml_learner", password_hash=hash_password("Learner@123!"),
        role=UserRole.LEARNER, is_active=True, must_change_password=False,
    )
    db_session.add(u_l)
    db_session.flush()

    l = Learner(
        user_id=u_l.id, learner_code="LRN-ML-1", full_name="ML Learner",
        mobile_number="4444444444", joining_date=today - timedelta(days=5),
    )
    db_session.add(l)
    db_session.flush()

    db_session.add(
        LearnerBatch(
            learner_id=l.id, batch_id=b1.id, course_id=course.id,
            effective_start_date=today - timedelta(days=5), status=AssignmentStatus.ACTIVE,
        )
    )
    db_session.commit()

    admin_tok = login_as(client, "admin@calibo.ai", "ChangeMe@123!")["access_token"]
    l_tok = login_as(client, "ml_learner", "Learner@123!")["access_token"]

    # Learner submits Full-Day Leave for work_d
    lv = client.post(
        "/api/v1/leaves",
        headers=auth_header(l_tok),
        data={
            "leave_type": "FULL_DAY",
            "from_date": work_d.isoformat(),
            "to_date": work_d.isoformat(),
            "reason": "Family event",
        },
    )
    assert lv.status_code == 201, lv.text
    leave_id = lv.json()["id"]

    # Admin approves leave
    assert client.post(
        f"/api/v1/leaves/{leave_id}/approve",
        headers=auth_header(admin_tok),
        json={"remarks": "Granted"},
    ).status_code == 200

    # Transfer on today is blocked because approved leave covers >= today
    t_block = client.post(
        f"/api/v1/admin/learners/{l.id}/transfer-batch",
        headers=auth_header(admin_tok),
        json={"target_batch_id": b2.id, "effective_date": today.isoformat()},
    )
    assert t_block.status_code == 409

    # Admin revokes the approved leave
    rev = client.post(
        f"/api/v1/leaves/{leave_id}/revoke",
        headers=auth_header(admin_tok),
        json={"reason": "Learner returned early"},
    )
    assert rev.status_code == 200
    assert rev.json()["status"] == "REVOKED"

    # Learner submits a new pending leave, then Admin transfers immediately -> pending leave auto-cancelled
    lv2 = client.post(
        "/api/v1/leaves",
        headers=auth_header(l_tok),
        data={
            "leave_type": "FULL_DAY",
            "from_date": work_d.isoformat(),
            "to_date": work_d.isoformat(),
            "reason": "Second request",
        },
    )
    assert lv2.status_code == 201
    leave2_id = lv2.json()["id"]

    t_ok = client.post(
        f"/api/v1/admin/learners/{l.id}/transfer-batch",
        headers=auth_header(admin_tok),
        json={"target_batch_id": b2.id, "effective_date": today.isoformat()},
    )
    assert t_ok.status_code == 200
    assert t_ok.json()["status"] == "COMPLETED"

    lv2_detail = client.get(f"/api/v1/leaves/{leave2_id}", headers=auth_header(admin_tok)).json()
    assert lv2_detail["status"] == "CANCELLED"

    # Admin adds an academy holiday
    h_res = client.post(
        "/api/v1/holidays",
        headers=auth_header(admin_tok),
        json={
            "name": "Academy Foundation Day",
            "holiday_date": (today + timedelta(days=15)).isoformat(),
            "scope": "ACADEMY",
            "confirmed": True,
        },
    )
    assert h_res.status_code == 201

    # Export reports in both CSV and XLSX
    csv_res = client.get(
        f"/api/v1/reports/export?report_type=learner&format=csv&learner_id={l.id}",
        headers=auth_header(admin_tok),
    )
    assert csv_res.status_code == 200
    assert "text/csv" in csv_res.headers["content-type"]

    xlsx_res = client.get(
        "/api/v1/reports/export?report_type=batch-wise&format=xlsx",
        headers=auth_header(admin_tok),
    )
    assert xlsx_res.status_code == 200
    assert "spreadsheetml" in xlsx_res.headers["content-type"]

    # Ensure scheduled transfer runner runs cleanly with 0 due
    assert run_due_scheduled_transfers(db_session) == 0
