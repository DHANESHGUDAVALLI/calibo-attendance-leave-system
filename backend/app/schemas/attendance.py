from datetime import date, datetime
from pydantic import BaseModel, Field, model_validator

from app.models.enums import (
    AttendanceAuditAction,
    DayMode,
    FullDayStatus,
    HalfDayAttendanceStatus,
    HalfDaySession,
)


class AttendanceSheetLearnerRow(BaseModel):
    learner_id: int
    learner_code: str
    full_name: str
    day_mode: DayMode | None = None
    full_day_status: FullDayStatus | None = None
    leave_session: HalfDaySession | None = None
    remaining_half_status: HalfDayAttendanceStatus | None = None
    is_leave_locked: bool = False
    can_edit: bool = True


class AttendanceMarkItem(BaseModel):
    learner_id: int
    full_day_status: FullDayStatus | None = None
    remaining_half_status: HalfDayAttendanceStatus | None = None
    reason: str | None = None


class BulkAttendanceMarkRequest(BaseModel):
    batch_id: int
    attendance_date: date
    items: list[AttendanceMarkItem] = Field(..., min_length=1)

    @model_validator(mode="after")
    def _reject_duplicate_learners(self) -> "BulkAttendanceMarkRequest":
        seen: set[int] = set()
        duplicates: list[int] = []
        for item in self.items:
            if item.learner_id in seen and item.learner_id not in duplicates:
                duplicates.append(item.learner_id)
            seen.add(item.learner_id)
        if duplicates:
            raise ValueError(
                "Duplicate learner_id values are not allowed in attendance items: "
                + ", ".join(str(learner_id) for learner_id in duplicates)
            )
        return self


class AdminOverrideAttendanceRequest(BaseModel):
    learner_id: int
    batch_id: int
    attendance_date: date
    day_mode: DayMode
    full_day_status: FullDayStatus | None = None
    leave_session: HalfDaySession | None = None
    remaining_half_status: HalfDayAttendanceStatus | None = None
    reason: str = Field(..., min_length=3)

    @model_validator(mode="after")
    def _validate_status_combination(self) -> "AdminOverrideAttendanceRequest":
        """Reject impossible status combinations at the API boundary."""
        if self.day_mode == DayMode.FULL_DAY:
            if self.full_day_status is None:
                raise ValueError("full_day_status is required when day_mode is FULL_DAY.")
            if self.leave_session is not None or self.remaining_half_status is not None:
                raise ValueError(
                    "leave_session and remaining_half_status are not allowed when day_mode is FULL_DAY."
                )
        elif self.day_mode == DayMode.HALF_DAY_LEAVE:
            if self.leave_session is None:
                raise ValueError("leave_session is required when day_mode is HALF_DAY_LEAVE.")
            if self.full_day_status is not None:
                raise ValueError("full_day_status is not allowed when day_mode is HALF_DAY_LEAVE.")
        elif self.day_mode == DayMode.PARTIAL_DAY:
            if self.remaining_half_status is None:
                raise ValueError(
                    "remaining_half_status is required when day_mode is PARTIAL_DAY "
                    "(one half attended, the other half absent)."
                )
            if self.full_day_status is not None or self.leave_session is not None:
                raise ValueError(
                    "full_day_status and leave_session are not allowed when day_mode is PARTIAL_DAY."
                )
        elif self.day_mode == DayMode.UNMARKED:
            if any(
                value is not None
                for value in (self.full_day_status, self.leave_session, self.remaining_half_status)
            ):
                raise ValueError("No status may be supplied when day_mode is UNMARKED.")
        return self


class AttendanceAuditOut(BaseModel):
    id: int
    learner_id: int
    learner_name: str
    batch_id: int
    batch_name: str
    attendance_date: date
    action_type: AttendanceAuditAction
    previous_status: str | None
    new_status: str | None
    previous_session: str | None
    new_session: str | None
    reason: str | None
    actor_id: int | None
    actor_role: str
    created_at: datetime


class CalendarDayItem(BaseModel):
    date: date
    status: str  # PRESENT, ABSENT, LATE, ON_LEAVE, HALF_DAY_LEAVE, HOLIDAY, WEEKLY_OFF, UNMARKED, FUTURE
    leave_session: HalfDaySession | None = None
    remaining_half_status: HalfDayAttendanceStatus | None = None
    holiday_name: str | None = None


class LearnerAttendanceSummaryOut(BaseModel):
    batch_id: int
    batch_name: str
    course_name: str
    effective_start_date: date
    effective_end_date: date | None
    total_working_days: float
    countable_working_days: float
    present_days: float
    late_days: float
    absent_days: float
    approved_full_leave_days: float
    approved_half_leave_days: float
    approved_leave_days: float
    percentage: float | None
    percentage_display: str
    calendar_days: list[CalendarDayItem] = []
