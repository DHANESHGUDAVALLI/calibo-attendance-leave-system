from datetime import date, datetime
from sqlalchemy import Date, DateTime, Enum, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, utcnow
from app.models.enums import HalfDaySession, LeaveAction, LeaveStatus, LeaveType


class LeaveApplication(Base, TimestampMixin):
    __tablename__ = "leave_applications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    learner_id: Mapped[int] = mapped_column(ForeignKey("learners.id", ondelete="CASCADE"), nullable=False, index=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("batches.id", ondelete="CASCADE"), nullable=False, index=True)
    leave_type: Mapped[LeaveType] = mapped_column(Enum(LeaveType, native_enum=False), nullable=False)
    half_day_session: Mapped[HalfDaySession | None] = mapped_column(
        Enum(HalfDaySession, native_enum=False), nullable=True
    )
    from_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    to_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[LeaveStatus] = mapped_column(
        Enum(LeaveStatus, native_enum=False), default=LeaveStatus.PENDING, nullable=False, index=True
    )
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    learner: Mapped["Learner"] = relationship()
    batch: Mapped["Batch"] = relationship()
    documents: Mapped[list["LeaveDocument"]] = relationship(back_populates="leave_application")
    approvals: Mapped[list["LeaveApproval"]] = relationship(back_populates="leave_application")


class LeaveDocument(Base):
    __tablename__ = "leave_documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    leave_application_id: Mapped[int] = mapped_column(
        ForeignKey("leave_applications.id", ondelete="CASCADE"), nullable=False, index=True
    )
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(100), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    s3_key: Mapped[str] = mapped_column(String(512), unique=True, nullable=False)
    uploaded_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    leave_application: Mapped["LeaveApplication"] = relationship(back_populates="documents")


class LeaveApproval(Base):
    __tablename__ = "leave_approvals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    leave_application_id: Mapped[int] = mapped_column(
        ForeignKey("leave_applications.id", ondelete="CASCADE"), nullable=False, index=True
    )
    action: Mapped[LeaveAction] = mapped_column(Enum(LeaveAction, native_enum=False), nullable=False)
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    actor_role: Mapped[str] = mapped_column(String(30), nullable=False)
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    leave_application: Mapped["LeaveApplication"] = relationship(back_populates="approvals")
