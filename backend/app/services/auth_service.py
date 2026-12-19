import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import (
    create_access_token,
    generate_opaque_token,
    generate_otp,
    hash_password,
    hash_token,
    password_reset_attempt_limiter,
    password_reset_request_limiter,
    password_reset_token_limiter,
    validate_password_complexity,
    verify_password,
)
from app.models.academy import Batch, Course, Learner, LearnerBatch, Trainer
from app.models.enums import AssignmentStatus, UserRole
from app.models.user import PasswordResetToken, RefreshToken, SecurityAuditLog, User
from app.schemas.auth import UserSummary


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def log_security_event(
    db: Session,
    event_type: str,
    user_id: int | None = None,
    ip_address: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    db.add(
        SecurityAuditLog(
            user_id=user_id,
            event_type=event_type,
            ip_address=ip_address,
            details=details,
        )
    )


def build_user_summary(db: Session, user: User) -> UserSummary:
    full_name = None
    code = None
    batch_id = None
    batch_name = None
    course_name = None
    joining_date = None

    if user.role == UserRole.TRAINER and user.trainer_profile:
        full_name = user.trainer_profile.full_name
        code = user.trainer_profile.trainer_code
    elif user.role == UserRole.LEARNER and user.learner_profile:
        full_name = user.learner_profile.full_name
        code = user.learner_profile.learner_code
        joining_date = user.learner_profile.joining_date
        active_lb = db.scalar(
            select(LearnerBatch)
            .where(
                LearnerBatch.learner_id == user.learner_profile.id,
                LearnerBatch.status == AssignmentStatus.ACTIVE,
            )
        )
        if active_lb:
            batch = db.get(Batch, active_lb.batch_id)
            course = db.get(Course, active_lb.course_id)
            if batch:
                batch_id = batch.id
                batch_name = batch.batch_name
            if course:
                course_name = course.course_name

    return UserSummary(
        id=user.id,
        email=user.email,
        username=user.username,
        role=user.role,
        is_active=user.is_active,
        must_change_password=user.must_change_password,
        full_name=full_name,
        code=code,
        batch_id=batch_id,
        batch_name=batch_name,
        course_name=course_name,
        joining_date=joining_date,
    )


def revoke_all_user_refresh_tokens(db: Session, user_id: int) -> None:
    now = _utcnow()
    db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )


def authenticate_user(
    db: Session,
    identifier: str,
    password: str,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> tuple[User, str, str]:
    settings = get_settings()
    now = _utcnow()
    generic_error = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid credentials or account temporarily unavailable.",
    )

    user = db.scalar(
        select(User).where(
            or_(User.email == identifier.strip().lower(), User.username == identifier.strip())
        )
    )
    if not user:
        log_security_event(db, "LOGIN_FAILED", None, ip_address, {"reason": "unknown_identifier"})
        db.commit()
        raise generic_error

    if not user.is_active:
        log_security_event(db, "LOGIN_FAILED_INACTIVE", user.id, ip_address, None)
        db.commit()
        raise generic_error

    locked_until = _ensure_utc(user.locked_until)
    if locked_until and locked_until > now:
        log_security_event(db, "LOGIN_BLOCKED_LOCKED", user.id, ip_address, None)
        db.commit()
        raise generic_error

    if not verify_password(password, user.password_hash):
        user.failed_login_attempts += 1
        if user.failed_login_attempts >= settings.ACCOUNT_LOCKOUT_ATTEMPTS:
            user.locked_until = now + timedelta(minutes=settings.ACCOUNT_LOCKOUT_MINUTES)
            log_security_event(
                db,
                "ACCOUNT_LOCKED",
                user.id,
                ip_address,
                {"attempts": user.failed_login_attempts},
            )
        else:
            log_security_event(
                db,
                "LOGIN_FAILED",
                user.id,
                ip_address,
                {"attempts": user.failed_login_attempts},
            )
        db.commit()
        raise generic_error

    user.failed_login_attempts = 0
    user.locked_until = None
    user.last_login_at = now

    raw_refresh = generate_opaque_token()
    family_id = uuid.uuid4().hex
    rt = RefreshToken(
        user_id=user.id,
        token_hash=hash_token(raw_refresh),
        family_id=family_id,
        expires_at=now + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
        ip_address=ip_address,
        user_agent=user_agent,
    )
    db.add(rt)
    log_security_event(db, "LOGIN_SUCCESS", user.id, ip_address, {"role": user.role.value})
    db.commit()
    db.refresh(user)

    access_token = create_access_token(str(user.id), user.role.value)
    return user, access_token, raw_refresh


def rotate_refresh_token(
    db: Session,
    raw_refresh_token: str,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> tuple[User, str, str]:
    settings = get_settings()
    now = _utcnow()
    token_hash = hash_token(raw_refresh_token)
    rt = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == token_hash))

    if not rt:
        log_security_event(db, "REFRESH_TOKEN_INVALID", None, ip_address, None)
        db.commit()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token.")

    if rt.revoked_at is not None:
        # Token reuse detected: revoke entire family
        db.execute(
            update(RefreshToken)
            .where(RefreshToken.family_id == rt.family_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=now)
        )
        log_security_event(
            db,
            "REFRESH_TOKEN_REUSE_DETECTED",
            rt.user_id,
            ip_address,
            {"family_id": rt.family_id},
        )
        db.commit()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Refresh token has been revoked.")

    expires_at = _ensure_utc(rt.expires_at)
    if expires_at and expires_at <= now:
        rt.revoked_at = now
        log_security_event(db, "REFRESH_TOKEN_EXPIRED", rt.user_id, ip_address, None)
        db.commit()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Refresh token expired.")

    user = db.get(User, rt.user_id)
    if not user or not user.is_active:
        rt.revoked_at = now
        db.commit()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User account inactive.")

    new_raw = generate_opaque_token()
    new_rt = RefreshToken(
        user_id=user.id,
        token_hash=hash_token(new_raw),
        family_id=rt.family_id,
        expires_at=now + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
        ip_address=ip_address,
        user_agent=user_agent,
    )
    db.add(new_rt)
    db.flush()

    rt.revoked_at = now
    rt.replaced_by_id = new_rt.id
    db.commit()

    access_token = create_access_token(str(user.id), user.role.value)
    return user, access_token, new_raw


def logout_session(db: Session, raw_refresh_token: str | None, user_id: int | None, ip_address: str | None) -> None:
    if raw_refresh_token:
        rt = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == hash_token(raw_refresh_token)))
        if rt and rt.revoked_at is None:
            rt.revoked_at = _utcnow()
            user_id = rt.user_id
    log_security_event(db, "LOGOUT", user_id, ip_address, None)
    db.commit()


def change_user_password(
    db: Session,
    user: User,
    current_password: str,
    new_password: str,
    ip_address: str | None = None,
) -> None:
    if not verify_password(current_password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Current password is incorrect.")

    if verify_password(new_password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="New password cannot be the same as your current password.",
        )

    errors = validate_password_complexity(new_password)
    if errors:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=" ".join(errors))

    user.password_hash = hash_password(new_password)
    user.must_change_password = False
    revoke_all_user_refresh_tokens(db, user.id)
    log_security_event(db, "PASSWORD_CHANGED", user.id, ip_address, None)
    db.commit()


def create_password_reset_otp(db: Session, email: str, ip_address: str | None = None) -> tuple[User | None, str | None]:
    settings = get_settings()
    user = db.scalar(
        select(User)
        .where(User.email == email.strip().lower())
        .with_for_update()
    )
    if not user or not user.is_active:
        log_security_event(db, "PASSWORD_RESET_REQUESTED_UNKNOWN", None, ip_address, None)
        db.commit()
        return None, None

    if not password_reset_request_limiter.check(f"reset_request:{user.id}"):
        log_security_event(db, "PASSWORD_RESET_REQUEST_THROTTLED", user.id, ip_address, None)
        db.commit()
        return None, None

    now = _utcnow()
    # Only one OTP may be active per account: invalidate every previous unused
    # token before issuing the new one.
    db.execute(
        update(PasswordResetToken)
        .where(
            PasswordResetToken.user_id == user.id,
            PasswordResetToken.used_at.is_(None),
        )
        .values(used_at=now)
    )
    otp = generate_otp(6)
    prt = PasswordResetToken(
        user_id=user.id,
        token_hash=hash_token(otp),
        expires_at=now + timedelta(minutes=settings.PASSWORD_RESET_EXPIRE_MINUTES),
    )
    db.add(prt)
    log_security_event(db, "PASSWORD_RESET_REQUESTED", user.id, ip_address, None)
    db.commit()
    return user, otp


def reset_password_with_otp(
    db: Session,
    email: str,
    token_or_otp: str,
    new_password: str,
    ip_address: str | None = None,
) -> None:
    now = _utcnow()
    # Lock the User row first, matching create_password_reset_otp(), so both
    # functions acquire locks in the same User -> PasswordResetToken order.
    user = db.scalar(
        select(User)
        .where(User.email == email.strip().lower())
        .with_for_update()
    )
    if not user or not user.is_active:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or expired reset token.")

    if not password_reset_attempt_limiter.check(f"reset_attempt:{user.id}"):
        log_security_event(db, "PASSWORD_RESET_ATTEMPT_THROTTLED", user.id, ip_address, None)
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many password reset attempts. Please try again later.",
        )

    # Only the most recent unused token for an account is accepted. Lock the
    # row so concurrent attempts cannot race past the attempt limit.
    prt = db.scalar(
        select(PasswordResetToken)
        .where(
            PasswordResetToken.user_id == user.id,
            PasswordResetToken.used_at.is_(None),
        )
        .order_by(PasswordResetToken.created_at.desc(), PasswordResetToken.id.desc())
        .with_for_update()
    )
    if not prt:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or expired reset token.")

    expires_at = _ensure_utc(prt.expires_at)
    if not expires_at or expires_at <= now:
        prt.used_at = now
        db.commit()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Reset token has expired.")

    attempt_key = f"reset_token:{prt.id}"
    if not password_reset_token_limiter.check(attempt_key):
        prt.used_at = now
        log_security_event(
            db,
            "PASSWORD_RESET_MAX_ATTEMPTS",
            user.id,
            ip_address,
            {"token_id": prt.id},
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many invalid reset attempts. Please request a new reset code.",
        )

    if not secrets.compare_digest(prt.token_hash, hash_token(token_or_otp.strip())):
        log_security_event(
            db,
            "PASSWORD_RESET_FAILED",
            user.id,
            ip_address,
            {"token_id": prt.id},
        )
        db.commit()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or expired reset token.")

    if verify_password(new_password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="New password cannot be the same as your current password.",
        )

    errors = validate_password_complexity(new_password)
    if errors:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=" ".join(errors))

    # Invalidate every unused token for this user, including any legacy rows
    # left active before single-active-token enforcement existed. This runs in
    # the same transaction as the password update below.
    db.execute(
        update(PasswordResetToken)
        .where(
            PasswordResetToken.user_id == user.id,
            PasswordResetToken.used_at.is_(None),
        )
        .values(used_at=now)
    )
    user.password_hash = hash_password(new_password)
    user.must_change_password = False
    user.failed_login_attempts = 0
    user.locked_until = None
    revoke_all_user_refresh_tokens(db, user.id)
    log_security_event(db, "PASSWORD_RESET_COMPLETED", user.id, ip_address, None)
    db.commit()
