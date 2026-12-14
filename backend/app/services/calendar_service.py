from datetime import date, timedelta
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.academy import Batch
from app.models.attendance import Attendance
from app.models.calendar import Holiday, SystemSetting
from app.models.enums import HolidayScope, LeaveStatus
from app.models.leave import LeaveApplication


def get_setting_value(db: Session, key: str, default: dict) -> dict:
    row = db.scalar(select(SystemSetting).where(SystemSetting.key == key))
    return row.value if row else default


def get_batch_weekly_offs(db: Session, batch: Batch) -> set[int]:
    if batch.weekly_off_override is not None:
        return set(batch.weekly_off_override)
    default_cfg = get_setting_value(db, "default_weekly_offs", {"weekdays": [5, 6]})
    return set(default_cfg.get("weekdays", [5, 6]))


def get_active_holidays_map(
    db: Session,
    batch_id: int,
    start_date: date,
    end_date: date,
) -> dict[date, Holiday]:
    rows = db.scalars(
        select(Holiday).where(
            Holiday.is_active.is_(True),
            Holiday.holiday_date >= start_date,
            Holiday.holiday_date <= end_date,
            (Holiday.scope == HolidayScope.ACADEMY)
            | ((Holiday.scope == HolidayScope.BATCH) & (Holiday.batch_id == batch_id)),
        )
    ).all()
    # Batch-specific holiday takes precedence if both exist on the same date
    result: dict[date, Holiday] = {}
    for h in rows:
        if h.holiday_date not in result or h.scope == HolidayScope.BATCH:
            result[h.holiday_date] = h
    return result


def is_working_day(db: Session, batch: Batch, target_date: date) -> tuple[bool, str | None]:
    weekly_offs = get_batch_weekly_offs(db, batch)
    if target_date.weekday() in weekly_offs:
        return False, "Weekly non-working day"
    holidays = get_active_holidays_map(db, batch.id, target_date, target_date)
    if target_date in holidays:
        return False, f"Holiday: {holidays[target_date].name}"
    return True, None


def get_working_days_in_range(db: Session, batch: Batch, start_date: date, end_date: date) -> list[date]:
    if end_date < start_date:
        return []
    weekly_offs = get_batch_weekly_offs(db, batch)
    holidays = get_active_holidays_map(db, batch.id, start_date, end_date)
    days: list[date] = []
    cur = start_date
    while cur <= end_date:
        if cur.weekday() not in weekly_offs and cur not in holidays:
            days.append(cur)
        cur += timedelta(days=1)
    return days


def preview_holiday_impact(
    db: Session,
    holiday_date: date,
    scope: HolidayScope,
    batch_id: int | None,
) -> tuple[int, int]:
    att_query = select(Attendance).where(Attendance.attendance_date == holiday_date)
    leave_query = select(LeaveApplication).where(
        LeaveApplication.from_date <= holiday_date,
        LeaveApplication.to_date >= holiday_date,
        LeaveApplication.status.in_([LeaveStatus.PENDING, LeaveStatus.APPROVED]),
    )
    if scope == HolidayScope.BATCH and batch_id is not None:
        att_query = att_query.where(Attendance.batch_id == batch_id)
        leave_query = leave_query.where(LeaveApplication.batch_id == batch_id)

    att_count = len(db.scalars(att_query).all())
    leave_count = len(db.scalars(leave_query).all())
    return att_count, leave_count
