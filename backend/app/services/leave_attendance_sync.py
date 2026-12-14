"""Single source of truth for leave-derived attendance state.

The ``attendance`` row is a *derived view*. Everything a leave application does to
a day is recorded in :class:`~app.models.attendance.AttendanceLeaveLink`, and the
effective columns are recomputed from the row's **base state** plus the active
links. That makes two approved half-day leaves on the same date representable,
keeps each application independent, and lets a revocation restore the latest
valid attendance state without ever hard-deleting a row.

The base state (``base_*`` columns) is the day as it would be if no leave were
approved. It is maintained exclusively by the non-leave writers in
:mod:`app.services.attendance_service`; leave approvals never touch it. Because
of that separation, an Admin correction made between two approvals survives the
last revocation instead of being overwritten by an obsolete snapshot.

Nothing in this module deletes data.
"""

from dataclasses import dataclass
from datetime import date, datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.academy import LearnerBatch
from app.models.attendance import Attendance, AttendanceLeaveLink
from app.models.enums import (
    DayMode,
    FullDayStatus,
    HalfDayAttendanceStatus,
    HalfDaySession,
    LeaveType,
)
from app.models.leave import LeaveApplication
from app.services.attendance_state import (
    CARRYABLE_FULL_DAY_STATUSES,
    EffectiveState,
    base_state_of,
    current_state,
    format_status,
    write_base_state,
    write_effective_state,
)

__all__ = [
    "EffectiveState",
    "LeaveEffect",
    "StatusChange",
    "active_effects_for_leave",
    "apply_leave_to_day",
    "compute_effective_state",
    "ensure_base_state",
    "get_or_create_attendance_row",
    "list_active_links",
    "list_links",
    "lock_assignment_for_update",
    "recompute_attendance_day",
    "snapshot_to_state",
    "withdraw_leave_from_day",
]

#: Full-day statuses that can be carried into the "remaining half" of a half-day leave.
_CARRYABLE = CARRYABLE_FULL_DAY_STATUSES


@dataclass(frozen=True)
class LeaveEffect:
    """An approved leave application covering a single date."""

    leave_application_id: int
    leave_session: HalfDaySession | None


@dataclass
class StatusChange:
    """Audit payload describing one recomputed day."""

    attendance: Attendance
    previous_status: str | None
    previous_session: str | None
    new_status: str | None
    new_session: str | None


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Locking helpers
# ---------------------------------------------------------------------------


def lock_assignment_for_update(
    db: Session,
    learner_id: int,
    batch_id: int,
    start_date: date,
    end_date: date | None = None,
) -> LearnerBatch | None:
    """Serialise concurrent leave approvals for one learner.

    The assignment row always exists while a leave is valid (approval is blocked
    otherwise), so locking it is a reliable mutex even when the attendance row has
    not been created yet. On SQLite (tests) the clause is a no-op; the unique
    constraint on ``attendance_leave_links`` remains the hard guarantee.
    """
    end_date = end_date or start_date
    return db.scalar(
        select(LearnerBatch)
        .where(
            LearnerBatch.learner_id == learner_id,
            LearnerBatch.batch_id == batch_id,
            LearnerBatch.effective_start_date <= start_date,
            (LearnerBatch.effective_end_date.is_(None))
            | (LearnerBatch.effective_end_date >= end_date),
        )
        .order_by(LearnerBatch.effective_start_date.desc())
        .limit(1)
        .with_for_update()
    )


def get_or_create_attendance_row(
    db: Session,
    learner_id: int,
    batch_id: int,
    attendance_date: date,
    actor_id: int | None = None,
) -> Attendance:
    """Fetch (row-locked) or create the day's attendance row.

    A newly created row starts as ``DayMode.UNMARKED``: nothing has been marked,
    but the row is retained forever so history is never destroyed.
    """
    rec = db.scalar(
        select(Attendance)
        .where(
            Attendance.learner_id == learner_id,
            Attendance.batch_id == batch_id,
            Attendance.attendance_date == attendance_date,
        )
        .with_for_update()
    )
    if rec is not None:
        return rec

    now = _utcnow()
    rec = Attendance(
        learner_id=learner_id,
        batch_id=batch_id,
        attendance_date=attendance_date,
        day_mode=DayMode.UNMARKED,
        marked_by=actor_id,
        marked_at=now,
        base_day_mode=DayMode.UNMARKED,
        base_marked_by=actor_id,
        base_marked_at=now,
    )
    db.add(rec)
    db.flush()
    return rec


# ---------------------------------------------------------------------------
# Base-state initialisation (legacy rows) and pure state computation
# ---------------------------------------------------------------------------


def ensure_base_state(db: Session, rec: Attendance) -> EffectiveState:
    """Return the row's base state, initialising it when it is still unset.

    Rows written before the base-state columns existed have ``base_day_mode``
    ``NULL``. If the row already has leave links, the oldest link's frozen
    snapshot is the best available record of the pre-leave day; otherwise the
    currently stored effective state *is* the base state.
    """
    state = base_state_of(rec)
    if state is not None:
        return state

    links = list_links(db, rec.id)
    if links:
        oldest = links[0]
        state = snapshot_to_state(oldest)
        rec.base_marked_by = oldest.previous_marked_by
        rec.base_marked_at = oldest.previous_marked_at
    else:
        state = current_state(rec)
        rec.base_marked_by = rec.marked_by
        rec.base_marked_at = rec.marked_at

    write_base_state(rec, state)
    db.flush()
    return state


def snapshot_to_state(link: AttendanceLeaveLink) -> EffectiveState:
    """Rebuild the state frozen on a link (legacy/backfill initialisation only)."""
    day_mode = link.previous_day_mode or DayMode.UNMARKED
    if day_mode == DayMode.FULL_DAY and link.previous_full_day_status is None:
        day_mode = DayMode.UNMARKED
    return EffectiveState(
        day_mode=day_mode,
        full_day_status=link.previous_full_day_status,
        leave_session=link.previous_leave_session,
        remaining_half_status=link.previous_remaining_half_status,
        leave_application_id=link.previous_leave_application_id,
    )


def compute_effective_state(
    effects: list[LeaveEffect], fallback: EffectiveState
) -> EffectiveState:
    """Combine the active leaves on one date into the attendance state to store."""
    if not effects:
        return fallback

    full_day = [e for e in effects if e.leave_session is None]
    halves = [e for e in effects if e.leave_session is not None]

    if full_day:
        # A full-day approval covers everything; additional halves cannot change that.
        only = effects[0].leave_application_id if len(effects) == 1 else None
        return EffectiveState(
            day_mode=DayMode.FULL_DAY,
            full_day_status=FullDayStatus.ON_LEAVE,
            leave_application_id=only,
        )

    sessions = {e.leave_session for e in halves}
    if len(sessions) >= 2:
        # Both halves of the same day are approved leave: the whole day is leave,
        # and no single application owns the pointer.
        return EffectiveState(
            day_mode=DayMode.FULL_DAY,
            full_day_status=FullDayStatus.ON_LEAVE,
            leave_application_id=None,
        )

    remaining = _remaining_status_from_fallback(fallback)
    return EffectiveState(
        day_mode=DayMode.HALF_DAY_LEAVE,
        full_day_status=None,
        leave_session=halves[0].leave_session,
        remaining_half_status=remaining,
        leave_application_id=halves[0].leave_application_id,
    )


def _remaining_status_from_fallback(fallback: EffectiveState) -> HalfDayAttendanceStatus | None:
    if fallback.day_mode == DayMode.FULL_DAY and fallback.full_day_status in _CARRYABLE:
        return HalfDayAttendanceStatus(fallback.full_day_status.value)
    if fallback.day_mode in (DayMode.HALF_DAY_LEAVE, DayMode.PARTIAL_DAY):
        return fallback.remaining_half_status
    return None


# ---------------------------------------------------------------------------
# Database side
# ---------------------------------------------------------------------------


def list_links(db: Session, attendance_id: int) -> list[AttendanceLeaveLink]:
    """Every link ever created for a day, oldest first."""
    return list(
        db.scalars(
            select(AttendanceLeaveLink)
            .where(AttendanceLeaveLink.attendance_id == attendance_id)
            .order_by(AttendanceLeaveLink.created_at.asc(), AttendanceLeaveLink.id.asc())
        ).all()
    )


def list_active_links(db: Session, attendance_id: int) -> list[AttendanceLeaveLink]:
    return [link for link in list_links(db, attendance_id) if link.is_active]


def active_effects_for_leave(db: Session, leave_id: int) -> list[AttendanceLeaveLink]:
    return list(
        db.scalars(
            select(AttendanceLeaveLink).where(
                AttendanceLeaveLink.leave_application_id == leave_id,
                AttendanceLeaveLink.is_active.is_(True),
            )
        ).all()
    )


def _freeze_snapshot(link: AttendanceLeaveLink, rec: Attendance) -> None:
    """Record the state that precedes an approval (audit trail only)."""
    link.previous_day_mode = rec.day_mode
    link.previous_full_day_status = rec.full_day_status
    link.previous_leave_session = rec.leave_session
    link.previous_remaining_half_status = rec.remaining_half_status
    link.previous_leave_application_id = rec.leave_application_id
    link.previous_marked_by = rec.marked_by
    link.previous_marked_at = rec.marked_at


def recompute_attendance_day(db: Session, rec: Attendance) -> Attendance:
    """Rewrite the effective state from the base state plus the active links."""
    base = ensure_base_state(db, rec)
    active = list_active_links(db, rec.id)

    effects = [LeaveEffect(link.leave_application_id, link.leave_session) for link in active]
    write_effective_state(rec, compute_effective_state(effects, base))

    if not active:
        # Back to the base state, including who marked it and when.
        rec.marked_by = rec.base_marked_by
        rec.marked_at = rec.base_marked_at or _utcnow()

    db.flush()
    return rec


def apply_leave_to_day(
    db: Session,
    leave_app: LeaveApplication,
    attendance_date: date,
    actor_id: int | None,
) -> StatusChange:
    """Attach an approved leave to one date and recompute the row (idempotent)."""
    rec = get_or_create_attendance_row(
        db, leave_app.learner_id, leave_app.batch_id, attendance_date, actor_id
    )
    ensure_base_state(db, rec)
    previous_status, previous_session = format_status(rec)

    link = db.scalar(
        select(AttendanceLeaveLink).where(
            AttendanceLeaveLink.attendance_id == rec.id,
            AttendanceLeaveLink.leave_application_id == leave_app.id,
        )
    )
    session = leave_app.half_day_session if leave_app.leave_type == LeaveType.HALF_DAY else None

    if link is None:
        link = AttendanceLeaveLink(
            attendance_id=rec.id,
            leave_application_id=leave_app.id,
            leave_session=session,
            is_active=True,
        )
        _freeze_snapshot(link, rec)
        db.add(link)
    elif not link.is_active:
        link.is_active = True
        link.deactivated_at = None
        link.created_at = _utcnow()
        # Re-freeze the snapshot: the day may have changed since the first approval.
        _freeze_snapshot(link, rec)
    db.flush()

    recompute_attendance_day(db, rec)
    rec.marked_by = actor_id
    rec.marked_at = _utcnow()
    db.flush()

    new_status, new_session = format_status(rec)
    return StatusChange(
        attendance=rec,
        previous_status=previous_status,
        previous_session=previous_session,
        new_status=new_status,
        new_session=new_session,
    )


def withdraw_leave_from_day(
    db: Session, link: AttendanceLeaveLink, actor_id: int | None
) -> StatusChange | None:
    """Deactivate one link and recompute the row; other leaves are untouched."""
    if link.attendance_id is None:
        return None
    rec = db.get(Attendance, link.attendance_id)
    if rec is None:
        return None

    previous_status, previous_session = format_status(rec)
    if link.is_active:
        link.is_active = False
        link.deactivated_at = _utcnow()
        db.flush()

    recompute_attendance_day(db, rec)
    new_status, new_session = format_status(rec)
    return StatusChange(
        attendance=rec,
        previous_status=previous_status,
        previous_session=previous_session,
        new_status=new_status,
        new_session=new_session,
    )
