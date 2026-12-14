from datetime import date, datetime
from pydantic import BaseModel, EmailStr, Field

from app.models.enums import UserRole


class LoginRequest(BaseModel):
    identifier: str = Field(..., min_length=1, description="Email or username")
    password: str = Field(..., min_length=1)


class UserSummary(BaseModel):
    id: int
    email: EmailStr
    username: str
    role: UserRole
    is_active: bool
    must_change_password: bool
    full_name: str | None = None
    code: str | None = None
    batch_id: int | None = None
    batch_name: str | None = None
    course_name: str | None = None
    joining_date: date | None = None


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserSummary


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(..., min_length=1)
    new_password: str = Field(..., min_length=8)


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    email: EmailStr
    token_or_otp: str = Field(..., min_length=4)
    new_password: str = Field(..., min_length=8)


class MessageResponse(BaseModel):
    message: str


class SecurityAuditOut(BaseModel):
    id: int
    user_id: int | None
    event_type: str
    ip_address: str | None
    details: dict | None
    created_at: datetime
