from datetime import date
from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_roles
from app.db.session import get_db
from app.models.academy import Learner
from app.models.enums import UserRole
from app.models.user import User
from app.services.export_service import build_csv_bytes, build_xlsx_bytes
from app.services.report_service import (
    get_admin_dashboard_data,
    get_batch_wise_report,
    get_daily_report,
    get_individual_learner_report,
    get_monthly_report,
    get_trainer_dashboard_data,
)

router = APIRouter(tags=["Reports & Dashboards"])


@router.get("/admin/dashboard")
def admin_dashboard(
    _: User = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> dict:
    return get_admin_dashboard_data(db)


@router.get("/trainer/dashboard")
def trainer_dashboard(
    current_user: User = Depends(require_roles(UserRole.TRAINER)),
    db: Session = Depends(get_db),
) -> dict:
    return get_trainer_dashboard_data(db, current_user)


@router.get("/reports/daily")
def daily_report(
    batch_id: int,
    report_date: date,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    return get_daily_report(db, current_user, batch_id, report_date)


@router.get("/reports/monthly")
def monthly_report(
    batch_id: int,
    year: int,
    month: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    return get_monthly_report(db, current_user, batch_id, year, month)


@router.get("/reports/learner/{learner_id}")
def individual_learner_report(
    learner_id: int,
    year: int | None = None,
    month: int | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    return get_individual_learner_report(db, current_user, learner_id, year, month)


@router.get("/reports/my")
def my_personal_report(
    year: int | None = None,
    month: int | None = None,
    current_user: User = Depends(require_roles(UserRole.LEARNER)),
    db: Session = Depends(get_db),
) -> dict:
    learner = db.scalar(select(Learner).where(Learner.user_id == current_user.id))
    if not learner:
        raise HTTPException(status_code=404, detail="Learner profile not found.")
    return get_individual_learner_report(db, current_user, learner.id, year, month)


@router.get("/reports/batch-wise")
def batch_wise_report(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict]:
    return get_batch_wise_report(db, current_user)


@router.get("/reports/export")
def export_report(
    report_type: str,
    format: str = "xlsx",
    batch_id: int | None = None,
    learner_id: int | None = None,
    report_date: date | None = None,
    year: int | None = None,
    month: int | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    fmt = format.lower()
    if fmt not in {"xlsx", "csv"}:
        raise HTTPException(status_code=400, detail="Format must be 'xlsx' or 'csv'.")

    title = "Report"
    headers: list[str] = []
    rows: list[list] = []

    if report_type == "daily":
        if not batch_id or not report_date:
            raise HTTPException(status_code=400, detail="batch_id and report_date are required.")
        data = get_daily_report(db, current_user, batch_id, report_date)
        title = f"Daily_{data['batch_name']}_{data['report_date']}"
        headers = ["Learner Code", "Learner Name", "Status"]
        rows = [[r["learner_code"], r["learner_name"], r["status"]] for r in data["learners"]]

    elif report_type == "monthly":
        if not batch_id or not year or not month:
            raise HTTPException(status_code=400, detail="batch_id, year, and month are required.")
        data = get_monthly_report(db, current_user, batch_id, year, month)
        title = f"Monthly_{data['batch_name']}_{year}_{month:02d}"
        headers = [
            "Learner Code",
            "Learner Name",
            "Period Start",
            "Period End",
            "Total Working Days",
            "Countable Working Days",
            "Present Days",
            "Late Days",
            "Absent Days",
            "Approved Leave Days",
            "Attendance %",
        ]
        rows = [
            [
                r["learner_code"],
                r["learner_name"],
                r["assignment_start"],
                r["assignment_end"],
                r["total_working_days"],
                r["countable_working_days"],
                r["present_days"],
                r["late_days"],
                r["absent_days"],
                r["approved_leave_days"],
                r["attendance_percentage_display"],
            ]
            for r in data["learners"]
        ]

    elif report_type == "learner":
        target_id = learner_id
        if current_user.role == UserRole.LEARNER:
            l = db.scalar(select(Learner).where(Learner.user_id == current_user.id))
            if not l:
                raise HTTPException(status_code=404, detail="Learner profile not found.")
            target_id = l.id
        if not target_id:
            raise HTTPException(status_code=400, detail="learner_id is required.")
        data = get_individual_learner_report(db, current_user, target_id, year, month)
        title = f"Learner_{data['learner_code']}"
        headers = [
            "Batch",
            "Course",
            "Start Date",
            "End Date",
            "Status",
            "Total Working Days",
            "Countable Days",
            "Present",
            "Late",
            "Absent",
            "Approved Leave",
            "Attendance %",
        ]
        rows = [
            [
                s["batch_name"],
                s["course_name"],
                s["effective_start_date"],
                s["effective_end_date"] or "Present",
                s["assignment_status"],
                s["total_working_days"],
                s["countable_working_days"],
                s["present_days"],
                s["late_days"],
                s["absent_days"],
                s["approved_leave_days"],
                s["attendance_percentage_display"],
            ]
            for s in data["batch_periods"]
        ]

    elif report_type == "batch-wise":
        data_list = get_batch_wise_report(db, current_user)
        title = "Batch_Wise_Report"
        headers = [
            "Batch Code",
            "Batch Name",
            "Course",
            "Status",
            "Total Learners",
            "Present Today",
            "Absent Today",
            "On Leave Today",
            "Average Attendance %",
        ]
        rows = [
            [
                b["batch_code"],
                b["batch_name"],
                b["course_name"],
                b["status"],
                b["total_learners"],
                b["present_today"],
                b["absent_today"],
                b["on_leave_today"],
                b["average_attendance_display"],
            ]
            for b in data_list
        ]
    else:
        raise HTTPException(status_code=400, detail="Invalid report_type.")

    if fmt == "csv":
        content = build_csv_bytes(headers, rows)
        return Response(
            content=content,
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{title}.csv"'},
        )
    content = build_xlsx_bytes(title, headers, rows)
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{title}.xlsx"'},
    )
