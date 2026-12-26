"""Web login sessions as signed JWTs (sent to the browser in an httpOnly cookie).

The JWT carries only the user id and expiry, signed with JWT_SECRET, so the
server can trust it without a database lookup. httpOnly means page JavaScript
cannot read it, so an XSS bug cannot steal the session.
"""

import uuid
from datetime import datetime, timedelta, timezone

import jwt

from app.config import settings

ALGORITHM = "HS256"
ISSUER = "twiggy"
COOKIE_NAME = "twiggy_session"


def secret() -> str:
    """JWT_SECRET, or an error: an empty key would sign sessions and hash IPs with no secret at all."""
    if not settings.jwt_secret:
        raise RuntimeError("JWT_SECRET is not set (backend/.env).")
    return settings.jwt_secret


def create_session_token(user_id: uuid.UUID, now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "iss": ISSUER,
        "iat": now,
        "exp": now + timedelta(hours=settings.session_ttl_hours),
    }
    return jwt.encode(payload, secret(), algorithm=ALGORITHM)


def read_session_token(token: str) -> uuid.UUID | None:
    """User id if the token is genuine and unexpired, else None. Never raises."""
    try:
        payload = jwt.decode(
            token, secret(), algorithms=[ALGORITHM], issuer=ISSUER,
            options={"require": ["sub", "exp", "iss"]},
        )
        return uuid.UUID(payload["sub"])
    except (jwt.InvalidTokenError, ValueError):
        return None
