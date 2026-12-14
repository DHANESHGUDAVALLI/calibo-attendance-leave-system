from dataclasses import dataclass
from datetime import date
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.academy import Batch, LearnerBatch
from app.models.attendance import Attendance
from app.models.enums import DayMode, FullDayStatus, HalfDayAttendanceStatus
from app.services.calendar_service import get_working_days_in_range


@dataclass
class DaySplit:
    """Fractional split of one learner-day across the five reportable buckets.

    The invariant ``present + late + absent + on_leave + unmarked == 1.0`` always
    holds, so daily reports, dashboards and cumulative metrics can never disagree
    about how many learner-days a row represents.
    """

    present: float = 0.0
    late: float = 0.0
    absent: float = 0.0
    on_leave: float = 0.0
    unmarked: float = 0.0

    @property
    def total(self) -> float:
        return self.present + self.late + self.absent + self.on_leave + self.unmarked

    @property
    def attended(self) -> float:
        return self.present + self.late

    @property
    def countable(self) -> float:
        """Day fraction that counts toward the attendance percentage (leave excluded)."""
        return 1.0 - self.on_leave


@dataclass
class DayTotals:
    """Aggregate of many :class:`DaySplit` values for a single calendar day."""

    present: float = 0.0
    late: float = 0.0
    absent: float = 0.0
    on_leave: float = 0.0
    unmarked: float = 0.0

    def add(self, split: DaySplit) -> None:
        self.present += split.present
        self.late += split.late
        self.absent += split.absent
        self.on_leave += split.on_leave
        self.unmarked += split.unmarked

    @property
    def total(self) -> float:
        return self.present + self.late + self.absent + self.on_leave + self.unmarked

    @property
    def absent_inclusive(self) -> float:
        """Explicitly absent plus never-marked learner-days (matches the metrics rule)."""
        return self.absent + self.unmarked

    def as_dict(self) -> dict[str, float]:
        return {
            "present": self.present,
            "late": self.late,
            "absent": self.absent,
            "on_leave": self.on_leave,
            "unmarked": self.unmarked,
            "absent_inclusive": self.absent_inclusive,
            "total": self.total,
        }


def daily_split(rec: "Attendance | None") -> DaySplit:
    """Classify one attendance row (or its absence) into fractional buckets.

    ``None`` and ``DayMode.UNMARKED`` both mean "no status was ever recorded".
    """
    if rec is None or rec.day_mode == DayMode.UNMARKED:
        return DaySplit(unmarked=1.0)

    if rec.day_mode == DayMode.FULL_DAY:
        status = rec.full_day_status
        if status == FullDayStatus.PRESENT:
            return DaySplit(present=1.0)
        if status == FullDayStatus.LATE:
            return DaySplit(late=1.0)
        if status == FullDayStatus.ON_LEAVE:
            return DaySplit(on_leave=1.0)
        if status == FullDayStatus.ABSENT:
            return DaySplit(absent=1.0)
        return DaySplit(unmarked=1.0)

    if rec.day_mode == DayMode.HALF_DAY_LEAVE:
        remaining = rec.remaining_half_status
        if remaining == HalfDayAttendanceStatus.PRESENT:
            return DaySplit(present=0.5, on_leave=0.5)
        if remaining == HalfDayAttendanceStatus.LATE:
            return DaySplit(late=0.5, on_leave=0.5)
        if remaining == HalfDayAttendanceStatus.ABSENT:
            return DaySplit(absent=0.5, on_leave=0.5)
        return DaySplit(unmarked=0.5, on_leave=0.5)

    if rec.day_mode == DayMode.PARTIAL_DAY:
        remaining = rec.remaining_half_status
        if remaining == HalfDayAttendanceStatus.PRESENT:
            return DaySplit(present=0.5, absent=0.5)
        if remaining == HalfDayAttendanceStatus.LATE:
            return DaySplit(late=0.5, absent=0.5)
        # ABSENT or an unset half: the whole day is not attended, no leave involved.
        return DaySplit(absent=1.0)

    return DaySplit(unmarked=1.0)


def summarize_day(records: list["Attendance"] | None, learner_count: int | None = None) -> DayTotals:
    """Aggregate attendance rows for one day.

    When ``learner_count`` is supplied, learners with no row at all are added to
    the ``unmarked`` bucket so the totals always reconcile to the roster size.
    """
    records = records or []
    totals = DayTotals()
    for rec in records:
        totals.add(daily_split(rec))
    if learner_count is not None and learner_count > len(records):
        totals.unmarked += float(learner_count - len(records))
    return totals


def describe_attendance_status(rec: "Attendance | None") -> str:
    """Null-safe human label for a row, used by reports and the learner calendar."""
    if rec is None or rec.day_mode == DayMode.UNMARKED:
        return "UNMARKED"
    if rec.day_mode == DayMode.FULL_DAY:
        return rec.full_day_status.value if rec.full_day_status else "UNMARKED"
    session = rec.leave_session.value if rec.leave_session else "UNKNOWN"
    remaining = rec.remaining_half_status.value if rec.remaining_half_status else "UNMARKED"
    if rec.day_mode == DayMode.HALF_DAY_LEAVE:
        return f"HALF_DAY_LEAVE ({session}) + {remaining}"
    return f"PARTIAL_DAY ({remaining})"


@dataclass
class AttendanceMetrics:
    total_working_days: float
    countable_working_days: float
    present_days: float
    late_days: float
    absent_days: float
    approved_full_leave_days: float
    approved_half_leave_days: float
    approved_leave_days: float
    attended_days: float
    percentage: float | None

    @property
    def percentage_display(self) -> str:
        if self.percentage is None:
            return "N/A"
        return f"{self.percentage:.2f}%"


def calculate_learner_assignment_metrics(
    db: Session,
    assignment: LearnerBatch,
    batch: Batch,
    period_start: date | None = None,
    period_end: date | None = None,
    as_of_date: date | None = None,
) -> AttendanceMetrics:
    today = as_of_date or date.today()

    eff_start = assignment.effective_start_date
    if batch.start_date > eff_start:
        eff_start = batch.start_date
    if period_start and period_start > eff_start:
        eff_start = period_start

    eff_end = today
    if assignment.effective_end_date and assignment.effective_end_date < eff_end:
        eff_end = assignment.effective_end_date
    if batch.end_date < eff_end:
        eff_end = batch.end_date
    if period_end and period_end < eff_end:
        eff_end = period_end

    if eff_end < eff_start:
        return AttendanceMetrics(0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, None)

    working_days = get_working_days_in_range(db, batch, eff_start, eff_end)
    if not working_days:
        return AttendanceMetrics(0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, None)

    records = db.scalars(
        select(Attendance).where(
            Attendance.learner_id == assignment.learner_id,
            Attendance.batch_id == assignment.batch_id,
            Attendance.attendance_date >= eff_start,
            Attendance.attendance_date <= eff_end,
        )
    ).all()
    att_by_date = {r.attendance_date: r for r in records}

    total_working = float(len(working_days))
    countable = 0.0
    present = 0.0
    late = 0.0
    absent = 0.0
    full_leave = 0.0
    half_leave = 0.0

    for d in working_days:
        # Single source of truth for reading a row: identical to the daily reports.
        split = daily_split(att_by_date.get(d))
        present += split.present
        late += split.late
        # Unmarked working days up to today count as not attended.
        absent += split.absent + split.unmarked
        countable += split.countable
        if split.on_leave >= 1.0:
            full_leave += 1.0
        elif split.on_leave > 0.0:
            half_leave += split.on_leave

    attended = present + late
    approved_leave = full_leave + half_leave
    pct = (attended / countable) * 100.0 if countable > 0 else None

    return AttendanceMetrics(
        total_working_days=total_working,
        countable_working_days=countable,
        present_days=present,
        late_days=late,
        absent_days=absent,
        approved_full_leave_days=full_leave,
        approved_half_leave_days=half_leave,
        approved_leave_days=approved_leave,
        attended_days=attended,
        percentage=pct,
    )


def aggregate_weighted_metrics(items: list[AttendanceMetrics]) -> tuple[float, float, float | None]:
    total_attended = sum(m.attended_days for m in items)
    total_countable = sum(m.countable_working_days for m in items)
    pct = (total_attended / total_countable) * 100.0 if total_countable > 0 else None
    return total_attended, total_countable, pct
