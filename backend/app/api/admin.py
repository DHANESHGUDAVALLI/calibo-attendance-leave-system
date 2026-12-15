from datetime import date
import secrets
from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_client_ip, require_roles
from app.core.security import hash_password, validate_password_complexity
from app.db.seed import DEFAULT_SYSTEM_SETTINGS
from app.db.session import get_db
from app.models.academy import Batch, Course, Learner, LearnerBatch, Trainer, TrainerBatch
from app.models.calendar import SystemSetting
from app.models.enums import AssignmentStatus, BatchStatus, UserRole
from app.models.user import User
from app.schemas.admin import (
    AdminPasswordResetOut,
    AdminResetPasswordRequest,
    AssignTrainersRequest,
    BatchCreate,
    BatchOut,
    BatchUpdate,
    CourseCreate,
    CourseOut,
    CourseUpdate,
    LearnerBatchHistoryOut,
    LearnerCreate,
    LearnerOut,
    LearnerProvisionedOut,
    LearnerUpdate,
    SystemSettingsPayload,
    TrainerCreate,
    TrainerOut,
    TrainerProvisionedOut,
    TrainerUpdate,
    TransferBatchRequest,
)
from app.services.auth_service import log_security_event, revoke_all_user_refresh_tokens
from app.services.calendar_service import get_setting_value
from app.services.notification_service import notify_account_created
from app.services.transfer_service import schedule_or_execute_transfer

router = APIRouter(prefix="/admin", tags=["Admin"])


def _generate_temp_password() -> str:
    return f"Calibo@{secrets.token_hex(4)}1A"


def _next_code(db: Session, model_cls, field_name: str, prefix: str) -> str:
    count = db.query(model_cls).count() + 1
    while True:
        candidate = f"{prefix}-{count:04d}"
        exists = db.scalar(select(model_cls).where(getattr(model_cls, field_name) == candidate))
        if not exists:
            return candidate
        count += 1


# --- Courses ---

@router.get("/courses", response_model=list[CourseOut])
def list_courses(
    _: User = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> list[CourseOut]:
    rows = db.scalars(select(Course).order_by(Course.course_name.asc())).all()
    return [
        CourseOut(
            id=c.id,
            course_code=c.course_code,
            course_name=c.course_name,
            description=c.description,
            is_active=c.is_active,
        )
        for c in rows
    ]


@router.post("/courses", response_model=CourseOut, status_code=status.HTTP_201_CREATED)
def create_course(
    payload: CourseCreate,
    _: User = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> CourseOut:
    dup = db.scalar(
        select(Course).where(
            (Course.course_code == payload.course_code.strip())
            | (Course.course_name == payload.course_name.strip())
        )
    )
    if dup:
        raise HTTPException(status_code=409, detail="Course code or name already exists.")
    c = Course(
        course_code=payload.course_code.strip().upper(),
        course_name=payload.course_name.strip(),
        description=payload.description,
        is_active=True,
    )
    db.add(c)
    db.commit()
    db.refresh(c)
    return CourseOut(
        id=c.id,
        course_code=c.course_code,
        course_name=c.course_name,
        description=c.description,
        is_active=c.is_active,
    )


@router.patch("/courses/{course_id}", response_model=CourseOut)
def update_course(
    course_id: int,
    payload: CourseUpdate,
    _: User = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> CourseOut:
    c = db.get(Course, course_id)
    if not c:
        raise HTTPException(status_code=404, detail="Course not found.")
    if payload.course_name is not None:
        c.course_name = payload.course_name.strip()
    if payload.description is not None:
        c.description = payload.description
    db.commit()
    db.refresh(c)
    return CourseOut(
        id=c.id,
        course_code=c.course_code,
        course_name=c.course_name,
        description=c.description,
        is_active=c.is_active,
    )


@router.post("/courses/{course_id}/toggle-status", response_model=CourseOut)
def toggle_course_status(
    course_id: int,
    _: User = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> CourseOut:
    c = db.get(Course, course_id)
    if not c:
        raise HTTPException(status_code=404, detail="Course not found.")
    c.is_active = not c.is_active
    db.commit()
    db.refresh(c)
    return CourseOut(
        id=c.id,
        course_code=c.course_code,
        course_name=c.course_name,
        description=c.description,
        is_active=c.is_active,
    )


# --- Batches ---

def _to_batch_out(db: Session, b: Batch) -> BatchOut:
    course = db.get(Course, b.course_id)
    trainer_links = db.scalars(
        select(TrainerBatch).where(TrainerBatch.batch_id == b.id, TrainerBatch.is_active.is_(True))
    ).all()
    trainer_names = []
    for tl in trainer_links:
        t = db.get(Trainer, tl.trainer_id)
        if t:
            trainer_names.append(t.full_name)
    learner_count = len(
        db.scalars(
            select(LearnerBatch).where(
                LearnerBatch.batch_id == b.id,
                LearnerBatch.status == AssignmentStatus.ACTIVE,
            )
        ).all()
    )
    return BatchOut(
        id=b.id,
        batch_code=b.batch_code,
        batch_name=b.batch_name,
        course_id=b.course_id,
        course_name=course.course_name if course else "",
        start_date=b.start_date,
        end_date=b.end_date,
        status=b.status,
        weekly_off_override=b.weekly_off_override,
        trainer_names=trainer_names,
        learner_count=learner_count,
    )


@router.get("/batches", response_model=list[BatchOut])
def list_batches(
    _: User = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> list[BatchOut]:
    rows = db.scalars(select(Batch).order_by(Batch.created_at.desc())).all()
    return [_to_batch_out(db, b) for b in rows]


@router.post("/batches", response_model=BatchOut, status_code=status.HTTP_201_CREATED)
def create_batch(
    payload: BatchCreate,
    _: User = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> BatchOut:
    course = db.get(Course, payload.course_id)
    if not course or not course.is_active:
        raise HTTPException(status_code=400, detail="Selected course is invalid or inactive.")
    if payload.end_date < payload.start_date:
        raise HTTPException(status_code=400, detail="Batch end date cannot precede start date.")
    if db.scalar(select(Batch).where(Batch.batch_name == payload.batch_name.strip())):
        raise HTTPException(status_code=409, detail="Batch name already exists.")

    b = Batch(
        batch_code=_next_code(db, Batch, "batch_code", "BATCH"),
        batch_name=payload.batch_name.strip(),
        course_id=payload.course_id,
        start_date=payload.start_date,
        end_date=payload.end_date,
        status=BatchStatus.ACTIVE,
        weekly_off_override=payload.weekly_off_override,
    )
    db.add(b)
    db.commit()
    db.refresh(b)
    return _to_batch_out(db, b)


@router.patch("/batches/{batch_id}", response_model=BatchOut)
def update_batch(
    batch_id: int,
    payload: BatchUpdate,
    _: User = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> BatchOut:
    b = db.get(Batch, batch_id)
    if not b:
        raise HTTPException(status_code=404, detail="Batch not found.")
    if payload.batch_name is not None:
        b.batch_name = payload.batch_name.strip()
    if payload.course_id is not None:
        c = db.get(Course, payload.course_id)
        if not c:
            raise HTTPException(status_code=404, detail="Course not found.")
        b.course_id = payload.course_id
    if payload.start_date is not None:
        b.start_date = payload.start_date
    if payload.end_date is not None:
        b.end_date = payload.end_date
    if b.end_date < b.start_date:
        raise HTTPException(status_code=400, detail="Batch end date cannot precede start date.")
    if payload.status is not None:
        b.status = payload.status
    if payload.weekly_off_override is not None:
        b.weekly_off_override = payload.weekly_off_override
    db.commit()
    db.refresh(b)
    return _to_batch_out(db, b)


@router.post("/batches/{batch_id}/assign-trainers", response_model=BatchOut)
def assign_trainers_to_batch(
    batch_id: int,
    payload: AssignTrainersRequest,
    _: User = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> BatchOut:
    b = db.get(Batch, batch_id)
    if not b:
        raise HTTPException(status_code=404, detail="Batch not found.")

    existing = db.scalars(select(TrainerBatch).where(TrainerBatch.batch_id == batch_id)).all()
    target_set = set(payload.trainer_ids)
    for row in existing:
        row.is_active = row.trainer_id in target_set

    existing_ids = {r.trainer_id for r in existing}
    for tid in target_set - existing_ids:
        t = db.get(Trainer, tid)
        if not t:
            raise HTTPException(status_code=404, detail=f"Trainer {tid} not found.")
        db.add(TrainerBatch(trainer_id=tid, batch_id=batch_id, is_active=True))

    db.commit()
    return _to_batch_out(db, b)


# --- Trainers ---

def _to_trainer_out(db: Session, t: Trainer) -> TrainerOut:
    u = db.get(User, t.user_id)
    links = db.scalars(
        select(TrainerBatch).where(TrainerBatch.trainer_id == t.id, TrainerBatch.is_active.is_(True))
    ).all()
    assigned = []
    for l in links:
        b = db.get(Batch, l.batch_id)
        if b:
            assigned.append({"id": b.id, "batch_name": b.batch_name, "status": b.status.value})
    return TrainerOut(
        id=t.id,
        user_id=t.user_id,
        trainer_code=t.trainer_code,
        full_name=t.full_name,
        email=u.email,
        username=u.username,
        mobile_number=t.mobile_number,
        is_active=u.is_active,
        assigned_batches=assigned,
    )


@router.get("/trainers", response_model=list[TrainerOut])
def list_trainers(
    _: User = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> list[TrainerOut]:
    rows = db.scalars(select(Trainer).order_by(Trainer.created_at.desc())).all()
    return [_to_trainer_out(db, t) for t in rows]


@router.post("/trainers", response_model=TrainerProvisionedOut, status_code=status.HTTP_201_CREATED)
def create_trainer(
    payload: TrainerCreate,
    _: User = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> TrainerProvisionedOut:
    email = payload.email.strip().lower()
    username = payload.username.strip()
    if db.scalar(select(User).where((User.email == email) | (User.username == username))):
        raise HTTPException(status_code=409, detail="Email or username already exists.")

    temp_pw = payload.temporary_password or _generate_temp_password()
    pw_errors = validate_password_complexity(temp_pw)
    if pw_errors:
        raise HTTPException(status_code=400, detail=" ".join(pw_errors))

    u = User(
        email=email,
        username=username,
        password_hash=hash_password(temp_pw),
        role=UserRole.TRAINER,
        is_active=True,
        must_change_password=True,
    )
    db.add(u)
    db.flush()

    t = Trainer(
        user_id=u.id,
        trainer_code=_next_code(db, Trainer, "trainer_code", "TRN"),
        full_name=payload.full_name.strip(),
        mobile_number=payload.mobile_number.strip(),
    )
    db.add(t)
    db.flush()

    for bid in set(payload.batch_ids):
        if not db.get(Batch, bid):
            raise HTTPException(status_code=404, detail=f"Batch {bid} not found.")
        db.add(TrainerBatch(trainer_id=t.id, batch_id=bid, is_active=True))

    notify_account_created(db, u, temp_pw)
    db.commit()
    db.refresh(t)
    # The temporary password is disclosed exactly once, in this provisioning response.
    return TrainerProvisionedOut(**_to_trainer_out(db, t).model_dump(), temporary_password=temp_pw)


@router.patch("/trainers/{trainer_id}", response_model=TrainerOut)
def update_trainer(
    trainer_id: int,
    payload: TrainerUpdate,
    _: User = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> TrainerOut:
    t = db.get(Trainer, trainer_id)
    if not t:
        raise HTTPException(status_code=404, detail="Trainer not found.")
    if payload.full_name is not None:
        t.full_name = payload.full_name.strip()
    if payload.mobile_number is not None:
        t.mobile_number = payload.mobile_number.strip()
    db.commit()
    db.refresh(t)
    return _to_trainer_out(db, t)


@router.post("/trainers/{trainer_id}/toggle-status", response_model=TrainerOut)
def toggle_trainer_status(
    trainer_id: int,
    request: Request,
    admin: User = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> TrainerOut:
    t = db.get(Trainer, trainer_id)
    if not t:
        raise HTTPException(status_code=404, detail="Trainer not found.")
    u = db.get(User, t.user_id)
    u.is_active = not u.is_active
    if not u.is_active:
        revoke_all_user_refresh_tokens(db, u.id)
    log_security_event(
        db,
        "USER_ACTIVATED" if u.is_active else "USER_DEACTIVATED",
        u.id,
        get_client_ip(request),
        {"by_admin_id": admin.id},
    )
    db.commit()
    return _to_trainer_out(db, t)


@router.post("/trainers/{trainer_id}/reset-password", response_model=AdminPasswordResetOut)
def admin_reset_trainer_password(
    trainer_id: int,
    payload: AdminResetPasswordRequest,
    request: Request,
    admin: User = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> AdminPasswordResetOut:
    t = db.get(Trainer, trainer_id)
    if not t:
        raise HTTPException(status_code=404, detail="Trainer not found.")
    u = db.get(User, t.user_id)
    errors = validate_password_complexity(payload.temporary_password)
    if errors:
        raise HTTPException(status_code=400, detail=" ".join(errors))
    u.password_hash = hash_password(payload.temporary_password)
    u.must_change_password = True
    u.failed_login_attempts = 0
    u.locked_until = None
    revoke_all_user_refresh_tokens(db, u.id)
    log_security_event(db, "ADMIN_PASSWORD_RESET", u.id, get_client_ip(request), {"by_admin_id": admin.id})
    db.commit()
    # The temporary password is disclosed exactly once, in this reset response.
    return AdminPasswordResetOut(
        message="Trainer password reset. User must change password on next login.",
        temporary_password=payload.temporary_password,
    )


# --- Learners ---

def _to_learner_out(db: Session, l: Learner) -> LearnerOut:
    u = db.get(User, l.user_id)
    active_lb = db.scalar(
        select(LearnerBatch).where(
            LearnerBatch.learner_id == l.id,
            LearnerBatch.status == AssignmentStatus.ACTIVE,
        )
    )
    batch_name = None
    course_name = None
    batch_id = None
    if active_lb:
        batch_id = active_lb.batch_id
        b = db.get(Batch, active_lb.batch_id)
        c = db.get(Course, active_lb.course_id)
        batch_name = b.batch_name if b else None
        course_name = c.course_name if c else None
    return LearnerOut(
        id=l.id,
        user_id=l.user_id,
        learner_code=l.learner_code,
        full_name=l.full_name,
        email=u.email,
        username=u.username,
        mobile_number=l.mobile_number,
        joining_date=l.joining_date,
        is_active=u.is_active,
        active_batch_id=batch_id,
        active_batch_name=batch_name,
        active_course_name=course_name,
    )


@router.get("/learners", response_model=list[LearnerOut])
def list_learners(
    batch_id: int | None = None,
    _: User = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> list[LearnerOut]:
    rows = db.scalars(select(Learner).order_by(Learner.created_at.desc())).all()
    result = [_to_learner_out(db, l) for l in rows]
    if batch_id is not None:
        result = [r for r in result if r.active_batch_id == batch_id]
    return result


@router.post("/learners", response_model=LearnerProvisionedOut, status_code=status.HTTP_201_CREATED)
def create_learner(
    payload: LearnerCreate,
    admin: User = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> LearnerProvisionedOut:
    batch = db.get(Batch, payload.batch_id)
    if not batch or batch.status != BatchStatus.ACTIVE:
        raise HTTPException(status_code=400, detail="An active batch must be assigned during learner registration.")
    if not (batch.start_date <= payload.joining_date <= batch.end_date):
        raise HTTPException(
            status_code=400,
            detail=(
                "Joining date must fall within the assigned batch dates "
                f"({batch.start_date.isoformat()} to {batch.end_date.isoformat()})."
            ),
        )

    email = payload.email.strip().lower()
    username = payload.username.strip()
    if db.scalar(select(User).where((User.email == email) | (User.username == username))):
        raise HTTPException(status_code=409, detail="Email or username already exists.")

    temp_pw = payload.temporary_password or _generate_temp_password()
    pw_errors = validate_password_complexity(temp_pw)
    if pw_errors:
        raise HTTPException(status_code=400, detail=" ".join(pw_errors))

    u = User(
        email=email,
        username=username,
        password_hash=hash_password(temp_pw),
        role=UserRole.LEARNER,
        is_active=True,
        must_change_password=True,
    )
    db.add(u)
    db.flush()

    l = Learner(
        user_id=u.id,
        learner_code=_next_code(db, Learner, "learner_code", "LRN"),
        full_name=payload.full_name.strip(),
        mobile_number=payload.mobile_number.strip(),
        joining_date=payload.joining_date,
    )
    db.add(l)
    db.flush()

    db.add(
        LearnerBatch(
            learner_id=l.id,
            batch_id=batch.id,
            course_id=batch.course_id,
            effective_start_date=payload.joining_date,
            effective_end_date=None,
            status=AssignmentStatus.ACTIVE,
            created_by=admin.id,
        )
    )
    notify_account_created(db, u, temp_pw)
    db.commit()
    db.refresh(l)
    # The temporary password is disclosed exactly once, in this provisioning response.
    return LearnerProvisionedOut(**_to_learner_out(db, l).model_dump(), temporary_password=temp_pw)


@router.patch("/learners/{learner_id}", response_model=LearnerOut)
def update_learner(
    learner_id: int,
    payload: LearnerUpdate,
    _: User = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> LearnerOut:
    l = db.get(Learner, learner_id)
    if not l:
        raise HTTPException(status_code=404, detail="Learner not found.")
    # Validate before mutating so a rejected request leaves the row untouched.
    if payload.joining_date is not None:
        current_lb = db.scalar(
            select(LearnerBatch).where(
                LearnerBatch.learner_id == l.id,
                LearnerBatch.status == AssignmentStatus.ACTIVE,
            )
        )
        if current_lb:
            current_batch = db.get(Batch, current_lb.batch_id)
            if current_batch and not (
                current_batch.start_date <= payload.joining_date <= current_batch.end_date
            ):
                raise HTTPException(
                    status_code=400,
                    detail=(
                        "Joining date must fall within the learner's current batch dates "
                        f"({current_batch.start_date.isoformat()} to {current_batch.end_date.isoformat()})."
                    ),
                )
    if payload.full_name is not None:
        l.full_name = payload.full_name.strip()
    if payload.mobile_number is not None:
        l.mobile_number = payload.mobile_number.strip()
    if payload.joining_date is not None:
        l.joining_date = payload.joining_date
    db.commit()
    db.refresh(l)
    return _to_learner_out(db, l)


@router.post("/learners/{learner_id}/toggle-status", response_model=LearnerOut)
def toggle_learner_status(
    learner_id: int,
    request: Request,
    admin: User = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> LearnerOut:
    l = db.get(Learner, learner_id)
    if not l:
        raise HTTPException(status_code=404, detail="Learner not found.")
    u = db.get(User, l.user_id)
    u.is_active = not u.is_active
    if not u.is_active:
        revoke_all_user_refresh_tokens(db, u.id)
    log_security_event(
        db,
        "USER_ACTIVATED" if u.is_active else "USER_DEACTIVATED",
        u.id,
        get_client_ip(request),
        {"by_admin_id": admin.id},
    )
    db.commit()
    return _to_learner_out(db, l)


@router.post("/learners/{learner_id}/reset-password", response_model=AdminPasswordResetOut)
def admin_reset_learner_password(
    learner_id: int,
    payload: AdminResetPasswordRequest,
    request: Request,
    admin: User = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> AdminPasswordResetOut:
    l = db.get(Learner, learner_id)
    if not l:
        raise HTTPException(status_code=404, detail="Learner not found.")
    u = db.get(User, l.user_id)
    errors = validate_password_complexity(payload.temporary_password)
    if errors:
        raise HTTPException(status_code=400, detail=" ".join(errors))
    u.password_hash = hash_password(payload.temporary_password)
    u.must_change_password = True
    u.failed_login_attempts = 0
    u.locked_until = None
    revoke_all_user_refresh_tokens(db, u.id)
    log_security_event(db, "ADMIN_PASSWORD_RESET", u.id, get_client_ip(request), {"by_admin_id": admin.id})
    db.commit()
    # The temporary password is disclosed exactly once, in this reset response.
    return AdminPasswordResetOut(
        message="Learner password reset. User must change password on next login.",
        temporary_password=payload.temporary_password,
    )


@router.post("/learners/{learner_id}/transfer-batch")
def transfer_learner_batch(
    learner_id: int,
    payload: TransferBatchRequest,
    admin: User = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> dict:
    return schedule_or_execute_transfer(
        db=db,
        learner_id=learner_id,
        target_batch_id=payload.target_batch_id,
        effective_date=payload.effective_date,
        admin_user_id=admin.id,
    )


@router.get("/learners/{learner_id}/batch-history", response_model=list[LearnerBatchHistoryOut])
def get_learner_batch_history(
    learner_id: int,
    _: User = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> list[LearnerBatchHistoryOut]:
    rows = db.scalars(
        select(LearnerBatch)
        .where(LearnerBatch.learner_id == learner_id)
        .order_by(LearnerBatch.effective_start_date.desc())
    ).all()
    out = []
    for r in rows:
        b = db.get(Batch, r.batch_id)
        c = db.get(Course, r.course_id)
        out.append(
            LearnerBatchHistoryOut(
                id=r.id,
                batch_id=r.batch_id,
                batch_name=b.batch_name if b else "",
                course_id=r.course_id,
                course_name=c.course_name if c else "",
                effective_start_date=r.effective_start_date,
                effective_end_date=r.effective_end_date,
                status=r.status,
            )
        )
    return out


# --- System Settings ---

@router.get("/settings", response_model=SystemSettingsPayload)
def get_system_settings(
    _: User = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> SystemSettingsPayload:
    return SystemSettingsPayload(
        leave_approval_authority=get_setting_value(
            db, "leave_approval_authority", DEFAULT_SYSTEM_SETTINGS["leave_approval_authority"]
        )["mode"],
        past_leave_max_days=get_setting_value(
            db, "past_leave_max_days", DEFAULT_SYSTEM_SETTINGS["past_leave_max_days"]
        )["days"],
        trainer_correction_days=get_setting_value(
            db, "trainer_correction_days", DEFAULT_SYSTEM_SETTINGS["trainer_correction_days"]
        )["days"],
        default_weekly_offs=get_setting_value(
            db, "default_weekly_offs", DEFAULT_SYSTEM_SETTINGS["default_weekly_offs"]
        )["weekdays"],
        pending_leave_reminder_hours=get_setting_value(
            db, "pending_leave_reminder_hours", DEFAULT_SYSTEM_SETTINGS["pending_leave_reminder_hours"]
        )["hours"],
        email_notification_preferences=get_setting_value(
            db, "email_notification_preferences", DEFAULT_SYSTEM_SETTINGS["email_notification_preferences"]
        ),
    )


@router.put("/settings", response_model=SystemSettingsPayload)
def update_system_settings(
    payload: SystemSettingsPayload,
    admin: User = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> SystemSettingsPayload:
    updates = {
        "leave_approval_authority": {"mode": payload.leave_approval_authority},
        "past_leave_max_days": {"days": payload.past_leave_max_days},
        "trainer_correction_days": {"days": payload.trainer_correction_days},
        "default_weekly_offs": {"weekdays": sorted(set(payload.default_weekly_offs))},
        "pending_leave_reminder_hours": {"hours": payload.pending_leave_reminder_hours},
        "email_notification_preferences": payload.email_notification_preferences,
    }
    for key, val in updates.items():
        row = db.scalar(select(SystemSetting).where(SystemSetting.key == key))
        if row:
            row.value = val
            row.updated_by = admin.id
        else:
            db.add(SystemSetting(key=key, value=val, updated_by=admin.id))
    db.commit()
    return payload
