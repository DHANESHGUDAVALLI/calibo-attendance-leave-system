import enum


class UserRole(str, enum.Enum):
    ADMIN = "ADMIN"
    TRAINER = "TRAINER"
    LEARNER = "LEARNER"


class BatchStatus(str, enum.Enum):
    ACTIVE = "ACTIVE"
    COMPLETED = "COMPLETED"
    INACTIVE = "INACTIVE"


class AssignmentStatus(str, enum.Enum):
    ACTIVE = "ACTIVE"
    SCHEDULED = "SCHEDULED"
    ENDED = "ENDED"


class HolidayScope(str, enum.Enum):
    ACADEMY = "ACADEMY"
    BATCH = "BATCH"


class LeaveType(str, enum.Enum):
    FULL_DAY = "FULL_DAY"
    HALF_DAY = "HALF_DAY"


class HalfDaySession(str, enum.Enum):
    FIRST_HALF = "FIRST_HALF"
    SECOND_HALF = "SECOND_HALF"


class LeaveStatus(str, enum.Enum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"
    REVOKED = "REVOKED"


class LeaveAction(str, enum.Enum):
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"
    REVOKED = "REVOKED"


class DayMode(str, enum.Enum):
    FULL_DAY = "FULL_DAY"
    HALF_DAY_LEAVE = "HALF_DAY_LEAVE"
    PARTIAL_DAY = "PARTIAL_DAY"
    # Explicit "no status recorded" state, used so a leave-driven row can be
    # restored without ever hard-deleting attendance history.
    UNMARKED = "UNMARKED"


class FullDayStatus(str, enum.Enum):
    PRESENT = "PRESENT"
    ABSENT = "ABSENT"
    LATE = "LATE"
    ON_LEAVE = "ON_LEAVE"


class HalfDayAttendanceStatus(str, enum.Enum):
    PRESENT = "PRESENT"
    ABSENT = "ABSENT"
    LATE = "LATE"


class AttendanceAuditAction(str, enum.Enum):
    INITIAL_MARK = "INITIAL_MARK"
    CORRECTION = "CORRECTION"
    LEAVE_APPLY = "LEAVE_APPLY"
    LEAVE_REVOKE = "LEAVE_REVOKE"
    ADMIN_OVERRIDE = "ADMIN_OVERRIDE"


class JobType(str, enum.Enum):
    BATCH_TRANSFER = "BATCH_TRANSFER"
    PENDING_LEAVE_REMINDER = "PENDING_LEAVE_REMINDER"


class JobStatus(str, enum.Enum):
    PENDING = "PENDING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class EmailStatus(str, enum.Enum):
    PENDING = "PENDING"
    SENT = "SENT"
    FAILED = "FAILED"
