"""One Genie turn: the model and the tools take turns until the model answers in text.

- Tools: the ten MCP tools, defined and run by the MCP server itself (in-process,
  same schemas, same guardrails), plus get_profile and update_preferences.
- place_order goes through the yes-check in gate.py first.
- Every model reply and every set of tool results is stored before the next call,
  so the history in the database is always a valid conversation to resume.
- Limits per turn: 8 tool calls (then the model must answer in text) and a time
  budget, so a turn ends well inside the host's 60-second function limit.

Yields events for the client: text, tool_call, tool_result, cart, done, error.
"""

import json
import logging
import time
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timezone

import anyio.to_thread
from mcp.server.mcpserver.exceptions import ToolError
from sqlalchemy import select

from app.db.models import ChatMessage, Conversation, User
from app.db.session import get_session
from app.errors import AppError
from app.genie import agent_tools, gate
from app.genie.llm import LLM, Reply, Usage
from app.genie.prompts import SYSTEM_PROMPT
from app.mcp_server.tools import _user_hash, current_user_id, mcp

log = logging.getLogger("twiggy.genie")

MAX_TOOL_CALLS = 8
TURN_BUDGET_S = 30        # no new model call starts after this; a call is capped at about 15 s
CART_TOOLS = {"add_to_cart", "update_cart_item", "clear_cart", "view_cart"}

_tools_cache: list[dict] | None = None


async def tool_definitions() -> list[dict]:
    """MCP tools as the model API wants them, then the agent-only tools. Fixed order (cacheable)."""
    global _tools_cache
    if _tools_cache is None:
        mcp_tools = [{"name": t.name, "description": t.description, "input_schema": t.input_schema}
                     for t in await mcp.list_tools()]
        _tools_cache = mcp_tools + agent_tools.TOOLS
    return _tools_cache


# ---------- history ----------

def load_history(db, conversation_id: uuid.UUID) -> list[dict]:
    rows = db.scalars(select(ChatMessage).where(ChatMessage.conversation_id == conversation_id)
                      .order_by(ChatMessage.id)).all()
    return [{"role": r.role, "kind": r.kind, "content": r.content} for r in rows]


def to_api_messages(history: list[dict]) -> list[dict]:
    """The stored history as model API messages. A reply whose tool calls never got results
    (a turn cut off by the host) gets error results, so the conversation stays valid."""
    out: list[dict] = []
    for i, entry in enumerate(history):
        out.append({"role": entry["role"], "content": entry["content"]})
        calls = [b["id"] for b in entry["content"] if b.get("type") == "tool_use"]
        answered = i + 1 < len(history) and history[i + 1]["kind"] == "tool_results"
        if calls and not answered:
            out.append({"role": "user", "content": [
                _result_block(c, False, AppError("TOOL_FAILED", "This call was interrupted.").as_dict())
                for c in calls]})
    return out


def _store(db, conversation_id, role: str, kind: str, content: list[dict], reply: Reply | None = None,
           ms: int | None = None) -> None:
    row = ChatMessage(conversation_id=conversation_id, role=role, kind=kind, content=content)
    if reply is not None:
        row.model = reply.model
        row.input_tokens = reply.usage.input_tokens
        row.output_tokens = reply.usage.output_tokens
        row.cache_read_tokens = reply.usage.cache_read_tokens
        row.cache_write_tokens = reply.usage.cache_write_tokens
        row.ms = ms
    db.add(row)


def _result_block(tool_use_id: str, ok: bool, data) -> dict:
    payload = data if ok else {"error": data}
    block = {"type": "tool_result", "tool_use_id": tool_use_id,
             "content": json.dumps(payload, ensure_ascii=False, separators=(",", ":"))}
    if not ok:
        block["is_error"] = True
    return block


# ---------- running one tool ----------

def _run_agent_tool(user_id: uuid.UUID, name: str, args: dict) -> tuple[bool, dict]:
    db = get_session()
    try:
        user = db.get(User, user_id)
        return True, agent_tools.run(db, user, name, args)
    except AppError as err:
        db.rollback()
        return False, err.as_dict()
    finally:
        db.close()


async def run_tool(user_id: uuid.UUID, history: list[dict], name: str, args: dict) -> tuple[bool, dict]:
    """(ok, data). data is the tool's structured result, or an error {code, message, hint}."""
    try:
        if not isinstance(args, dict):
            raise AppError("INVALID_ARGUMENTS", "Tool input must be an object.")
        if name in agent_tools.NAMES:
            return await anyio.to_thread.run_sync(_run_agent_tool, user_id, name, args)
        if name == "place_order":
            args = gate.check_place_order(history, args)
        token = current_user_id.set(user_id)
        try:
            result = await mcp.call_tool(name, args)
        finally:
            current_user_id.reset(token)
    except AppError as err:
        return False, err.as_dict()
    except ToolError as err:  # unknown tool or arguments that fail the schema
        return False, AppError("INVALID_ARGUMENTS", str(err)[:500]).as_dict()
    except Exception:  # noqa: BLE001  a bug must not break the conversation
        log.exception("tool %s failed", name)
        return False, AppError("TOOL_FAILED", "The tool failed unexpectedly.").as_dict()
    if result.is_error:
        return False, json.loads(result.content[0].text)["error"]
    return True, result.structured_content


# ---------- one turn ----------

async def run_turn(llm: LLM, user_id: uuid.UUID, conversation_id: uuid.UUID) -> AsyncIterator[dict]:
    """The user's message is already stored. Runs the model until it answers in text."""
    started = time.perf_counter()
    tools = await tool_definitions()
    db = get_session()
    usage, llm_calls, tool_calls, outcome = Usage(), 0, 0, "ok"
    try:
        history = load_history(db, conversation_id)
        while True:
            if time.perf_counter() - started > TURN_BUDGET_S:
                outcome = "time_budget"
                yield {"event": "error", "data": {"code": "GENIE_UNAVAILABLE", "message":
                       "That took too long. Your cart is saved; please send your message again."}}
                break

            call_started = time.perf_counter()
            reply = None
            async for piece in llm.stream(system=SYSTEM_PROMPT, tools=tools,
                                          messages=to_api_messages(history),
                                          allow_tools=tool_calls < MAX_TOOL_CALLS):
                if isinstance(piece, Reply):
                    reply = piece
                else:
                    yield {"event": "text", "data": {"text": piece}}
            llm_calls += 1
            usage.add(reply.usage)
            call_ms = int((time.perf_counter() - call_started) * 1000)
            entry = {"role": "assistant", "kind": "reply", "content": reply.content}

            uses = [b for b in reply.content if b.get("type") == "tool_use"]
            if not uses:
                _store(db, conversation_id, "assistant", "reply", reply.content, reply, call_ms)
                db.commit()
                history.append(entry)
                break

            results = []
            for use in uses:
                yield {"event": "tool_call", "data": {"id": use["id"], "name": use["name"], "input": use["input"]}}
                tool_calls += 1
                if reply.stop_reason != "tool_use":   # cut off (max_tokens, refusal): input may be partial
                    ok, data = False, AppError("INVALID_ARGUMENTS", "The tool call was cut off.").as_dict()
                elif tool_calls > MAX_TOOL_CALLS:
                    ok, data = False, AppError("TOOL_CALL_LIMIT",
                                               f"Limit of {MAX_TOOL_CALLS} tool calls per message reached.").as_dict()
                else:
                    ok, data = await run_tool(user_id, history + [entry], use["name"], use["input"])
                yield {"event": "tool_result", "data": {"id": use["id"], "name": use["name"], "ok": ok,
                                                        ("result" if ok else "error"): data}}
                if ok and use["name"] in CART_TOOLS:
                    yield {"event": "cart", "data": data}
                elif ok and use["name"] == "place_order":
                    yield {"event": "cart", "data": None}   # placing an order empties the cart
                results.append(_result_block(use["id"], ok, data))

            # The reply and its results are stored together: the history never has
            # a tool call without an answer.
            _store(db, conversation_id, "assistant", "reply", reply.content, reply, call_ms)
            _store(db, conversation_id, "user", "tool_results", results)
            db.commit()
            history += [entry, {"role": "user", "kind": "tool_results", "content": results}]
            if reply.stop_reason != "tool_use":
                outcome = reply.stop_reason
                yield {"event": "error", "data": {"code": "GENIE_UNAVAILABLE",
                                                  "message": "Genie could not finish that. Please try again."}}
                break
    except Exception as exc:  # noqa: BLE001  model API down, network, timeouts
        db.rollback()
        outcome = type(exc).__name__
        log.warning("genie turn failed: %s", outcome)
        yield {"event": "error", "data": {"code": "GENIE_UNAVAILABLE", "message":
               "Genie can't answer right now. Your cart is saved; please try again in a moment."}}
    finally:
        conv = db.get(Conversation, conversation_id)
        if conv is not None:
            conv.updated_at = datetime.now(timezone.utc)
            db.commit()
        db.close()
        ms = int((time.perf_counter() - started) * 1000)
        log.info("genie user=%s outcome=%s llm_calls=%d tool_calls=%d ms=%d", _user_hash(user_id),
                 outcome, llm_calls, tool_calls, ms)

    yield {"event": "done", "data": {
        "conversation_id": str(conversation_id), "llm_calls": llm_calls, "tool_calls": tool_calls, "ms": ms,
        "model": llm.model, "input_tokens": usage.input_tokens, "output_tokens": usage.output_tokens,
        "cache_read_tokens": usage.cache_read_tokens, "cache_write_tokens": usage.cache_write_tokens,
        "cost_usd": usage.cost_usd(llm.model)}}
