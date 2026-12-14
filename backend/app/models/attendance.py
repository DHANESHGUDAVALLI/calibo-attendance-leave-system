from datetime import date, datetime
from sqlalchemy import Boolean, Date, DateTime, Enum, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, utcnow
from app.models.enums import AttendanceAuditAction, DayMode, FullDayStatus, HalfDayAttendanceStatus, HalfDaySession


class Attendance(Base, TimestampMixin):
    __tablename__ = "attendance"
    __table_args__ = (
        UniqueConstraint("learner_id", "batch_id", "attendance_date", name="uq_attendance_learner_batch_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    learner_id: Mapped[int] = mapped_column(ForeignKey("learners.id", ondelete="CASCADE"), nullable=False, index=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("batches.id", ondelete="CASCADE"), nullable=False, index=True)
    attendance_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)

    day_mode: Mapped[DayMode] = mapped_column(Enum(DayMode, native_enum=False), default=DayMode.FULL_DAY, nullable=False)
    full_day_status: Mapped[FullDayStatus | None] = mapped_column(Enum(FullDayStatus, native_enum=False), nullable=True)

    leave_session: Mapped[HalfDaySession | None] = mapped_column(Enum(HalfDaySession, native_enum=False), nullable=True)
    remaining_half_status: Mapped[HalfDayAttendanceStatus | None] = mapped_column(
        Enum(HalfDayAttendanceStatus, native_enum=False), nullable=True
    )

    leave_application_id: Mapped[int | None] = mapped_column(
        ForeignKey("leave_applications.id", ondelete="SET NULL"), nullable=True
    )
    marked_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    marked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    # --- Base state -------------------------------------------------------
    # The day exactly as it would be *without* any approved leave. Non-leave
    # writers (marking, corrections, admin overrides) own these columns; leave
    # approvals only rewrite the effective state above. ``base_day_mode`` is
    # nullable so rows created before this mechanism can be initialised lazily.
    base_day_mode: Mapped[DayMode | None] = mapped_column(
        Enum(DayMode, native_enum=False), nullable=True
    )
    base_full_day_status: Mapped[FullDayStatus | None] = mapped_column(
        Enum(FullDayStatus, native_enum=False), nullable=True
    )
    base_leave_session: Mapped[HalfDaySession | None] = mapped_column(
        Enum(HalfDaySession, native_enum=False), nullable=True
    )
    base_remaining_half_status: Mapped[HalfDayAttendanceStatus | None] = mapped_column(
        Enum(HalfDayAttendanceStatus, native_enum=False), nullable=True
    )
    # Plain integer on purpose: the pointer is historical and must survive even if
    # the referenced application is ever removed from the attendance link chain.
    base_leave_application_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    base_marked_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    base_marked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    learner: Mapped["Learner"] = relationship()
    batch: Mapped["Batch"] = relationship()


class AttendanceAuditLog(Base):
    __tablename__ = "attendance_audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    attendance_id: Mapped[int | None] = mapped_column(
        ForeignKey("attendance.id", ondelete="SET NULL"), nullable=True, index=True
    )
    learner_id: Mapped[int] = mapped_column(ForeignKey("learners.id", ondelete="CASCADE"), nullable=False, index=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("batches.id", ondelete="CASCADE"), nullable=False, index=True)
    attendance_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    action_type: Mapped[AttendanceAuditAction] = mapped_column(
        Enum(AttendanceAuditAction, native_enum=False), nullable=False
    )
    previous_status: Mapped[str | None] = mapped_column(String(50), nullable=True)
    new_status: Mapped[str | None] = mapped_column(String(50), nullable=True)
    previous_session: Mapped[str | None] = mapped_column(String(50), nullable=True)
    new_session: Mapped[str | None] = mapped_column(String(50), nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    actor_role: Mapped[str] = mapped_column(String(30), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)


class AttendanceLeaveLink(Base):
    """Authoritative record of a leave application's effect on one attendance day.

    The ``attendance`` row is a *derived view*: it is recomputed from the active
    links, so two approved half-day leaves on the same date can coexist without
    either application being overwritten and without any hard deletion.

    ``previous_*`` columns freeze the attendance state that existed immediately
    before the approval. They are retained as an audit trail; the authoritative
    restore source is the ``base_*`` state on the attendance row, so progress made
    between two approvals (for example an Admin correction) is never lost.
    """

    __tablename__ = "attendance_leave_links"
    __table_args__ = (
        UniqueConstraint(
            "attendance_id", "leave_application_id", name="uq_attendance_leave_link"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    attendance_id: Mapped[int | None] = mapped_column(
        ForeignKey("attendance.id", ondelete="SET NULL"), nullable=True, index=True
    )
    leave_application_id: Mapped[int] = mapped_column(
        ForeignKey("leave_applications.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    # NULL means the application covers the whole day.
    leave_session: Mapped[HalfDaySession | None] = mapped_column(
        Enum(HalfDaySession, native_enum=False), nullable=True
    )

    previous_day_mode: Mapped[DayMode | None] = mapped_column(
        Enum(DayMode, native_enum=False), nullable=True
    )
    previous_full_day_status: Mapped[FullDayStatus | None] = mapped_column(
        Enum(FullDayStatus, native_enum=False), nullable=True
    )
    previous_leave_session: Mapped[HalfDaySession | None] = mapped_column(
        Enum(HalfDaySession, native_enum=False), nullable=True
    )
    previous_remaining_half_status: Mapped[HalfDayAttendanceStatus | None] = mapped_column(
        Enum(HalfDayAttendanceStatus, native_enum=False), nullable=True
    )
    previous_leave_application_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    previous_marked_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    previous_marked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    deactivated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
