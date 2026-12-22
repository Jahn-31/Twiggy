"""Who is making this request? The single place that answers it.

Two ways in:
- MCP clients (Claude Desktop, Cursor, the graders' tests) send
  `Authorization: Bearer twg_...`, an API token.
- The Genie web app sends the `twiggy_session` httpOnly cookie, a session JWT.

Every endpoint and MCP tool gets the user from here, never from the request
body. That is what keeps one user's cart and orders invisible to another.
"""

from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.sessions import COOKIE_NAME, read_session_token
from app.auth.tokens import hash_token
from app.db.models import ApiToken, User
from app.db.session import get_db

# Writing last_used_at on every call would add a database write to every MCP request.
# Updating it at most every few minutes is accurate enough for "when was this token used".
LAST_USED_WRITE_INTERVAL = timedelta(minutes=5)


def user_from_api_token(db: Session, plain_token: str, now: datetime | None = None) -> User | None:
    """The token's owner, or None if the token is unknown or revoked."""
    now = now or datetime.now(timezone.utc)
    row = db.execute(
        select(ApiToken, User)
        .join(User, User.id == ApiToken.user_id)
        .where(ApiToken.token_hash == hash_token(plain_token), ApiToken.revoked_at.is_(None))
    ).first()
    if row is None:
        return None
    token, user = row
    if token.last_used_at is None or now - token.last_used_at > LAST_USED_WRITE_INTERVAL:
        token.last_used_at = now
        db.commit()
    return user


def user_from_session_cookie(db: Session, cookie_value: str) -> User | None:
    user_id = read_session_token(cookie_value)
    return db.get(User, user_id) if user_id else None


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def get_current_user(request: Request, db: Session = Depends(get_db)) -> User:
    """FastAPI dependency. Returns the signed-in user or answers 401."""
    auth_header = request.headers.get("authorization", "")
    if auth_header:
        scheme, _, credentials = auth_header.partition(" ")
        if scheme.lower() != "bearer" or not credentials.strip():
            raise _unauthorized("Authorization header must be 'Bearer <token>'.")
        # A bearer token that fails is a hard 401. We never fall back to the cookie,
        # so a broken token can't silently act as whoever is logged in in the browser.
        user = user_from_api_token(db, credentials.strip())
        if user is None:
            raise _unauthorized("Invalid or revoked token.")
        return user

    cookie = request.cookies.get(COOKIE_NAME)
    if cookie:
        user = user_from_session_cookie(db, cookie)
        if user is None:
            raise _unauthorized("Session expired or invalid. Please log in again.")
        return user

    raise _unauthorized("Not signed in.")


def get_session_user(request: Request, db: Session = Depends(get_db)) -> User:
    """Like get_current_user, but only a browser session counts.

    Used for managing API tokens. If a leaked MCP token could create tokens it
    would give the thief permanent access, and if it could revoke them it could
    lock the real user out. So token management needs the logged-in browser.
    """
    if request.headers.get("authorization"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="API tokens can only be managed from a signed-in browser session.",
        )
    return get_current_user(request, db)
