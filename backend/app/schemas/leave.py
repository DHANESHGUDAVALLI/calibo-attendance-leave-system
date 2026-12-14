from datetime import date, datetime
from pydantic import BaseModel, Field

from app.models.enums import HalfDaySession, LeaveAction, LeaveStatus, LeaveType


class LeaveDecisionRequest(BaseModel):
    remarks: str | None = None


class LeaveRevokeRequest(BaseModel):
    reason: str = Field(..., min_length=3)


class LeaveDocumentOut(BaseModel):
    id: int
    original_filename: str
    mime_type: str
    file_size_bytes: int
    created_at: datetime


class LeaveApprovalOut(BaseModel):
    id: int
    action: LeaveAction
    actor_id: int | None
    actor_role: str
    remarks: str | None
    created_at: datetime


class LeaveApplicationOut(BaseModel):
    id: int
    learner_id: int
    learner_code: str
    learner_name: str
    batch_id: int
    batch_name: str
    leave_type: LeaveType
    half_day_session: HalfDaySession | None
    from_date: date
    to_date: date
    working_days_count: float
    reason: str
    status: LeaveStatus
    submitted_at: datetime
    documents: list[LeaveDocumentOut] = []
    approvals: list[LeaveApprovalOut] = []
