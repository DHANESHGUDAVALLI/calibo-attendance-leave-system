"""Idempotent backfill for ``attendance_leave_links``.

Leaves approved before link tracking existed have no
:class:`~app.models.attendance.AttendanceLeaveLink`, so revoking them cannot
restore a provably-correct prior state. This tool never guesses:

* ``python -m app.db.backfill_leave_links`` (default) only reports.
* ``python -m app.db.backfill_leave_links --apply`` creates links **only** for
  days where the base state is provably "never marked" (the attendance row was
  created by the leave and has no prior mark audit). Every other day is reported
  as ``MANUAL_REVIEW`` and left untouched.
* Running it repeatedly never creates a duplicate link.
"""

import argparse
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.session import SessionLocal
from app.models.academy import Batch
from app.models.attendance import Attendance, AttendanceAuditLog, AttendanceLeaveLink
from app.models.enums import AttendanceAuditAction, DayMode, LeaveStatus
from app.models.leave import LeaveApplication
from app.services.attendance_state import EffectiveState, write_base_state
from app.services.calendar_service import get_working_days_in_range

PRIOR_MARK_ACTIONS = (
    AttendanceAuditAction.INITIAL_MARK,
    AttendanceAuditAction.CORRECTION,
    AttendanceAuditAction.ADMIN_OVERRIDE,
)

STATUS_OK = "OK"
STATUS_NO_ATTENDANCE = "NO_ATTENDANCE"
STATUS_SAFE = "SAFE_TO_CREATE"
STATUS_MANUAL = "MANUAL_REVIEW"


@dataclass
class BackfillEntry:
    leave_application_id: int
    learner_id: int
    batch_id: int
    attendance_date: date
    status: str
    detail: str | None = None


@dataclass
class BackfillReport:
    leaves_scanned: int = 0
    days_scanned: int = 0
    links_created: int = 0
    entries: list[BackfillEntry] = field(default_factory=list)

    def count(self, status: str) -> int:
        return sum(1 for e in self.entries if e.status == status)

    def summary(self) -> dict[str, int]:
        return {
            "leaves_scanned": self.leaves_scanned,
            "days_scanned": self.days_scanned,
            "links_created": self.links_created,
            "ok": self.count(STATUS_OK),
            "no_attendance": self.count(STATUS_NO_ATTENDANCE),
            "safe_to_create": self.count(STATUS_SAFE),
            "manual_review": self.count(STATUS_MANUAL),
        }


def _has_prior_mark(db: Session, attendance_id: int) -> bool:
    return bool(
        db.scalar(
            select(func.count(AttendanceAuditLog.id)).where(
                AttendanceAuditLog.attendance_id == attendance_id,
                AttendanceAuditLog.action_type.in_(PRIOR_MARK_ACTIONS),
            )
        )
    )


def _other_approved_leaves(db: Session, leave: LeaveApplication) -> int:
    return int(
        db.scalar(
            select(func.count(LeaveApplication.id)).where(
                LeaveApplication.id != leave.id,
                LeaveApplication.learner_id == leave.learner_id,
                LeaveApplication.batch_id == leave.batch_id,
                LeaveApplication.status == LeaveStatus.APPROVED,
                LeaveApplication.from_date <= leave.to_date,
                LeaveApplication.to_date >= leave.from_date,
            )
        )
        or 0
    )


def _process_day(
    db: Session, leave: LeaveApplication, target_date: date, apply: bool
) -> tuple[BackfillEntry, bool]:
    base = BackfillEntry(
        leave_application_id=leave.id,
        learner_id=leave.learner_id,
        batch_id=leave.batch_id,
        attendance_date=target_date,
        status=STATUS_NO_ATTENDANCE,
    )

    rec = db.scalar(
        select(Attendance).where(
            Attendance.learner_id == leave.learner_id,
            Attendance.batch_id == leave.batch_id,
            Attendance.attendance_date == target_date,
        )
    )
    if rec is None:
        base.detail = "no attendance row was ever created for this day"
        return base, False

    existing = db.scalar(
        select(AttendanceLeaveLink).where(
            AttendanceLeaveLink.attendance_id == rec.id,
            AttendanceLeaveLink.leave_application_id == leave.id,
        )
    )
    if existing is not None:
        base.status = STATUS_OK
        base.detail = "link already present"
        return base, False

    if _has_prior_mark(db, rec.id) or _other_approved_leaves(db, leave) > 0:
        base.status = STATUS_MANUAL
        base.detail = (
            "prior marks or overlapping leaves exist; the pre-leave state cannot be "
            "reconstructed without guessing — reconcile manually."
        )
        return base, False

    # Provably unmarked before the leave: no mark audit, no overlapping leave, and
    # the row is the one this application wrote.
    base.status = STATUS_SAFE
    base.detail = "no prior mark exists; base state is unambiguously UNMARKED"
    if not apply:
        return base, False

    db.add(
        AttendanceLeaveLink(
            attendance_id=rec.id,
            leave_application_id=leave.id,
            leave_session=leave.half_day_session if leave.leave_type.value == "HALF_DAY" else None,
            previous_day_mode=DayMode.UNMARKED,
            previous_full_day_status=None,
            previous_leave_session=None,
            previous_remaining_half_status=None,
            previous_leave_application_id=None,
            previous_marked_by=None,
            previous_marked_at=None,
            is_active=True,
        )
    )
    # Make the inferred pre-leave state explicit: the day was never marked.
    write_base_state(rec, EffectiveState(day_mode=DayMode.UNMARKED))
    db.flush()
    return base, True


def backfill_leave_links(db: Session, apply: bool = False) -> BackfillReport:
    report = BackfillReport()
    leaves = db.scalars(
        select(LeaveApplication)
        .where(LeaveApplication.status == LeaveStatus.APPROVED)
        .order_by(LeaveApplication.id.asc())
    ).all()
    report.leaves_scanned = len(leaves)

    for leave in leaves:
        batch = db.get(Batch, leave.batch_id)
        if batch is None:
            report.entries.append(
                BackfillEntry(
                    leave_application_id=leave.id,
                    learner_id=leave.learner_id,
                    batch_id=leave.batch_id,
                    attendance_date=leave.from_date,
                    status=STATUS_MANUAL,
                    detail="batch not found",
                )
            )
            continue
        for target_date in get_working_days_in_range(db, batch, leave.from_date, leave.to_date):
            report.days_scanned += 1
            entry, created = _process_day(db, leave, target_date, apply)
            report.entries.append(entry)
            if created:
                report.links_created += 1

    if apply:
        db.commit()
    else:
        db.rollback()
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="create links for provably-safe days (default is a dry run)",
    )
    args = parser.parse_args()

    with SessionLocal() as db:
        report = backfill_leave_links(db, apply=args.apply)

    print(("APPLIED" if args.apply else "DRY RUN") + " — summary:", report.summary())
    for entry in report.entries:
        if entry.status in (STATUS_MANUAL, STATUS_SAFE):
            print(
                f"  [{entry.status}] leave={entry.leave_application_id} "
                f"learner={entry.learner_id} date={entry.attendance_date} — {entry.detail}"
            )


if __name__ == "__main__":
    main()
