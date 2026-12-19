from urllib.parse import urlsplit

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_client_ip, get_current_user, require_roles
from app.core.config import get_settings
from app.core.security import auth_rate_limiter
from app.db.session import get_db
from app.models.enums import UserRole
from app.models.user import SecurityAuditLog, User
from app.schemas.auth import (
    ChangePasswordRequest,
    ForgotPasswordRequest,
    LoginRequest,
    MessageResponse,
    ResetPasswordRequest,
    SecurityAuditOut,
    TokenResponse,
    UserSummary,
)
from app.services.auth_service import (
    authenticate_user,
    build_user_summary,
    change_user_password,
    create_password_reset_otp,
    logout_session,
    reset_password_with_otp,
    rotate_refresh_token,
)

router = APIRouter(prefix="/auth", tags=["Authentication"])

REFRESH_COOKIE_NAME = "calibo_refresh_token"


def _set_refresh_cookie(response: Response, raw_token: str) -> None:
    settings = get_settings()
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=raw_token,
        httponly=True,
        secure=settings.COOKIE_SECURE,
        samesite=settings.COOKIE_SAMESITE,
        max_age=settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400,
        path="/",
    )


def _clear_refresh_cookie(response: Response) -> None:
    response.delete_cookie(key=REFRESH_COOKIE_NAME, path="/")


def _enforce_rate_limit(request: Request, action: str) -> None:
    ip = get_client_ip(request) or "unknown"
    if not auth_rate_limiter.check(f"{action}:{ip}"):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests. Please try again shortly.",
        )


def _normalize_origin(value: str) -> str | None:
    try:
        parts = urlsplit(value.strip())
        if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
            return None
        port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    host = parts.hostname.lower()
    if port is None:
        port = 443 if scheme == "https" else 80
    if ":" in host:
        host = f"[{host}]"
    return f"{scheme}://{host}:{port}"


def _validate_csrf_origin(request: Request) -> None:
    """Reject cookie-authenticated state changes from untrusted browser origins.

    Browsers send ``Origin`` on cross-origin and same-origin POST requests; the
    ``Referer`` header is used as a fallback. If neither header is present the
    request is treated as a non-browser client (SameSite cookies remain the
    baseline protection for browser requests).
    """
    allowed = _normalize_origin(get_settings().FRONTEND_ORIGIN)
    origin = request.headers.get("origin")
    if origin is not None:
        candidate = _normalize_origin(origin)
        if candidate is None or allowed is None or candidate != allowed:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid request origin.")
        return
    referer = request.headers.get("referer")
    if referer:
        candidate = _normalize_origin(referer)
        if candidate is None or allowed is None or candidate != allowed:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid request origin.")


@router.post("/login", response_model=TokenResponse)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> TokenResponse:
    _enforce_rate_limit(request, "login")
    user, access_token, raw_refresh = authenticate_user(
        db=db,
        identifier=payload.identifier,
        password=payload.password,
        ip_address=get_client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )
    _set_refresh_cookie(response, raw_refresh)
    return TokenResponse(access_token=access_token, user=build_user_summary(db, user))


@router.post("/refresh", response_model=TokenResponse)
def refresh(
    request: Request,
    response: Response,
    calibo_refresh_token: str | None = Cookie(default=None),
    db: Session = Depends(get_db),
) -> TokenResponse:
    _enforce_rate_limit(request, "refresh")
    _validate_csrf_origin(request)
    if not calibo_refresh_token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Refresh token missing.")
    user, access_token, new_raw_refresh = rotate_refresh_token(
        db=db,
        raw_refresh_token=calibo_refresh_token,
        ip_address=get_client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )
    _set_refresh_cookie(response, new_raw_refresh)
    return TokenResponse(access_token=access_token, user=build_user_summary(db, user))


@router.post("/logout", response_model=MessageResponse)
def logout(
    request: Request,
    response: Response,
    calibo_refresh_token: str | None = Cookie(default=None),
    db: Session = Depends(get_db),
) -> MessageResponse:
    _enforce_rate_limit(request, "logout")
    _validate_csrf_origin(request)
    logout_session(db, calibo_refresh_token, None, get_client_ip(request))
    _clear_refresh_cookie(response)
    return MessageResponse(message="Logged out successfully.")


@router.post("/change-password", response_model=MessageResponse)
def change_password(
    payload: ChangePasswordRequest,
    request: Request,
    response: Response,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MessageResponse:
    change_user_password(
        db=db,
        user=current_user,
        current_password=payload.current_password,
        new_password=payload.new_password,
        ip_address=get_client_ip(request),
    )
    _clear_refresh_cookie(response)
    return MessageResponse(message="Password changed successfully. Please sign in again.")


@router.post("/forgot-password", response_model=MessageResponse)
def forgot_password(
    payload: ForgotPasswordRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> MessageResponse:
    _enforce_rate_limit(request, "forgot_password")
    user, otp = create_password_reset_otp(db, payload.email, get_client_ip(request))
    if user and otp:
        from app.services.notification_service import queue_email_notification

        queue_email_notification(
            db=db,
            recipient_email=user.email,
            event_type="PASSWORD_RESET",
            subject="Calibo AI Academy — Password Reset Code",
            body_text=(
                f"Your password reset code is: {otp}\n"
                f"This code expires in {get_settings().PASSWORD_RESET_EXPIRE_MINUTES} minutes.\n"
                "If you did not request this, please contact your administrator."
            ),
            notification_id=None,
        )
        db.commit()
    return MessageResponse(message="If an active account exists for that email, a reset code has been sent.")


@router.post("/reset-password", response_model=MessageResponse)
def reset_password(
    payload: ResetPasswordRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> MessageResponse:
    _enforce_rate_limit(request, "reset_password")
    reset_password_with_otp(
        db=db,
        email=payload.email,
        token_or_otp=payload.token_or_otp,
        new_password=payload.new_password,
        ip_address=get_client_ip(request),
    )
    _clear_refresh_cookie(response)
    return MessageResponse(message="Password has been reset. Please sign in with your new password.")


@router.get("/me", response_model=UserSummary)
def me(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> UserSummary:
    return build_user_summary(db, current_user)


@router.get("/security-audit-logs", response_model=list[SecurityAuditOut])
def list_security_audit_logs(
    limit: int = 100,
    _: User = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> list[SecurityAuditOut]:
    rows = db.query(SecurityAuditLog).order_by(SecurityAuditLog.created_at.desc()).limit(min(limit, 500)).all()
    return [
        SecurityAuditOut(
            id=r.id,
            user_id=r.user_id,
            event_type=r.event_type,
            ip_address=r.ip_address,
            details=r.details,
            created_at=r.created_at,
        )
        for r in rows
    ]
