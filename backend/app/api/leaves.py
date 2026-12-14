from datetime import date
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_roles
from app.core.storage import (
    LocalStorageService,
    StorageError,
    StorageService,
    get_storage_service,
    sanitize_filename,
)
from app.db.session import get_db
from app.models.academy import Batch, Learner, Trainer, TrainerBatch
from app.models.enums import HalfDaySession, LeaveStatus, LeaveType, UserRole
from app.models.leave import LeaveApplication, LeaveApproval, LeaveDocument
from app.models.user import User
from app.schemas.leave import (
    LeaveApplicationOut,
    LeaveApprovalOut,
    LeaveDecisionRequest,
    LeaveDocumentOut,
    LeaveRevokeRequest,
)
from app.services.attendance_service import assert_trainer_assigned_to_batch
from app.services.calendar_service import get_working_days_in_range
from app.services.leave_service import (
    approve_leave_application,
    cancel_pending_leave,
    reject_leave_application,
    revoke_approved_leave,
    submit_leave_application,
)

router = APIRouter(prefix="/leaves", tags=["Leave Management"])


def _to_leave_out(db: Session, app_obj: LeaveApplication) -> LeaveApplicationOut:
    learner = db.get(Learner, app_obj.learner_id)
    batch = db.get(Batch, app_obj.batch_id)
    docs = db.scalars(
        select(LeaveDocument).where(LeaveDocument.leave_application_id == app_obj.id)
    ).all()
    approvals = db.scalars(
        select(LeaveApproval)
        .where(LeaveApproval.leave_application_id == app_obj.id)
        .order_by(LeaveApproval.created_at.asc())
    ).all()

    if app_obj.leave_type == LeaveType.HALF_DAY:
        days_count = 0.5
    else:
        days_count = float(len(get_working_days_in_range(db, batch, app_obj.from_date, app_obj.to_date))) if batch else 0.0

    return LeaveApplicationOut(
        id=app_obj.id,
        learner_id=app_obj.learner_id,
        learner_code=learner.learner_code if learner else "",
        learner_name=learner.full_name if learner else "",
        batch_id=app_obj.batch_id,
        batch_name=batch.batch_name if batch else "",
        leave_type=app_obj.leave_type,
        half_day_session=app_obj.half_day_session,
        from_date=app_obj.from_date,
        to_date=app_obj.to_date,
        working_days_count=days_count,
        reason=app_obj.reason,
        status=app_obj.status,
        submitted_at=app_obj.submitted_at,
        documents=[
            LeaveDocumentOut(
                id=d.id,
                original_filename=d.original_filename,
                mime_type=d.mime_type,
                file_size_bytes=d.file_size_bytes,
                created_at=d.created_at,
            )
            for d in docs
        ],
        approvals=[
            LeaveApprovalOut(
                id=a.id,
                action=a.action,
                actor_id=a.actor_id,
                actor_role=a.actor_role,
                remarks=a.remarks,
                created_at=a.created_at,
            )
            for a in approvals
        ],
    )


@router.post("", response_model=LeaveApplicationOut, status_code=status.HTTP_201_CREATED)
async def apply_for_leave(
    leave_type: LeaveType = Form(...),
    from_date: date = Form(...),
    to_date: date = Form(...),
    reason: str = Form(...),
    half_day_session: HalfDaySession | None = Form(default=None),
    document: UploadFile | None = File(default=None),
    current_user: User = Depends(require_roles(UserRole.LEARNER)),
    db: Session = Depends(get_db),
    storage: StorageService = Depends(get_storage_service),
) -> LeaveApplicationOut:
    file_data = None
    if document is not None and document.filename:
        raw_bytes = await document.read()
        file_data = (document.filename, document.content_type, raw_bytes)

    app_obj = submit_leave_application(
        db=db,
        learner_user=current_user,
        leave_type=leave_type,
        half_day_session=half_day_session,
        from_date=from_date,
        to_date=to_date,
        reason=reason,
        file_data=file_data,
        storage=storage,
    )
    return _to_leave_out(db, app_obj)


@router.get("", response_model=list[LeaveApplicationOut])
def list_leaves(
    batch_id: int | None = None,
    learner_id: int | None = None,
    status_filter: LeaveStatus | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[LeaveApplicationOut]:
    q = select(LeaveApplication)
    if current_user.role == UserRole.LEARNER:
        learner = db.scalar(select(Learner).where(Learner.user_id == current_user.id))
        if not learner:
            return []
        q = q.where(LeaveApplication.learner_id == learner.id)
    elif current_user.role == UserRole.TRAINER:
        trainer = db.scalar(select(Trainer).where(Trainer.user_id == current_user.id))
        if not trainer:
            return []
        assigned_batch_ids = [
            tb.batch_id
            for tb in db.scalars(
                select(TrainerBatch).where(TrainerBatch.trainer_id == trainer.id, TrainerBatch.is_active.is_(True))
            ).all()
        ]
        if not assigned_batch_ids:
            return []
        q = q.where(LeaveApplication.batch_id.in_(assigned_batch_ids))

    if batch_id is not None:
        q = q.where(LeaveApplication.batch_id == batch_id)
    if learner_id is not None and current_user.role != UserRole.LEARNER:
        q = q.where(LeaveApplication.learner_id == learner_id)
    if status_filter is not None:
        q = q.where(LeaveApplication.status == status_filter)

    rows = db.scalars(q.order_by(LeaveApplication.submitted_at.desc())).all()
    return [_to_leave_out(db, r) for r in rows]


@router.get("/{leave_id}", response_model=LeaveApplicationOut)
def get_leave_detail(
    leave_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> LeaveApplicationOut:
    app_obj = db.get(LeaveApplication, leave_id)
    if not app_obj:
        raise HTTPException(status_code=404, detail="Leave application not found.")
    if current_user.role == UserRole.LEARNER:
        learner = db.scalar(select(Learner).where(Learner.user_id == current_user.id))
        if not learner or app_obj.learner_id != learner.id:
            raise HTTPException(status_code=403, detail="Access denied.")
    elif current_user.role == UserRole.TRAINER:
        assert_trainer_assigned_to_batch(db, current_user, app_obj.batch_id)
    return _to_leave_out(db, app_obj)


@router.get("/{leave_id}/document-url")
def get_leave_document_url(
    leave_id: int,
    request: Request,
    download: bool = False,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: StorageService = Depends(get_storage_service),
) -> dict[str, str]:
    app_obj = db.get(LeaveApplication, leave_id)
    if not app_obj:
        raise HTTPException(status_code=404, detail="Leave application not found.")
    if current_user.role == UserRole.LEARNER:
        learner = db.scalar(select(Learner).where(Learner.user_id == current_user.id))
        if not learner or app_obj.learner_id != learner.id:
            raise HTTPException(status_code=403, detail="Access denied.")
    elif current_user.role == UserRole.TRAINER:
        assert_trainer_assigned_to_batch(db, current_user, app_obj.batch_id)

    doc = db.scalar(select(LeaveDocument).where(LeaveDocument.leave_application_id == app_obj.id))
    if not doc:
        raise HTTPException(status_code=404, detail="No supporting document attached.")

    url = storage.generate_download_url(doc.s3_key, doc.original_filename, inline=not download)
    if url.startswith("/"):
        # Local adapter returns an API-relative signed URL; make it absolute so the
        # browser can open it from any origin.
        url = f"{str(request.base_url).rstrip('/')}{url}"
    return {"url": url, "filename": doc.original_filename, "mime_type": doc.mime_type}


@router.get("/documents/download")
def download_stored_document(
    token: str,
    db: Session = Depends(get_db),
    storage: StorageService = Depends(get_storage_service),
) -> Response:
    """Serve a locally stored document for a short-lived signed URL.

    The URL is minted only after the document RBAC checks in
    ``get_leave_document_url``, so the signature itself is the bearer of the
    access decision. S3 deployments use presigned URLs instead and never hit this
    route.
    """
    if not isinstance(storage, LocalStorageService):
        raise HTTPException(status_code=404, detail="Document not found.")
    try:
        key, filename, inline = storage.resolve_download_token(token)
    except StorageError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    doc = db.scalar(select(LeaveDocument).where(LeaveDocument.s3_key == key))
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")
    try:
        content = storage.read_bytes(key)
    except StorageError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    disposition = "inline" if inline else "attachment"
    return Response(
        content=content,
        media_type=doc.mime_type,
        headers={
            "Content-Disposition": f'{disposition}; filename="{sanitize_filename(filename)}"',
            "Cache-Control": "private, no-store",
        },
    )


@router.post("/{leave_id}/cancel", response_model=LeaveApplicationOut)
def cancel_leave(
    leave_id: int,
    current_user: User = Depends(require_roles(UserRole.LEARNER)),
    db: Session = Depends(get_db),
) -> LeaveApplicationOut:
    app_obj = cancel_pending_leave(db, current_user, leave_id)
    return _to_leave_out(db, app_obj)


@router.post("/{leave_id}/approve", response_model=LeaveApplicationOut)
def approve_leave(
    leave_id: int,
    payload: LeaveDecisionRequest,
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.TRAINER)),
    db: Session = Depends(get_db),
) -> LeaveApplicationOut:
    app_obj = approve_leave_application(db, current_user, leave_id, payload.remarks)
    return _to_leave_out(db, app_obj)


@router.post("/{leave_id}/reject", response_model=LeaveApplicationOut)
def reject_leave(
    leave_id: int,
    payload: LeaveDecisionRequest,
    current_user: User = Depends(require_roles(UserRole.ADMIN, UserRole.TRAINER)),
    db: Session = Depends(get_db),
) -> LeaveApplicationOut:
    app_obj = reject_leave_application(db, current_user, leave_id, payload.remarks)
    return _to_leave_out(db, app_obj)


@router.post("/{leave_id}/revoke", response_model=LeaveApplicationOut)
def revoke_leave(
    leave_id: int,
    payload: LeaveRevokeRequest,
    admin: User = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> LeaveApplicationOut:
    app_obj = revoke_approved_leave(db, admin, leave_id, payload.reason)
    return _to_leave_out(db, app_obj)
