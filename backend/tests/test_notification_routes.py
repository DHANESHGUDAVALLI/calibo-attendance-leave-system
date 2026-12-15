"""Notification ``target_route`` values must be real, role-appropriate app routes.

Clicking a notification navigates straight to ``target_route`` (AppShell), so a
stale or admin-only path drops the user on the 404 page. These tests pin the
route emitted by every notification helper and check that each one belongs to
the centralized registry in ``app.core.routes``.
"""

from datetime import date, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import routes
from app.core.security import hash_password
from app.models.academy import Batch, Course, Learner, LearnerBatch, Trainer, TrainerBatch
from app.models.calendar import Holiday
from app.models.enums import (
    AssignmentStatus,
    BatchStatus,
    HolidayScope,
    LeaveStatus,
    LeaveType,
    UserRole,
)
from app.models.leave import LeaveApplication
from app.models.notification import Notification
from app.models.user import User
from app.services.notification_service import (
    notify_account_created,
    notify_attendance_corrected,
    notify_holiday_change,
    notify_leave_decision,
    notify_leave_revoked,
    notify_leave_submitted,
    notify_transfer_effective,
    notify_transfer_scheduled,
)
from tests.conftest import auth_header, login_as

ADMIN_CREDENTIALS = ("admin@calibo.ai", "ChangeMe@123!")
WORKING_DAY = date(2026, 3, 2)  # Monday


class _Academy:
    def __init__(self, *, admin, trainer_user, learner_user, trainer, learner, batch, prev_batch, leave):
        self.admin = admin
        self.trainer_user = trainer_user
        self.learner_user = learner_user
        self.trainer = trainer
        self.learner = learner
        self.batch = batch
        self.prev_batch = prev_batch
        self.leave = leave


@pytest.fixture()
def academy(db_session: Session) -> _Academy:
    course = Course(course_code="NTF101", course_name="Notification Course", is_active=True)
    db_session.add(course)
    db_session.flush()

    batch = Batch(
        batch_code="B-NTF-1",
        batch_name="Notification Batch",
        course_id=course.id,
        start_date=WORKING_DAY - timedelta(days=30),
        end_date=WORKING_DAY + timedelta(days=30),
        status=BatchStatus.ACTIVE,
    )
    prev_batch = Batch(
        batch_code="B-NTF-0",
        batch_name="Previous Notification Batch",
        course_id=course.id,
        start_date=WORKING_DAY - timedelta(days=60),
        end_date=WORKING_DAY - timedelta(days=1),
        status=BatchStatus.ACTIVE,
    )
    db_session.add_all([batch, prev_batch])
    db_session.flush()

    trainer_user = User(
        email="tr_ntf@calibo.ai",
        username="tr_ntf",
        password_hash=hash_password("Trainer@123!"),
        role=UserRole.TRAINER,
        is_active=True,
        must_change_password=False,
    )
    learner_user = User(
        email="l_ntf@calibo.ai",
        username="l_ntf",
        password_hash=hash_password("Learner@123!"),
        role=UserRole.LEARNER,
        is_active=True,
        must_change_password=False,
    )
    db_session.add_all([trainer_user, learner_user])
    db_session.flush()

    trainer = Trainer(
        user_id=trainer_user.id,
        trainer_code="TRN-NTF",
        full_name="Notification Trainer",
        mobile_number="9000000010",
    )
    learner = Learner(
        user_id=learner_user.id,
        learner_code="LRN-NTF",
        full_name="Notification Learner",
        mobile_number="9000000011",
        joining_date=WORKING_DAY - timedelta(days=30),
    )
    db_session.add_all([trainer, learner])
    db_session.flush()

    db_session.add(TrainerBatch(trainer_id=trainer.id, batch_id=batch.id, is_active=True))
    db_session.add(
        LearnerBatch(
            learner_id=learner.id,
            batch_id=batch.id,
            course_id=course.id,
            effective_start_date=WORKING_DAY - timedelta(days=30),
            status=AssignmentStatus.ACTIVE,
        )
    )

    leave = LeaveApplication(
        learner_id=learner.id,
        batch_id=batch.id,
        leave_type=LeaveType.FULL_DAY,
        from_date=WORKING_DAY,
        to_date=WORKING_DAY,
        reason="notification routing test",
        status=LeaveStatus.PENDING,
    )
    db_session.add(leave)
    db_session.commit()

    admin = db_session.scalar(select(User).where(User.role == UserRole.ADMIN))
    assert admin is not None, "seeded admin is required"
    return _Academy(
        admin=admin,
        trainer_user=trainer_user,
        learner_user=learner_user,
        trainer=trainer,
        learner=learner,
        batch=batch,
        prev_batch=prev_batch,
        leave=leave,
    )


def _routes_for(db: Session, user_id: int) -> list[str | None]:
    rows = db.scalars(
        select(Notification)
        .where(Notification.recipient_user_id == user_id)
        .order_by(Notification.id)
    ).all()
    return [row.target_route for row in rows]


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------


def test_route_registry_is_well_formed() -> None:
    assert routes.ALLOWED_ROUTES == routes.SHARED_ROUTES | routes.ADMIN_ROUTES
    assert routes.SHARED_ROUTES.isdisjoint(routes.ADMIN_ROUTES)
    for route in routes.ALLOWED_ROUTES:
        assert route.startswith("/"), route
    for route in routes.ADMIN_ROUTES:
        assert route.startswith("/admin/"), route
    for route in routes.SHARED_ROUTES:
        assert not route.startswith("/admin/"), route


def test_registry_has_no_duplicates() -> None:
    constants = [
        routes.DASHBOARD,
        routes.ATTENDANCE,
        routes.LEAVES,
        routes.REPORTS,
        routes.CHANGE_PASSWORD,
        routes.ADMIN_COURSES,
        routes.ADMIN_BATCHES,
        routes.ADMIN_TRAINERS,
        routes.ADMIN_LEARNERS,
        routes.ADMIN_HOLIDAYS,
        routes.ADMIN_SETTINGS,
    ]
    assert len(constants) == len(set(constants))


# ---------------------------------------------------------------------------
# Per-notification destinations
# ---------------------------------------------------------------------------


def test_account_created_points_to_change_password(db_session: Session, academy: _Academy) -> None:
    notify_account_created(db_session, academy.learner_user, "Temp@123456")
    db_session.commit()

    assert _routes_for(db_session, academy.learner_user.id) == [routes.CHANGE_PASSWORD]


def test_leave_submitted_points_trainer_and_admin_to_leaves(
    db_session: Session, academy: _Academy
) -> None:
    notify_leave_submitted(db_session, academy.leave, academy.learner, academy.batch)
    db_session.commit()

    assert _routes_for(db_session, academy.trainer_user.id) == [routes.LEAVES]
    assert _routes_for(db_session, academy.admin.id) == [routes.LEAVES]


def test_leave_decision_and_revocation_point_to_leaves(
    db_session: Session, academy: _Academy
) -> None:
    notify_leave_decision(db_session, academy.learner_user, academy.leave, "approved", "ok")
    notify_leave_revoked(db_session, academy.learner_user, academy.leave, "policy")
    db_session.commit()

    assert _routes_for(db_session, academy.learner_user.id) == [routes.LEAVES, routes.LEAVES]


def test_attendance_correction_points_to_attendance(
    db_session: Session, academy: _Academy
) -> None:
    """Regression: the helper used to emit the non-existent ``/my-attendance``."""
    notify_attendance_corrected(db_session, academy.learner_user, WORKING_DAY, "PRESENT")
    db_session.commit()

    recorded = _routes_for(db_session, academy.learner_user.id)
    assert recorded == [routes.ATTENDANCE]
    assert "/my-attendance" not in recorded


def test_transfer_scheduled_routes_learner_to_dashboard_and_admin_to_learners(
    db_session: Session, academy: _Academy
) -> None:
    """Regression: admins used to receive the non-existent ``/learners``."""
    notify_transfer_scheduled(db_session, academy.learner_user, academy.batch, WORKING_DAY)
    db_session.commit()

    assert _routes_for(db_session, academy.learner_user.id) == [routes.DASHBOARD]
    assert _routes_for(db_session, academy.admin.id) == [routes.ADMIN_LEARNERS]


def test_transfer_effective_routes_trainers_to_attendance(
    db_session: Session, academy: _Academy
) -> None:
    """Regression: trainers used to receive the non-existent ``/batches``."""
    notify_transfer_effective(
        db_session,
        academy.learner_user,
        academy.learner,
        academy.prev_batch,
        academy.batch,
        WORKING_DAY,
    )
    db_session.commit()

    assert _routes_for(db_session, academy.learner_user.id) == [routes.DASHBOARD]
    assert _routes_for(db_session, academy.trainer_user.id) == [routes.ATTENDANCE]


def test_holiday_change_routes_by_role(db_session: Session, academy: _Academy) -> None:
    """Trainers keep the dashboard; learners go to their attendance calendar."""
    holiday = Holiday(
        name="Notification Holiday",
        holiday_date=WORKING_DAY,
        scope=HolidayScope.BATCH,
        batch_id=academy.batch.id,
        is_active=True,
    )
    db_session.add(holiday)
    db_session.commit()

    notify_holiday_change(db_session, holiday, "CREATED")
    db_session.commit()

    assert _routes_for(db_session, academy.trainer_user.id) == [routes.DASHBOARD]
    learner_routes = _routes_for(db_session, academy.learner_user.id)
    assert learner_routes == [routes.ATTENDANCE]
    assert "/my-attendance" not in learner_routes


# ---------------------------------------------------------------------------
# Every emitted destination resolves in the registry
# ---------------------------------------------------------------------------


def test_every_emitted_route_is_a_known_app_route(
    db_session: Session, academy: _Academy
) -> None:
    holiday = Holiday(
        name="Notification Holiday",
        holiday_date=WORKING_DAY,
        scope=HolidayScope.ACADEMY,
        is_active=True,
    )
    db_session.add(holiday)
    db_session.commit()

    notify_account_created(db_session, academy.learner_user, "Temp@123456")
    notify_leave_submitted(db_session, academy.leave, academy.learner, academy.batch)
    notify_leave_decision(db_session, academy.learner_user, academy.leave, "approved", None)
    notify_leave_revoked(db_session, academy.learner_user, academy.leave, "policy")
    notify_attendance_corrected(db_session, academy.learner_user, WORKING_DAY, "PRESENT")
    notify_transfer_scheduled(db_session, academy.learner_user, academy.batch, WORKING_DAY)
    notify_transfer_effective(
        db_session,
        academy.learner_user,
        academy.learner,
        academy.prev_batch,
        academy.batch,
        WORKING_DAY,
    )
    notify_holiday_change(db_session, holiday, "UPDATED")
    db_session.commit()

    emitted = {row.target_route for row in db_session.scalars(select(Notification)).all()}
    assert emitted, "notifications should have been emitted"
    assert None not in emitted
    for route in emitted:
        assert routes.is_allowed_route(route), f"{route} is not a real app route"


def test_admin_only_destinations_are_only_sent_to_admins(
    db_session: Session, academy: _Academy
) -> None:
    """A role-guarded screen must never be the destination of a non-admin notice."""
    notify_leave_submitted(db_session, academy.leave, academy.learner, academy.batch)
    notify_transfer_scheduled(db_session, academy.learner_user, academy.batch, WORKING_DAY)
    notify_transfer_effective(
        db_session,
        academy.learner_user,
        academy.learner,
        academy.prev_batch,
        academy.batch,
        WORKING_DAY,
    )
    db_session.commit()

    roles = {
        academy.admin.id: UserRole.ADMIN,
        academy.trainer_user.id: UserRole.TRAINER,
        academy.learner_user.id: UserRole.LEARNER,
    }
    for row in db_session.scalars(select(Notification)).all():
        if row.target_route in routes.ADMIN_ROUTES:
            assert roles.get(row.recipient_user_id) is UserRole.ADMIN, row.target_route


# ---------------------------------------------------------------------------
# API contract is unchanged
# ---------------------------------------------------------------------------


def test_notifications_api_returns_the_stored_route(
    client, db_session: Session, academy: _Academy
) -> None:
    notify_account_created(db_session, academy.admin, "Temp@123456")
    db_session.commit()

    token = login_as(client, *ADMIN_CREDENTIALS)["access_token"]
    res = client.get("/api/v1/notifications", headers=auth_header(token))
    assert res.status_code == 200, res.text

    welcome = [n for n in res.json() if n["title"] == "Welcome to Calibo AI Academy"]
    assert welcome, res.text
    assert welcome[0]["target_route"] == routes.CHANGE_PASSWORD
