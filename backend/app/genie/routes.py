"""Genie over HTTP.

POST /api/genie/chat streams one turn as Server-Sent Events. Signed in with the
session cookie (web app) or a bearer token (evals, scripts), like every other route.
Before streaming: the spend guard, the conversation check and storing the message,
so a refused request is a normal JSON error with a status code.
"""

import json
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth.current_user import get_current_user
from app.config import settings
from app.db.models import ChatMessage, Conversation, User
from app.db.session import get_db
from app.errors import AppError
from app.genie.agent import run_turn
from app.genie.llm import LLM, get_llm

router = APIRouter(prefix="/api/genie", tags=["genie"])

MAX_USER_MESSAGES_PER_CONVERSATION = 40   # long chats get slow and costly; start a fresh one
HOUR, DAY = timedelta(hours=1), timedelta(days=1)


class ChatIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conversation_id: uuid.UUID | None = None
    message: str = Field(min_length=1, max_length=1000)

    @field_validator("message")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("Message is empty.")
        return v.strip()


def _typed_messages_since(db: Session, since: datetime, user_id: uuid.UUID | None = None) -> int:
    q = select(func.count()).select_from(ChatMessage).where(ChatMessage.kind == "text",
                                                           ChatMessage.created_at >= since)
    if user_id is not None:
        q = q.join(Conversation).where(Conversation.user_id == user_id)
    return db.scalar(q)


def check_spend_guard(db: Session, user: User, now: datetime) -> None:
    """Counted in the database: on serverless hosting an in-memory counter resets per instance."""
    if _typed_messages_since(db, now - HOUR, user.id) >= settings.genie_user_hourly_limit:
        raise AppError("GENIE_RATE_LIMITED",
                       f"You can send up to {settings.genie_user_hourly_limit} messages an hour to Genie.")
    if _typed_messages_since(db, now - DAY) >= settings.genie_daily_limit:
        raise AppError("GENIE_RATE_LIMITED", "Genie has reached today's message limit. Try again tomorrow.")


def _own_conversation(db: Session, user: User, conversation_id: uuid.UUID) -> Conversation:
    conv = db.get(Conversation, conversation_id)
    if conv is None or conv.user_id != user.id:   # someone else's looks the same as none
        raise AppError("CONVERSATION_NOT_FOUND", "No such conversation.")
    return conv


async def _sse(events):
    async for e in events:
        yield f"event: {e['event']}\ndata: {json.dumps(e['data'], ensure_ascii=False, default=str)}\n\n"


@router.post("/chat")
def chat(body: ChatIn, user: User = Depends(get_current_user), db: Session = Depends(get_db),
         llm: LLM | None = Depends(get_llm)):
    if llm is None:
        raise AppError("GENIE_UNAVAILABLE", "Genie is not configured on this server.")
    now = datetime.now(timezone.utc)
    check_spend_guard(db, user, now)

    if body.conversation_id is None:
        conv = Conversation(user_id=user.id)
        db.add(conv)
        db.flush()
    else:
        conv = _own_conversation(db, user, body.conversation_id)
        typed = db.scalar(select(func.count()).select_from(ChatMessage).where(
            ChatMessage.conversation_id == conv.id, ChatMessage.kind == "text"))
        if typed >= MAX_USER_MESSAGES_PER_CONVERSATION:
            raise AppError("CONVERSATION_FULL", "This conversation is full.")
    db.add(ChatMessage(conversation_id=conv.id, role="user", kind="text",
                       content=[{"type": "text", "text": body.message}]))
    db.commit()

    user_id, conversation_id = user.id, conv.id   # plain values: the request's session closes first

    async def events():
        yield {"event": "conversation", "data": {"conversation_id": str(conversation_id)}}
        async for e in run_turn(llm, user_id, conversation_id):
            yield e

    return StreamingResponse(_sse(events()), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/conversations")
def list_conversations(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    convs = db.scalars(select(Conversation).where(Conversation.user_id == user.id)
                       .order_by(Conversation.updated_at.desc()).limit(20)).all()
    out = []
    for c in convs:
        first = db.scalar(select(ChatMessage).where(ChatMessage.conversation_id == c.id,
                                                    ChatMessage.kind == "text").order_by(ChatMessage.id).limit(1))
        out.append({"conversation_id": str(c.id), "updated_at": c.updated_at,
                    "title": first.content[0]["text"][:60] if first else ""})
    return {"conversations": out}


@router.get("/conversations/{conversation_id}")
def get_conversation(conversation_id: uuid.UUID, user: User = Depends(get_current_user),
                     db: Session = Depends(get_db)):
    """The conversation as the chat window shows it: messages, tool calls and results."""
    conv = _own_conversation(db, user, conversation_id)
    items = []
    for m in conv.messages:
        for block in m.content:
            kind = block.get("type")
            if kind == "text" and m.kind == "text":
                items.append({"type": "user", "text": block["text"]})
            elif kind == "text":
                items.append({"type": "assistant", "text": block["text"]})
            elif kind == "tool_use":
                items.append({"type": "tool_call", "id": block["id"], "name": block["name"],
                              "input": block["input"]})
            elif kind == "tool_result":
                data = json.loads(block["content"])
                ok = not block.get("is_error")
                items.append({"type": "tool_result", "id": block["tool_use_id"], "ok": ok,
                              ("result" if ok else "error"): data if ok else data.get("error")})
    return {"conversation_id": str(conv.id), "items": items}
