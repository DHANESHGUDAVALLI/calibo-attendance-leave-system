from datetime import date, datetime
from typing import Any
from pydantic import BaseModel, EmailStr, Field

from app.models.enums import AssignmentStatus, BatchStatus, HolidayScope


class CourseCreate(BaseModel):
    course_code: str = Field(..., min_length=2, max_length=50)
    course_name: str = Field(..., min_length=2, max_length=200)
    description: str | None = None


class CourseUpdate(BaseModel):
    course_name: str | None = Field(default=None, min_length=2, max_length=200)
    description: str | None = None


class CourseOut(BaseModel):
    id: int
    course_code: str
    course_name: str
    description: str | None
    is_active: bool


class BatchCreate(BaseModel):
    batch_name: str = Field(..., min_length=2, max_length=200)
    course_id: int
    start_date: date
    end_date: date
    weekly_off_override: list[int] | None = None


class BatchUpdate(BaseModel):
    batch_name: str | None = Field(default=None, min_length=2, max_length=200)
    course_id: int | None = None
    start_date: date | None = None
    end_date: date | None = None
    status: BatchStatus | None = None
    weekly_off_override: list[int] | None = None


class BatchOut(BaseModel):
    id: int
    batch_code: str
    batch_name: str
    course_id: int
    course_name: str
    start_date: date
    end_date: date
    status: BatchStatus
    weekly_off_override: list[int] | None
    trainer_names: list[str] = []
    learner_count: int = 0


class TrainerCreate(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=200)
    email: EmailStr
    username: str = Field(..., min_length=3, max_length=100)
    mobile_number: str = Field(..., min_length=6, max_length=30)
    temporary_password: str | None = Field(default=None, min_length=8)
    batch_ids: list[int] = []


class TrainerUpdate(BaseModel):
    full_name: str | None = Field(default=None, min_length=2, max_length=200)
    mobile_number: str | None = Field(default=None, min_length=6, max_length=30)


class TrainerOut(BaseModel):
    id: int
    user_id: int
    trainer_code: str
    full_name: str
    email: EmailStr
    username: str
    mobile_number: str
    is_active: bool
    assigned_batches: list[dict[str, Any]] = []


class TrainerProvisionedOut(TrainerOut):
    """Provisioning response: the temporary password is returned exactly once.

    It is never persisted in plaintext and never returned by any other endpoint.
    """

    temporary_password: str


class LearnerCreate(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=200)
    email: EmailStr
    username: str = Field(..., min_length=3, max_length=100)
    mobile_number: str = Field(..., min_length=6, max_length=30)
    joining_date: date
    batch_id: int
    temporary_password: str | None = Field(default=None, min_length=8)


class LearnerUpdate(BaseModel):
    full_name: str | None = Field(default=None, min_length=2, max_length=200)
    mobile_number: str | None = Field(default=None, min_length=6, max_length=30)
    joining_date: date | None = None


class LearnerOut(BaseModel):
    id: int
    user_id: int
    learner_code: str
    full_name: str
    email: EmailStr
    username: str
    mobile_number: str
    joining_date: date
    is_active: bool
    active_batch_id: int | None = None
    active_batch_name: str | None = None
    active_course_name: str | None = None


class LearnerProvisionedOut(LearnerOut):
    """Provisioning response: the temporary password is returned exactly once.

    It is never persisted in plaintext and never returned by any other endpoint.
    """

    temporary_password: str


class AssignTrainersRequest(BaseModel):
    trainer_ids: list[int]


class TransferBatchRequest(BaseModel):
    target_batch_id: int
    effective_date: date


class LearnerBatchHistoryOut(BaseModel):
    id: int
    batch_id: int
    batch_name: str
    course_id: int
    course_name: str
    effective_start_date: date
    effective_end_date: date | None
    status: AssignmentStatus


class AdminResetPasswordRequest(BaseModel):
    temporary_password: str = Field(..., min_length=8)


class AdminPasswordResetOut(BaseModel):
    """Reset response: the temporary password is returned exactly once."""

    message: str
    temporary_password: str


class SystemSettingsPayload(BaseModel):
    leave_approval_authority: str = Field(..., pattern="^(ADMIN_ONLY|TRAINER_ENABLED)$")
    past_leave_max_days: int = Field(..., ge=0, le=365)
    trainer_correction_days: int = Field(..., ge=0, le=90)
    default_weekly_offs: list[int]
    pending_leave_reminder_hours: int = Field(..., ge=1, le=720)
    email_notification_preferences: dict[str, bool]


class HolidayCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=200)
    holiday_date: date
    scope: HolidayScope
    batch_id: int | None = None
    description: str | None = None
    confirmed: bool = False


class HolidayUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=200)
    description: str | None = None
    confirmed: bool = False


class HolidayOut(BaseModel):
    id: int
    name: str
    holiday_date: date
    scope: HolidayScope
    batch_id: int | None
    batch_name: str | None = None
    description: str | None
    is_active: bool


class HolidayImpactOut(BaseModel):
    affected_attendance_count: int
    affected_leave_count: int
    requires_confirmation: bool
