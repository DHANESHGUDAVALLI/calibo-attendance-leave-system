from datetime import date, timedelta
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_roles
from app.db.session import get_db
from app.models.academy import Batch, Course, Learner, LearnerBatch, Trainer, TrainerBatch
from app.models.attendance import Attendance, AttendanceAuditLog
from app.models.enums import DayMode, FullDayStatus, UserRole
from app.models.user import User
from app.schemas.attendance import (
    AdminOverrideAttendanceRequest,
    AttendanceAuditOut,
    AttendanceSheetLearnerRow,
    BulkAttendanceMarkRequest,
    CalendarDayItem,
    LearnerAttendanceSummaryOut,
)
from app.services.attendance_calc_service import calculate_learner_assignment_metrics
from app.services.attendance_service import (
    admin_override_attendance,
    assert_trainer_assigned_to_batch,
    mark_batch_attendance,
)
from app.services.calendar_service import get_active_holidays_map, get_batch_weekly_offs

router = APIRouter(prefix="/attendance", tags=["Attendance"])


@router.get("/trainer/batches")
def list_trainer_batches(
    current_user: User = Depends(require_roles(UserRole.TRAINER)),
    db: Session = Depends(get_db),
) -> list[dict]:
    trainer = db.scalar(select(Trainer).where(Trainer.user_id == current_user.id))
    if not trainer:
        return []
    links = db.scalars(
        select(TrainerBatch).where(TrainerBatch.trainer_id == trainer.id, TrainerBatch.is_active.is_(True))
    ).all()
    out = []
    for l in links:
        b = db.get(Batch, l.batch_id)
        if b:
            c = db.get(Course, b.course_id)
            out.append(
                {
                    "id": b.id,
                    "batch_code": b.batch_code,
                    "batch_name": b.batch_name,
                    "course_name": c.course_name if c else "",
                    "start_date": b.start_date,
                    "end_date": b.end_date,
                    "status": b.status.value,
                }
            )
    return out


@router.get("/sheet", response_model=list[AttendanceSheetLearnerRow])
def get_attendance_sheet(
    batch_id: int,
    attendance_date: date,
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.TRAINER)),
    db: Session = Depends(get_db),
) -> list[AttendanceSheetLearnerRow]:
    if current_user.role == UserRole.TRAINER:
        assert_trainer_assigned_to_batch(db, current_user, batch_id)

    assignments = db.scalars(
        select(LearnerBatch).where(
            LearnerBatch.batch_id == batch_id,
            LearnerBatch.effective_start_date <= attendance_date,
            (LearnerBatch.effective_end_date.is_(None)) | (LearnerBatch.effective_end_date >= attendance_date),
        )
    ).all()

    rows: list[AttendanceSheetLearnerRow] = []
    for a in assignments:
        learner = db.get(Learner, a.learner_id)
        if not learner:
            continue
        u = db.get(User, learner.user_id)
        if not u or not u.is_active:
            continue
        rec = db.scalar(
            select(Attendance).where(
                Attendance.learner_id == learner.id,
                Attendance.batch_id == batch_id,
                Attendance.attendance_date == attendance_date,
            )
        )
        is_locked = bool(
            rec and rec.day_mode == DayMode.FULL_DAY and rec.full_day_status == FullDayStatus.ON_LEAVE
        )
        rows.append(
            AttendanceSheetLearnerRow(
                learner_id=learner.id,
                learner_code=learner.learner_code,
                full_name=learner.full_name,
                day_mode=rec.day_mode if rec else None,
                full_day_status=rec.full_day_status if rec else None,
                leave_session=rec.leave_session if rec else None,
                remaining_half_status=rec.remaining_half_status if rec else None,
                is_leave_locked=is_locked,
                can_edit=not is_locked,
            )
        )
    return sorted(rows, key=lambda r: r.full_name.lower())


@router.post("/mark")
def mark_attendance(
    payload: BulkAttendanceMarkRequest,
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.TRAINER)),
    db: Session = Depends(get_db),
) -> dict[str, int]:
    count = mark_batch_attendance(
        db=db,
        actor=current_user,
        batch_id=payload.batch_id,
        attendance_date=payload.attendance_date,
        items=payload.items,
    )
    return {"updated": count}


@router.post("/admin-override")
def override_attendance(
    payload: AdminOverrideAttendanceRequest,
    admin: User = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    admin_override_attendance(db, admin, payload)
    return {"message": "Attendance overridden successfully."}


@router.get("/audit-logs", response_model=list[AttendanceAuditOut])
def get_attendance_audit_logs(
    batch_id: int | None = None,
    learner_id: int | None = None,
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.TRAINER)),
    db: Session = Depends(get_db),
) -> list[AttendanceAuditOut]:
    q = select(AttendanceAuditLog)
    if current_user.role == UserRole.TRAINER:
        if batch_id is None:
            raise HTTPException(status_code=400, detail="batch_id is required for Trainers.")
        assert_trainer_assigned_to_batch(db, current_user, batch_id)
    if batch_id is not None:
        q = q.where(AttendanceAuditLog.batch_id == batch_id)
    if learner_id is not None:
        q = q.where(AttendanceAuditLog.learner_id == learner_id)
    rows = db.scalars(q.order_by(AttendanceAuditLog.created_at.desc()).limit(200)).all()
    out: list[AttendanceAuditOut] = []
    for r in rows:
        l = db.get(Learner, r.learner_id)
        b = db.get(Batch, r.batch_id)
        out.append(
            AttendanceAuditOut(
                id=r.id,
                learner_id=r.learner_id,
                learner_name=l.full_name if l else "",
                batch_id=r.batch_id,
                batch_name=b.batch_name if b else "",
                attendance_date=r.attendance_date,
                action_type=r.action_type,
                previous_status=r.previous_status,
                new_status=r.new_status,
                previous_session=r.previous_session,
                new_session=r.new_session,
                reason=r.reason,
                actor_id=r.actor_id,
                actor_role=r.actor_role,
                created_at=r.created_at,
            )
        )
    return out


@router.get("/my", response_model=list[LearnerAttendanceSummaryOut])
def get_my_attendance(
    month: int | None = None,
    year: int | None = None,
    current_user: User = Depends(require_roles(UserRole.LEARNER)),
    db: Session = Depends(get_db),
) -> list[LearnerAttendanceSummaryOut]:
    learner = db.scalar(select(Learner).where(Learner.user_id == current_user.id))
    if not learner:
        raise HTTPException(status_code=404, detail="Learner profile not found.")

    assignments = db.scalars(
        select(LearnerBatch)
        .where(LearnerBatch.learner_id == learner.id)
        .order_by(LearnerBatch.effective_start_date.desc())
    ).all()

    period_start = None
    period_end = None
    if month is not None and year is not None:
        period_start = date(year, month, 1)
        if month == 12:
            period_end = date(year, 12, 31)
        else:
            period_end = date(year, month + 1, 1) - timedelta(days=1)

    today = date.today()
    summaries: list[LearnerAttendanceSummaryOut] = []
    for a in assignments:
        batch = db.get(Batch, a.batch_id)
        course = db.get(Course, a.course_id)
        if not batch:
            continue
        metrics = calculate_learner_assignment_metrics(
            db, a, batch, period_start=period_start, period_end=period_end
        )

        cal_start = max(a.effective_start_date, batch.start_date, period_start or a.effective_start_date)
        cal_end = min(a.effective_end_date or batch.end_date, batch.end_date, period_end or batch.end_date)
        cal_days: list[CalendarDayItem] = []
        if cal_end >= cal_start:
            weekly_offs = get_batch_weekly_offs(db, batch)
            holidays = get_active_holidays_map(db, batch.id, cal_start, cal_end)
            recs = db.scalars(
                select(Attendance).where(
                    Attendance.learner_id == learner.id,
                    Attendance.batch_id == batch.id,
                    Attendance.attendance_date >= cal_start,
                    Attendance.attendance_date <= cal_end,
                )
            ).all()
            rec_map = {r.attendance_date: r for r in recs}
            cur = cal_start
            while cur <= cal_end:
                if cur.weekday() in weekly_offs:
                    cal_days.append(CalendarDayItem(date=cur, status="WEEKLY_OFF"))
                elif cur in holidays:
                    cal_days.append(CalendarDayItem(date=cur, status="HOLIDAY", holiday_name=holidays[cur].name))
                elif cur in rec_map:
                    r = rec_map[cur]
                    if r.day_mode == DayMode.UNMARKED:
                        cal_days.append(CalendarDayItem(date=cur, status="UNMARKED"))
                    elif r.day_mode == DayMode.FULL_DAY:
                        cal_days.append(
                            CalendarDayItem(
                                date=cur,
                                status=r.full_day_status.value if r.full_day_status else "UNMARKED",
                            )
                        )
                    else:
                        cal_days.append(
                            CalendarDayItem(
                                date=cur,
                                status=r.day_mode.value,
                                leave_session=r.leave_session,
                                remaining_half_status=r.remaining_half_status,
                            )
                        )
                elif cur > today:
                    cal_days.append(CalendarDayItem(date=cur, status="FUTURE"))
                else:
                    cal_days.append(CalendarDayItem(date=cur, status="UNMARKED"))
                cur += timedelta(days=1)

        summaries.append(
            LearnerAttendanceSummaryOut(
                batch_id=batch.id,
                batch_name=batch.batch_name,
                course_name=course.course_name if course else "",
                effective_start_date=a.effective_start_date,
                effective_end_date=a.effective_end_date,
                total_working_days=metrics.total_working_days,
                countable_working_days=metrics.countable_working_days,
                present_days=metrics.present_days,
                late_days=metrics.late_days,
                absent_days=metrics.absent_days,
                approved_full_leave_days=metrics.approved_full_leave_days,
                approved_half_leave_days=metrics.approved_half_leave_days,
                approved_leave_days=metrics.approved_leave_days,
                percentage=metrics.percentage,
                percentage_display=metrics.percentage_display,
                calendar_days=cal_days,
            )
        )
    return summaries
