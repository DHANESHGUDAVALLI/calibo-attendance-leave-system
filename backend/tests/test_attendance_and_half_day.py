from datetime import date, timedelta
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.academy import Batch, Course, Learner, LearnerBatch, Trainer, TrainerBatch
from app.models.enums import AssignmentStatus, BatchStatus, UserRole
from app.models.user import User
from app.core.security import hash_password
from app.services.attendance_calc_service import aggregate_weighted_metrics, calculate_learner_assignment_metrics
from tests.conftest import auth_header, login_as


def _recent_working_days(count: int) -> list[date]:
    days: list[date] = []
    cur = date.today()
    while len(days) < count:
        if cur.weekday() not in {5, 6}:
            days.append(cur)
        cur -= timedelta(days=1)
    return list(reversed(days))


def test_attendance_calculation_half_day_and_weighted_aggregate(db_session: Session, client: TestClient):
    days = _recent_working_days(3)
    start_d = days[0]

    course = Course(course_code="DS101", course_name="Data Science", is_active=True)
    db_session.add(course)
    db_session.flush()

    batch = Batch(
        batch_code="B-DS-1",
        batch_name="DS Batch 1",
        course_id=course.id,
        start_date=start_d,
        end_date=start_d + timedelta(days=90),
        status=BatchStatus.ACTIVE,
    )
    db_session.add(batch)
    db_session.flush()

    u_t = User(
        email="tr@calibo.ai",
        username="tr_ds",
        password_hash=hash_password("Trainer@123!"),
        role=UserRole.TRAINER,
        is_active=True,
        must_change_password=False,
    )
    u_l1 = User(
        email="l1@calibo.ai",
        username="learner1",
        password_hash=hash_password("Learner@123!"),
        role=UserRole.LEARNER,
        is_active=True,
        must_change_password=False,
    )
    u_l2 = User(
        email="l2@calibo.ai",
        username="learner2",
        password_hash=hash_password("Learner@123!"),
        role=UserRole.LEARNER,
        is_active=True,
        must_change_password=False,
    )
    db_session.add_all([u_t, u_l1, u_l2])
    db_session.flush()

    tr = Trainer(user_id=u_t.id, trainer_code="TRN-1", full_name="Trainer DS", mobile_number="1111111111")
    l1 = Learner(user_id=u_l1.id, learner_code="LRN-1", full_name="Learner One", mobile_number="2222222222", joining_date=start_d)
    l2 = Learner(user_id=u_l2.id, learner_code="LRN-2", full_name="Learner Two", mobile_number="3333333333", joining_date=start_d)
    db_session.add_all([tr, l1, l2])
    db_session.flush()

    db_session.add(TrainerBatch(trainer_id=tr.id, batch_id=batch.id, is_active=True))
    lb1 = LearnerBatch(
        learner_id=l1.id, batch_id=batch.id, course_id=course.id,
        effective_start_date=start_d, status=AssignmentStatus.ACTIVE,
    )
    lb2 = LearnerBatch(
        learner_id=l2.id, batch_id=batch.id, course_id=course.id,
        effective_start_date=start_d, status=AssignmentStatus.ACTIVE,
    )
    db_session.add_all([lb1, lb2])
    db_session.commit()

    admin_tok = login_as(client, "admin@calibo.ai", "ChangeMe@123!")["access_token"]
    tr_tok = login_as(client, "tr_ds", "Trainer@123!")["access_token"]
    l1_tok = login_as(client, "learner1", "Learner@123!")["access_token"]

    # Trainer leave approval is a configurable mode (seeded default is ADMIN_ONLY),
    # so enable it explicitly for this scenario instead of relying on the default.
    enable_trainer_approval = client.put(
        "/api/v1/admin/settings",
        headers=auth_header(admin_tok),
        json={
            "leave_approval_authority": "TRAINER_ENABLED",
            "past_leave_max_days": 7,
            "trainer_correction_days": 3,
            "default_weekly_offs": [5, 6],
            "pending_leave_reminder_hours": 48,
            "email_notification_preferences": {
                "ACCOUNT_CREATED": True,
                "LEAVE_SUBMITTED": True,
                "LEAVE_DECISION": True,
                "LEAVE_REVOKED": True,
                "ATTENDANCE_CORRECTED": True,
                "BATCH_TRANSFER": True,
                "HOLIDAY_UPDATED": True,
                "PENDING_LEAVE_REMINDER": True,
                "PASSWORD_RESET": True,
            },
        },
    )
    assert enable_trainer_approval.status_code == 200, enable_trainer_approval.text
    assert enable_trainer_approval.json()["leave_approval_authority"] == "TRAINER_ENABLED"

    # Day 0: if > 3 calendar days ago (e.g. weekend), Trainer is blocked; Admin marks Day 0
    mark_day0_payload = {
        "batch_id": batch.id,
        "attendance_date": days[0].isoformat(),
        "items": [
            {"learner_id": l1.id, "full_day_status": "PRESENT"},
            {"learner_id": l2.id, "full_day_status": "LATE"},
        ],
    }
    if (date.today() - days[0]).days > 3:
        assert client.post("/api/v1/attendance/mark", headers=auth_header(tr_tok), json=mark_day0_payload).status_code == 403
        r0 = client.post("/api/v1/attendance/mark", headers=auth_header(admin_tok), json=mark_day0_payload)
    else:
        r0 = client.post("/api/v1/attendance/mark", headers=auth_header(tr_tok), json=mark_day0_payload)
    assert r0.status_code == 200, r0.text

    # l1 applies for Half-Day Leave (FIRST_HALF) on Day 1, and Trainer approves it
    lv = client.post(
        "/api/v1/leaves",
        headers=auth_header(l1_tok),
        data={
            "leave_type": "HALF_DAY",
            "half_day_session": "FIRST_HALF",
            "from_date": days[1].isoformat(),
            "to_date": days[1].isoformat(),
            "reason": "Medical appointment",
        },
    )
    assert lv.status_code == 201, lv.text
    leave_id = lv.json()["id"]

    app_res = client.post(
        f"/api/v1/leaves/{leave_id}/approve",
        headers=auth_header(tr_tok),
        json={"remarks": "Approved"},
    )
    assert app_res.status_code == 200

    # Mark Day 1: l1 remaining half PRESENT, l2 ABSENT
    r1 = client.post(
        "/api/v1/attendance/mark",
        headers=auth_header(tr_tok),
        json={
            "batch_id": batch.id,
            "attendance_date": days[1].isoformat(),
            "items": [
                {"learner_id": l1.id, "remaining_half_status": "PRESENT"},
                {"learner_id": l2.id, "full_day_status": "ABSENT"},
            ],
        },
    )
    assert r1.status_code == 200, r1.text

    # Day 2 is left unmarked -> counts as Absent (1.0) for both l1 and l2!
    # l1: Day0 (1.0 P) + Day1 (0.5 P, 0.5 Leave) + Day2 (1.0 unmarked=Absent) => attended=1.5, countable=2.5 => 60.00%
    m1 = calculate_learner_assignment_metrics(db_session, lb1, batch, period_end=days[2], as_of_date=days[2])
    assert m1.present_days == 1.5
    assert m1.approved_half_leave_days == 0.5
    assert m1.absent_days == 1.0
    assert m1.countable_working_days == 2.5
    assert m1.percentage_display == "60.00%"

    # l2: Day0 (1.0 L) + Day1 (1.0 A) + Day2 (1.0 unmarked=A) => attended=1.0, countable=3.0 => 33.33%
    m2 = calculate_learner_assignment_metrics(db_session, lb2, batch, period_end=days[2], as_of_date=days[2])
    assert m2.late_days == 1.0
    assert m2.countable_working_days == 3.0
    assert m2.percentage_display == "33.33%"

    # Weighted aggregate: (1.5 + 1.0) / (2.5 + 3.0) = 2.5 / 5.5 = 45.45%
    _, _, agg = aggregate_weighted_metrics([m1, m2])
    assert f"{agg:.2f}%" == "45.45%"

    # Editing Day 0 without reason fails
    edit_tok = admin_tok if (date.today() - days[0]).days > 3 else tr_tok
    r_edit_fail = client.post(
        "/api/v1/attendance/mark",
        headers=auth_header(edit_tok),
        json={
            "batch_id": batch.id,
            "attendance_date": days[0].isoformat(),
            "items": [{"learner_id": l1.id, "full_day_status": "LATE"}],
        },
    )
    assert r_edit_fail.status_code == 400

    # Editing Day 0 with reason succeeds and creates audit log
    r_edit_ok = client.post(
        "/api/v1/attendance/mark",
        headers=auth_header(edit_tok),
        json={
            "batch_id": batch.id,
            "attendance_date": days[0].isoformat(),
            "items": [{"learner_id": l1.id, "full_day_status": "LATE", "reason": "Arrived 15 mins late"}],
        },
    )
    assert r_edit_ok.status_code == 200
