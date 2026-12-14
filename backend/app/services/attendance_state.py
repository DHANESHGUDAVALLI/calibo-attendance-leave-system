"""Attendance state helpers shared by every writer.

An ``attendance`` row stores two layers of information:

* The **base state** (``base_day_mode``, ``base_full_day_status``,
  ``base_leave_session``, ``base_remaining_half_status``,
  ``base_leave_application_id``, ``base_marked_by``, ``base_marked_at``): the day
  exactly as it would be **if no leave were approved**. Only non-leave writers
  (initial marking, corrections, admin overrides) change it.
* The **effective state** (``day_mode``, ``full_day_status``, ``leave_session``,
  ``remaining_half_status``, ``leave_application_id``): the view every report
  reads. It is recomputed from the base state plus the active leave links.

Keeping the two layers separate means a revocation always restores the *latest*
valid attendance state, even if the day was corrected by an Admin between two
leave approvals. ``base_day_mode`` is nullable only so rows written before this
mechanism existed can be initialised lazily (see
:func:`app.services.leave_attendance_sync.ensure_base_state`).

This module deliberately imports nothing from the leave/sync services, so every
writer can use it without an import cycle.
"""

from dataclasses import dataclass, replace
from datetime import datetime

from app.models.attendance import Attendance
from app.models.enums import (
    DayMode,
    FullDayStatus,
    HalfDayAttendanceStatus,
    HalfDaySession,
)

#: Full-day statuses that can be carried into the "remaining half" of a half-day leave.
CARRYABLE_FULL_DAY_STATUSES = (
    FullDayStatus.PRESENT,
    FullDayStatus.LATE,
    FullDayStatus.ABSENT,
)


@dataclass(frozen=True)
class EffectiveState:
    """One complete attendance state (base or effective)."""

    day_mode: DayMode

    full_day_status: FullDayStatus | None = None
    leave_session: HalfDaySession | None = None
    remaining_half_status: HalfDayAttendanceStatus | None = None
    leave_application_id: int | None = None


UNMARKED_STATE = EffectiveState(day_mode=DayMode.UNMARKED)


def format_status(rec: Attendance) -> tuple[str | None, str | None]:
    """Audit-log ``(status, session)`` pair for a row; null-safe for every day mode."""
    if rec.day_mode == DayMode.UNMARKED:
        return None, None
    if rec.day_mode == DayMode.FULL_DAY:
        return (rec.full_day_status.value if rec.full_day_status else None), None
    rem = rec.remaining_half_status.value if rec.remaining_half_status else "UNMARKED"
    sess = rec.leave_session.value if rec.leave_session else None
    if rec.day_mode == DayMode.PARTIAL_DAY:
        return f"PARTIAL_DAY+{rem}", sess
    return f"HALF_DAY_LEAVE+{rem}", sess


def current_state(rec: Attendance) -> EffectiveState:
    """The row's currently stored (effective) state."""
    return EffectiveState(
        day_mode=rec.day_mode,
        full_day_status=rec.full_day_status,
        leave_session=rec.leave_session,
        remaining_half_status=rec.remaining_half_status,
        leave_application_id=rec.leave_application_id,
    )


def write_effective_state(rec: Attendance, state: EffectiveState) -> None:
    """Replace the row's effective (derived) state."""
    rec.day_mode = state.day_mode
    rec.full_day_status = state.full_day_status
    rec.leave_session = state.leave_session
    rec.remaining_half_status = state.remaining_half_status
    rec.leave_application_id = state.leave_application_id


def base_state_of(rec: Attendance) -> EffectiveState | None:
    """The row's base state, or ``None`` for legacy rows that predate it."""
    if rec.base_day_mode is None:
        return None
    return EffectiveState(
        day_mode=rec.base_day_mode,
        full_day_status=rec.base_full_day_status,
        leave_session=rec.base_leave_session,
        remaining_half_status=rec.base_remaining_half_status,
        leave_application_id=rec.base_leave_application_id,
    )


def write_base_state(rec: Attendance, state: EffectiveState) -> None:
    """Replace the row's base state (the day as if no leave were approved)."""
    rec.base_day_mode = state.day_mode
    rec.base_full_day_status = state.full_day_status
    rec.base_leave_session = state.leave_session
    rec.base_remaining_half_status = state.remaining_half_status
    rec.base_leave_application_id = state.leave_application_id


def set_base_state(
    rec: Attendance,
    state: EffectiveState,
    actor_id: int | None,
    marked_at: datetime,
) -> None:
    """Persist a non-leave change as the new base state, with its provenance."""
    write_base_state(rec, state)
    rec.base_marked_by = actor_id
    rec.base_marked_at = marked_at


def apply_remaining_half_to_base(
    base: EffectiveState,
    status: HalfDayAttendanceStatus,
) -> EffectiveState:
    """Return the base state after changing the half that leave does not cover.

    A base that is already ``PARTIAL_DAY`` keeps its shape. Any other base becomes
    ``PARTIAL_DAY``: after the leave is revoked only one half carries a recorded
    status, which is exactly what ``PARTIAL_DAY`` represents (the other half is
    counted as not attended). This keeps the correction instead of dropping it
    back to a stale whole-day snapshot.
    """
    if base.day_mode == DayMode.PARTIAL_DAY:
        return replace(base, remaining_half_status=status)
    return EffectiveState(day_mode=DayMode.PARTIAL_DAY, remaining_half_status=status)
