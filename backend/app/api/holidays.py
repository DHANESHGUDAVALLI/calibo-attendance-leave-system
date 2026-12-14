from datetime import date
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_roles
from app.db.session import get_db
from app.models.academy import Batch, LearnerBatch
from app.models.calendar import Holiday, HolidayAuditLog
from app.models.enums import AssignmentStatus, HolidayScope, UserRole
from app.models.user import User
from app.schemas.admin import HolidayCreate, HolidayImpactOut, HolidayOut, HolidayUpdate
from app.services.calendar_service import preview_holiday_impact
from app.services.notification_service import notify_holiday_change

router = APIRouter(prefix="/holidays", tags=["Holidays"])


def _to_holiday_out(db: Session, h: Holiday) -> HolidayOut:
    batch_name = None
    if h.batch_id:
        b = db.get(Batch, h.batch_id)
        batch_name = b.batch_name if b else None
    return HolidayOut(
        id=h.id,
        name=h.name,
        holiday_date=h.holiday_date,
        scope=h.scope,
        batch_id=h.batch_id,
        batch_name=batch_name,
        description=h.description,
        is_active=h.is_active,
    )


@router.get("", response_model=list[HolidayOut])
def list_holidays(
    batch_id: int | None = None,
    year: int | None = None,
    include_inactive: bool = False,
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[HolidayOut]:
    q = select(Holiday)
    if not include_inactive:
        q = q.where(Holiday.is_active.is_(True))
    if batch_id is not None:
        q = q.where((Holiday.scope == HolidayScope.ACADEMY) | (Holiday.batch_id == batch_id))
    if year is not None:
        q = q.where(Holiday.holiday_date >= date(year, 1, 1), Holiday.holiday_date <= date(year, 12, 31))
    rows = db.scalars(q.order_by(Holiday.holiday_date.asc())).all()
    return [_to_holiday_out(db, r) for r in rows]


@router.post("/preview-impact", response_model=HolidayImpactOut)
def get_holiday_impact(
    holiday_date: date,
    scope: HolidayScope,
    batch_id: int | None = None,
    _: User = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> HolidayImpactOut:
    att_cnt, leave_cnt = preview_holiday_impact(db, holiday_date, scope, batch_id)
    return HolidayImpactOut(
        affected_attendance_count=att_cnt,
        affected_leave_count=leave_cnt,
        requires_confirmation=(att_cnt > 0 or leave_cnt > 0),
    )


@router.post("", response_model=HolidayOut, status_code=status.HTTP_201_CREATED)
def create_holiday(
    payload: HolidayCreate,
    admin: User = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> HolidayOut:
    if payload.scope == HolidayScope.BATCH and not payload.batch_id:
        raise HTTPException(status_code=400, detail="batch_id is required for BATCH scope holidays.")
    if payload.scope == HolidayScope.ACADEMY and payload.batch_id is not None:
        raise HTTPException(status_code=400, detail="batch_id must be null for ACADEMY scope holidays.")
    if payload.batch_id and not db.get(Batch, payload.batch_id):
        raise HTTPException(status_code=404, detail="Batch not found.")

    dup = db.scalar(
        select(Holiday).where(
            Holiday.holiday_date == payload.holiday_date,
            Holiday.scope == payload.scope,
            Holiday.batch_id == payload.batch_id,
            Holiday.is_active.is_(True),
        )
    )
    if dup:
        raise HTTPException(status_code=409, detail="An active holiday already exists for this scope and date.")

    att_cnt, leave_cnt = preview_holiday_impact(db, payload.holiday_date, payload.scope, payload.batch_id)
    if (att_cnt > 0 or leave_cnt > 0) and not payload.confirmed:
        raise HTTPException(
            status_code=409,
            detail=f"Holiday affects {att_cnt} attendance and {leave_cnt} leave records. Confirm to proceed.",
        )

    h = Holiday(
        name=payload.name.strip(),
        holiday_date=payload.holiday_date,
        scope=payload.scope,
        batch_id=payload.batch_id,
        description=payload.description,
        is_active=True,
    )
    db.add(h)
    db.flush()

    db.add(
        HolidayAuditLog(
            holiday_id=h.id,
            action="CREATED",
            affected_attendance_count=att_cnt,
            affected_leave_count=leave_cnt,
            actor_id=admin.id,
            actor_role=admin.role.value,
            details={"name": h.name, "date": h.holiday_date.isoformat(), "scope": h.scope.value},
        )
    )
    notify_holiday_change(db, h, "CREATED")
    db.commit()
    db.refresh(h)
    return _to_holiday_out(db, h)


@router.patch("/{holiday_id}", response_model=HolidayOut)
def update_holiday(
    holiday_id: int,
    payload: HolidayUpdate,
    admin: User = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> HolidayOut:
    h = db.get(Holiday, holiday_id)
    if not h:
        raise HTTPException(status_code=404, detail="Holiday not found.")

    if payload.name is not None:
        h.name = payload.name.strip()
    if payload.description is not None:
        h.description = payload.description

    att_cnt, leave_cnt = preview_holiday_impact(db, h.holiday_date, h.scope, h.batch_id)
    db.add(
        HolidayAuditLog(
            holiday_id=h.id,
            action="UPDATED",
            affected_attendance_count=att_cnt,
            affected_leave_count=leave_cnt,
            actor_id=admin.id,
            actor_role=admin.role.value,
            details={"name": h.name},
        )
    )
    notify_holiday_change(db, h, "UPDATED")
    db.commit()
    db.refresh(h)
    return _to_holiday_out(db, h)


@router.post("/{holiday_id}/deactivate", response_model=HolidayOut)
def deactivate_holiday(
    holiday_id: int,
    confirmed: bool = False,
    admin: User = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> HolidayOut:
    h = db.get(Holiday, holiday_id)
    if not h:
        raise HTTPException(status_code=404, detail="Holiday not found.")
    if not h.is_active:
        return _to_holiday_out(db, h)

    att_cnt, leave_cnt = preview_holiday_impact(db, h.holiday_date, h.scope, h.batch_id)
    if (att_cnt > 0 or leave_cnt > 0) and not confirmed:
        raise HTTPException(
            status_code=409,
            detail=f"Deactivating holiday affects {att_cnt} attendance and {leave_cnt} leave records. Confirm to proceed.",
        )

    h.is_active = False
    db.add(
        HolidayAuditLog(
            holiday_id=h.id,
            action="DEACTIVATED",
            affected_attendance_count=att_cnt,
            affected_leave_count=leave_cnt,
            actor_id=admin.id,
            actor_role=admin.role.value,
            details={"date": h.holiday_date.isoformat()},
        )
    )
    notify_holiday_change(db, h, "DEACTIVATED")
    db.commit()
    db.refresh(h)
    return _to_holiday_out(db, h)
