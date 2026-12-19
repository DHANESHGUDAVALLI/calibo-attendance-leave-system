import ipaddress
from collections.abc import Callable
from functools import lru_cache

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import decode_access_token
from app.db.session import get_db
from app.models.enums import UserRole
from app.models.user import User
from app.services.auth_service import log_security_event

bearer_scheme = HTTPBearer(auto_error=False)

#: Machine-readable 403 detail returned when a user still has a temporary password.
PASSWORD_CHANGE_REQUIRED = "PASSWORD_CHANGE_REQUIRED"

#: Routes that a user with ``must_change_password`` may still call, so the client
#: can read its own profile, change the password, and sign out.
PASSWORD_CHANGE_ALLOWED_PATHS = frozenset(
    {
        "/api/v1/auth/me",
        "/api/v1/auth/change-password",
        "/api/v1/auth/logout",
    }
)


@lru_cache(maxsize=16)
def _trusted_proxy_networks(
    raw: str,
) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for part in (raw or "").split(","):
        candidate = part.strip()
        if not candidate:
            continue
        try:
            networks.append(ipaddress.ip_network(candidate, strict=False))
        except ValueError:
            # Invalid entries are ignored (fail closed: not trusted).
            continue
    return tuple(networks)


def _parse_ip(value: str | None) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    if not value:
        return None
    try:
        return ipaddress.ip_address(value.strip())
    except ValueError:
        return None


def _is_trusted_proxy(
    host: str | None,
    networks: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...],
) -> bool:
    ip = _parse_ip(host)
    if ip is None:
        return False
    return any(ip in network for network in networks)


def get_client_ip(request: Request) -> str | None:
    direct_host = request.client.host if request.client else None
    settings = get_settings()
    networks = _trusted_proxy_networks((settings.TRUSTED_PROXIES or "").strip())

    # Never trust forwarding headers unless the direct peer is a configured proxy.
    if not networks or not _is_trusted_proxy(direct_host, networks):
        return direct_host

    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        candidates = [part.strip() for part in forwarded.split(",") if part.strip()]
        # Walk from the right (closest to our trusted proxy) and return the first
        # address that is not itself a trusted proxy. This prevents a client from
        # spoofing its address by prepending entries to X-Forwarded-For.
        for candidate in reversed(candidates):
            if _is_trusted_proxy(candidate, networks):
                continue
            ip = _parse_ip(candidate)
            if ip is None:
                # Malformed chain: fail closed to the direct peer address.
                return direct_host
            return str(ip)
        if candidates:
            first_ip = _parse_ip(candidates[0])
            if first_ip is not None:
                return str(first_ip)
        return direct_host

    real_ip = request.headers.get("x-real-ip")
    if real_ip:
        parsed = _parse_ip(real_ip)
        if parsed is not None:
            return str(parsed)
    return direct_host


def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    if not credentials or not credentials.credentials:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required.")

    try:
        payload = decode_access_token(credentials.credentials)
        user_id = int(payload["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired access token.")

    user = db.get(User, user_id)
    if not user or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User account is inactive or not found.")

    # Forced first-login password change is enforced for every authenticated
    # endpoint (``require_roles`` builds on this dependency, so RBAC routes are
    # covered too).
    if user.must_change_password and request.url.path not in PASSWORD_CHANGE_ALLOWED_PATHS:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=PASSWORD_CHANGE_REQUIRED)

    return user


def require_roles(*allowed_roles: UserRole) -> Callable[..., User]:
    def dependency(
        request: Request,
        current_user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> User:
        if current_user.role not in allowed_roles:
            log_security_event(
                db,
                "RBAC_VIOLATION",
                current_user.id,
                get_client_ip(request),
                {"required": [r.value for r in allowed_roles], "actual": current_user.role.value, "path": request.url.path},
            )
            db.commit()
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient permissions.")
        return current_user

    return dependency
