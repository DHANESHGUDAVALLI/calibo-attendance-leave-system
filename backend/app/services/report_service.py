from datetime import date, timedelta
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.academy import Batch, Course, Learner, LearnerBatch, Trainer, TrainerBatch
from app.models.attendance import Attendance
from app.models.enums import AssignmentStatus, BatchStatus, LeaveStatus, UserRole
from app.models.leave import LeaveApplication
from app.models.user import User
from app.services.attendance_calc_service import (
    DayTotals,
    aggregate_weighted_metrics,
    calculate_learner_assignment_metrics,
    daily_split,
    describe_attendance_status,
    summarize_day,
)
from app.services.attendance_service import assert_trainer_assigned_to_batch
from app.services.calendar_service import is_working_day


def _day_status(reason: str | None) -> str:
    if reason and reason.startswith("Holiday"):
        return "HOLIDAY"
    if reason:
        return "WEEKLY_OFF"
    return "WORKING_DAY"


def _day_totals(
    db: Session,
    batch: Batch,
    target_date: date,
    records: list[Attendance],
    learner_count: int,
) -> tuple[DayTotals, str]:
    """Totals for one batch/day.

    Unmarked learners are only counted on working days: on a weekly off or a
    holiday nobody is expected to be present, so the roster contributes nothing.
    """
    working, reason = is_working_day(db, batch, target_date)
    if not working:
        return DayTotals(), _day_status(reason)
    return summarize_day(records, learner_count=learner_count), "WORKING_DAY"


def _month_bounds(year: int, month: int) -> tuple[date, date]:
    start = date(year, month, 1)
    end = date(year, 12, 31) if month == 12 else date(year, month + 1, 1) - timedelta(days=1)
    return start, end


def get_admin_dashboard_data(db: Session) -> dict:
    today = date.today()
    learners = db.scalars(select(Learner)).all()
    trainers = db.scalars(select(Trainer)).all()
    active_batches = db.scalars(select(Batch).where(Batch.status == BatchStatus.ACTIVE)).all()
    pending_leaves = db.scalars(select(LeaveApplication).where(LeaveApplication.status == LeaveStatus.PENDING)).all()

    today_att = db.scalars(select(Attendance).where(Attendance.attendance_date == today)).all()
    att_by_batch: dict[int, list[Attendance]] = {}
    for rec in today_att:
        att_by_batch.setdefault(rec.batch_id, []).append(rec)

    all_active_lbs = db.scalars(select(LearnerBatch).where(LearnerBatch.status == AssignmentStatus.ACTIVE)).all()
    metrics_list = []
    batch_stats = []
    academy_totals = DayTotals()
    academy_roster = 0

    for b in active_batches:
        b_lbs = [lb for lb in all_active_lbs if lb.batch_id == b.id]
        b_metrics = [calculate_learner_assignment_metrics(db, lb, b) for lb in b_lbs]
        metrics_list.extend(b_metrics)
        _, _, b_pct = aggregate_weighted_metrics(b_metrics)

        b_learner_ids = {lb.learner_id for lb in b_lbs}
        b_today = [r for r in att_by_batch.get(b.id, []) if r.learner_id in b_learner_ids]
        totals, day_status = _day_totals(db, b, today, b_today, learner_count=len(b_lbs))
        if day_status == "WORKING_DAY":
            academy_totals.present += totals.present
            academy_totals.late += totals.late
            academy_totals.absent += totals.absent
            academy_totals.on_leave += totals.on_leave
            academy_totals.unmarked += totals.unmarked
            academy_roster += len(b_lbs)

        batch_stats.append(
            {
                "batch_id": b.id,
                "batch_name": b.batch_name,
                "learner_count": len(b_lbs),
                "day_status": day_status,
                "present_today": totals.present,
                "late_today": totals.late,
                "absent_today": totals.absent,
                "on_leave_today": totals.on_leave,
                "not_marked_today": totals.unmarked,
                "attendance_percentage": round(b_pct, 2) if b_pct is not None else None,
                "attendance_percentage_display": f"{b_pct:.2f}%" if b_pct is not None else "N/A",
            }
        )

    _, _, overall_pct = aggregate_weighted_metrics(metrics_list)
    return {
        "total_learners": len(learners),
        "total_trainers": len(trainers),
        "total_active_batches": len(active_batches),
        "present_today": academy_totals.present,
        "late_today": academy_totals.late,
        "absent_today": academy_totals.absent,
        "on_leave_today": academy_totals.on_leave,
        "not_marked_today": academy_totals.unmarked,
        "absent_inclusive_today": academy_totals.absent_inclusive,
        "expected_today": float(academy_roster),
        "pending_leave_applications": len(pending_leaves),
        "overall_attendance_percentage": round(overall_pct, 2) if overall_pct is not None else None,
        "overall_attendance_display": f"{overall_pct:.2f}%" if overall_pct is not None else "N/A",
        "batch_wise": batch_stats,
    }


def get_trainer_dashboard_data(db: Session, trainer_user: User) -> dict:
    today = date.today()
    trainer = db.scalar(select(Trainer).where(Trainer.user_id == trainer_user.id))
    if not trainer:
        raise HTTPException(status_code=404, detail="Trainer profile not found.")
    links = db.scalars(
        select(TrainerBatch).where(TrainerBatch.trainer_id == trainer.id, TrainerBatch.is_active.is_(True))
    ).all()
    batch_ids = [l.batch_id for l in links]
    if not batch_ids:
        return {
            "assigned_batches_count": 0,
            "total_learners": 0,
            "present_today": 0.0,
            "late_today": 0.0,
            "absent_today": 0.0,
            "on_leave_today": 0.0,
            "not_marked_today": 0.0,
            "absent_inclusive_today": 0.0,
            "pending_leave_applications": 0,
            "batch_wise": [],
        }

    batches = db.scalars(select(Batch).where(Batch.id.in_(batch_ids))).all()
    active_lbs = db.scalars(
        select(LearnerBatch).where(
            LearnerBatch.batch_id.in_(batch_ids),
            LearnerBatch.status == AssignmentStatus.ACTIVE,
        )
    ).all()
    pending_leaves = db.scalars(
        select(LeaveApplication).where(
            LeaveApplication.batch_id.in_(batch_ids),
            LeaveApplication.status == LeaveStatus.PENDING,
        )
    ).all()
    today_att = db.scalars(
        select(Attendance).where(Attendance.batch_id.in_(batch_ids), Attendance.attendance_date == today)
    ).all()
    att_by_batch: dict[int, list[Attendance]] = {}
    for rec in today_att:
        att_by_batch.setdefault(rec.batch_id, []).append(rec)

    trainer_totals = DayTotals()
    batch_wise = []
    for b in batches:
        b_lbs = [lb for lb in active_lbs if lb.batch_id == b.id]
        b_metrics = [calculate_learner_assignment_metrics(db, lb, b) for lb in b_lbs]
        _, _, b_pct = aggregate_weighted_metrics(b_metrics)

        b_learner_ids = {lb.learner_id for lb in b_lbs}
        b_today = [r for r in att_by_batch.get(b.id, []) if r.learner_id in b_learner_ids]
        totals, day_status = _day_totals(db, b, today, b_today, learner_count=len(b_lbs))
        if day_status == "WORKING_DAY":
            trainer_totals.present += totals.present
            trainer_totals.late += totals.late
            trainer_totals.absent += totals.absent
            trainer_totals.on_leave += totals.on_leave
            trainer_totals.unmarked += totals.unmarked

        batch_wise.append(
            {
                "batch_id": b.id,
                "batch_name": b.batch_name,
                "learner_count": len(b_lbs),
                "day_status": day_status,
                "present_today": totals.present,
                "late_today": totals.late,
                "absent_today": totals.absent,
                "on_leave_today": totals.on_leave,
                "not_marked_today": totals.unmarked,
                "attendance_percentage": round(b_pct, 2) if b_pct is not None else None,
                "attendance_percentage_display": f"{b_pct:.2f}%" if b_pct is not None else "N/A",
            }
        )

    return {
        "assigned_batches_count": len(batches),
        "total_learners": len(active_lbs),
        "present_today": trainer_totals.present,
        "late_today": trainer_totals.late,
        "absent_today": trainer_totals.absent,
        "on_leave_today": trainer_totals.on_leave,
        "not_marked_today": trainer_totals.unmarked,
        "absent_inclusive_today": trainer_totals.absent_inclusive,
        "pending_leave_applications": len(pending_leaves),
        "batch_wise": batch_wise,
    }


def get_daily_report(db: Session, actor: User, batch_id: int, report_date: date) -> dict:
    if actor.role == UserRole.TRAINER:
        assert_trainer_assigned_to_batch(db, actor, batch_id)
    elif actor.role == UserRole.LEARNER:
        raise HTTPException(status_code=403, detail="Learners cannot view batch-wide daily reports.")

    batch = db.get(Batch, batch_id)
    if not batch:
        raise HTTPException(status_code=404, detail="Batch not found.")

    assignments = db.scalars(
        select(LearnerBatch).where(
            LearnerBatch.batch_id == batch_id,
            LearnerBatch.effective_start_date <= report_date,
            (LearnerBatch.effective_end_date.is_(None)) | (LearnerBatch.effective_end_date >= report_date),
        )
    ).all()

    working, reason = is_working_day(db, batch, report_date)
    day_status = _day_status(reason)

    rows = []
    totals = DayTotals()
    for a in assignments:
        l = db.get(Learner, a.learner_id)
        if not l:
            continue
        rec = db.scalar(
            select(Attendance).where(
                Attendance.learner_id == l.id,
                Attendance.batch_id == batch_id,
                Attendance.attendance_date == report_date,
            )
        )
        if not working:
            # Nobody is expected on a weekly off / holiday, so nothing is "not marked".
            status_label = day_status
        else:
            status_label = describe_attendance_status(rec)
            totals.add(daily_split(rec))

        rows.append(
            {
                "learner_id": l.id,
                "learner_code": l.learner_code,
                "learner_name": l.full_name,
                "status": status_label,
            }
        )

    return {
        "batch_id": batch.id,
        "batch_name": batch.batch_name,
        "report_date": report_date.isoformat(),
        "is_working_day": working,
        "day_status": day_status,
        "summary": totals.as_dict(),
        "learners": sorted(rows, key=lambda r: r["learner_name"].lower()),
    }


def get_monthly_report(db: Session, actor: User, batch_id: int, year: int, month: int) -> dict:
    if actor.role == UserRole.TRAINER:
        assert_trainer_assigned_to_batch(db, actor, batch_id)
    elif actor.role == UserRole.LEARNER:
        raise HTTPException(status_code=403, detail="Learners cannot view batch-wide monthly reports.")

    batch = db.get(Batch, batch_id)
    if not batch:
        raise HTTPException(status_code=404, detail="Batch not found.")

    m_start, m_end = _month_bounds(year, month)
    assignments = db.scalars(
        select(LearnerBatch).where(
            LearnerBatch.batch_id == batch_id,
            LearnerBatch.effective_start_date <= m_end,
            (LearnerBatch.effective_end_date.is_(None)) | (LearnerBatch.effective_end_date >= m_start),
        )
    ).all()

    rows = []
    for a in assignments:
        l = db.get(Learner, a.learner_id)
        if not l:
            continue
        m = calculate_learner_assignment_metrics(db, a, batch, period_start=m_start, period_end=m_end)
        rows.append(
            {
                "learner_id": l.id,
                "learner_code": l.learner_code,
                "learner_name": l.full_name,
                "assignment_start": max(a.effective_start_date, m_start).isoformat(),
                "assignment_end": min(a.effective_end_date or m_end, m_end).isoformat(),
                "total_working_days": m.total_working_days,
                "countable_working_days": m.countable_working_days,
                "present_days": m.present_days,
                "late_days": m.late_days,
                "absent_days": m.absent_days,
                "approved_full_leave_days": m.approved_full_leave_days,
                "approved_half_leave_days": m.approved_half_leave_days,
                "approved_leave_days": m.approved_leave_days,
                "attendance_percentage": round(m.percentage, 2) if m.percentage is not None else None,
                "attendance_percentage_display": m.percentage_display,
            }
        )

    return {
        "batch_id": batch.id,
        "batch_name": batch.batch_name,
        "year": year,
        "month": month,
        "learners": sorted(rows, key=lambda r: r["learner_name"].lower()),
    }


def get_individual_learner_report(
    db: Session,
    actor: User,
    learner_id: int,
    year: int | None = None,
    month: int | None = None,
) -> dict:
    learner = db.get(Learner, learner_id)
    if not learner:
        raise HTTPException(status_code=404, detail="Learner not found.")

    if actor.role == UserRole.LEARNER and learner.user_id != actor.id:
        raise HTTPException(status_code=403, detail="Access denied.")

    trainer_batch_ids: set[int] | None = None
    if actor.role == UserRole.TRAINER:
        trainer = db.scalar(select(Trainer).where(Trainer.user_id == actor.id))
        if not trainer:
            raise HTTPException(status_code=403, detail="Trainer profile not found.")
        trainer_batch_ids = {
            tb.batch_id
            for tb in db.scalars(
                select(TrainerBatch).where(TrainerBatch.trainer_id == trainer.id, TrainerBatch.is_active.is_(True))
            ).all()
        }

    p_start, p_end = _month_bounds(year, month) if (year and month) else (None, None)
    assignments = db.scalars(
        select(LearnerBatch)
        .where(LearnerBatch.learner_id == learner.id)
        .order_by(LearnerBatch.effective_start_date.desc())
    ).all()

    sections = []
    all_metrics = []
    for a in assignments:
        if trainer_batch_ids is not None and a.batch_id not in trainer_batch_ids:
            continue
        batch = db.get(Batch, a.batch_id)
        course = db.get(Course, a.course_id)
        if not batch:
            continue
        m = calculate_learner_assignment_metrics(db, a, batch, period_start=p_start, period_end=p_end)
        all_metrics.append(m)
        sections.append(
            {
                "batch_id": batch.id,
                "batch_name": batch.batch_name,
                "course_name": course.course_name if course else "",
                "effective_start_date": a.effective_start_date.isoformat(),
                "effective_end_date": a.effective_end_date.isoformat() if a.effective_end_date else None,
                "assignment_status": a.status.value,
                "total_working_days": m.total_working_days,
                "countable_working_days": m.countable_working_days,
                "present_days": m.present_days,
                "late_days": m.late_days,
                "absent_days": m.absent_days,
                "approved_full_leave_days": m.approved_full_leave_days,
                "approved_half_leave_days": m.approved_half_leave_days,
                "approved_leave_days": m.approved_leave_days,
                "attendance_percentage": round(m.percentage, 2) if m.percentage is not None else None,
                "attendance_percentage_display": m.percentage_display,
            }
        )

    if trainer_batch_ids is not None and not sections:
        raise HTTPException(status_code=403, detail="You do not have access to this learner's batch records.")

    _, _, overall_pct = aggregate_weighted_metrics(all_metrics)
    return {
        "learner_id": learner.id,
        "learner_code": learner.learner_code,
        "learner_name": learner.full_name,
        "overall_weighted_percentage": round(overall_pct, 2) if overall_pct is not None else None,
        "overall_weighted_display": f"{overall_pct:.2f}%" if overall_pct is not None else "N/A",
        "batch_periods": sections,
    }


def get_batch_wise_report(db: Session, actor: User) -> list[dict]:
    if actor.role == UserRole.LEARNER:
        raise HTTPException(status_code=403, detail="Learners cannot view batch-wise reports.")

    q = select(Batch).order_by(Batch.batch_name.asc())
    if actor.role == UserRole.TRAINER:
        trainer = db.scalar(select(Trainer).where(Trainer.user_id == actor.id))
        if not trainer:
            return []
        bids = [
            tb.batch_id
            for tb in db.scalars(
                select(TrainerBatch).where(TrainerBatch.trainer_id == trainer.id, TrainerBatch.is_active.is_(True))
            ).all()
        ]
        if not bids:
            return []
        q = q.where(Batch.id.in_(bids))

    batches = db.scalars(q).all()
    today = date.today()
    out = []
    for b in batches:
        course = db.get(Course, b.course_id)
        active_lbs = db.scalars(
            select(LearnerBatch).where(LearnerBatch.batch_id == b.id, LearnerBatch.status == AssignmentStatus.ACTIVE)
        ).all()
        metrics_list = [calculate_learner_assignment_metrics(db, lb, b) for lb in active_lbs]
        _, _, pct = aggregate_weighted_metrics(metrics_list)

        active_ids = {lb.learner_id for lb in active_lbs}
        today_att = db.scalars(
            select(Attendance).where(Attendance.batch_id == b.id, Attendance.attendance_date == today)
        ).all()
        todays = [r for r in today_att if r.learner_id in active_ids]
        totals, day_status = _day_totals(db, b, today, todays, learner_count=len(active_lbs))

        out.append(
            {
                "batch_id": b.id,
                "batch_code": b.batch_code,
                "batch_name": b.batch_name,
                "course_name": course.course_name if course else "",
                "status": b.status.value,
                "total_learners": len(active_lbs),
                "day_status": day_status,
                "present_today": totals.present,
                "late_today": totals.late,
                "absent_today": totals.absent,
                "on_leave_today": totals.on_leave,
                "not_marked_today": totals.unmarked,
                "absent_inclusive_today": totals.absent_inclusive,
                "average_attendance_percentage": round(pct, 2) if pct is not None else None,
                "average_attendance_display": f"{pct:.2f}%" if pct is not None else "N/A",
            }
        )
    return out
