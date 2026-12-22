"""Create, list and revoke MCP API tokens from the Genie web app.

Only a browser session can call these (get_session_user). A user may hold
several tokens, one per client (Claude Desktop, Cursor, ...), so revoking one
client's token leaves the others working.
"""

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth.current_user import get_session_user
from app.auth.schemas import TokenCreatedOut, TokenCreateIn, TokenOut
from app.auth.tokens import new_api_token
from app.db.models import ApiToken, TokenKind, User
from app.db.session import get_db

router = APIRouter(prefix="/api/tokens", tags=["tokens"])

# Enough for every client a person might connect; stops a script minting thousands.
MAX_ACTIVE_TOKENS = 10
LIST_LIMIT = 50


def _active_count(db: Session, user: User) -> int:
    return db.scalar(
        select(func.count()).select_from(ApiToken)
        .where(ApiToken.user_id == user.id, ApiToken.revoked_at.is_(None))
    )


@router.post("", response_model=TokenCreatedOut, status_code=status.HTTP_201_CREATED)
def create_token(body: TokenCreateIn, user: User = Depends(get_session_user),
                 db: Session = Depends(get_db)):
    if _active_count(db, user) >= MAX_ACTIVE_TOKENS:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"You already have {MAX_ACTIVE_TOKENS} active tokens. Revoke one first.",
        )
    plain, token_hash = new_api_token()
    name = body.name.strip() if body.name and body.name.strip() else None
    token = ApiToken(user_id=user.id, token_hash=token_hash, kind=TokenKind.MCP,
                     name=name, hint=plain[-4:])
    db.add(token)
    db.commit()
    return TokenCreatedOut(**TokenOut.model_validate(token).model_dump(), token=plain)


@router.get("", response_model=list[TokenOut])
def list_tokens(user: User = Depends(get_session_user), db: Session = Depends(get_db)):
    """The user's tokens, newest first, revoked ones included (marked by revoked_at)."""
    return db.scalars(
        select(ApiToken).where(ApiToken.user_id == user.id)
        .order_by(ApiToken.created_at.desc()).limit(LIST_LIMIT)
    ).all()


@router.delete("/{token_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_token(token_id: uuid.UUID, user: User = Depends(get_session_user),
                 db: Session = Depends(get_db)):
    """Revoke a token. The row is kept with revoked_at set, as a record.

    Another user's token answers 404, the same as a token that doesn't exist,
    so callers can't learn which ids are real. Revoking twice is harmless.
    """
    token = db.get(ApiToken, token_id)
    if token is None or token.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Token not found.")
    if token.revoked_at is None:
        token.revoked_at = datetime.now(timezone.utc)
        db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
