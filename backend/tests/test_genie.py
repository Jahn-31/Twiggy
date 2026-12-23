"""Genie agent, with a scripted model in place of the real one.

The script decides what the "model" says and which tools it calls; everything else
is real: the tools, the database, the yes-check, storage and the SSE stream.
So these tests pin down what code guarantees, whatever a real model does.
"""

import json

import pytest

from app.genie import gate
from app.genie.llm import Reply, Usage, get_llm
from app.main import app
from tests.conftest import requires_db


# ---------- the yes-check on its own ----------

@pytest.mark.parametrize("text", ["yes", "Yes!", "haan", "haan kar do", "ok place it", "yes please",
                                  "go ahead", "theek hai", "confirm", "हाँ", "sure, place the order"])
def test_plain_yes(text):
    assert gate.is_plain_yes(text)


@pytest.mark.parametrize("text", ["no", "yes but add a coke", "haan lekin 2 kar do", "wait", "what is the eta?",
                                  "ok make it two", "nahi", "please", "place it at my office", "",
                                  "yes yes yes yes yes yes yes yes yes yes yes"])
def test_not_plain_yes(text):
    assert not gate.is_plain_yes(text)


def test_total_may_appear_in_the_yes():
    assert gate.is_plain_yes("yes 2,401", total=2401)
    assert gate.is_plain_yes("haan ₹2401 confirm", total=2401)
    assert not gate.is_plain_yes("yes 2400", total=2401)


# ---------- a scripted model ----------

class ScriptedLLM:
    """Each step is a function(messages) -> content blocks. Records every call."""
    model = "claude-haiku-5-5"

    def __init__(self, *steps):
        self.steps = list(steps)
        self.calls = []

    async def stream(self, *, system, tools, messages, allow_tools):
        self.calls.append({"messages": messages, "allow_tools": allow_tools, "tools": tools})
        content = self.steps.pop(0)(messages)
        for block in content:
            if block["type"] == "text":
                yield block["text"]
        stop = "tool_use" if any(b["type"] == "tool_use" for b in content) else "end_turn"
        yield Reply(content=content, stop_reason=stop, model=self.model, usage=Usage(1000, 50, 800, 0))


_n = 0


def use(name, **args):
    global _n
    _n += 1
    return {"type": "tool_use", "id": f"toolu_{_n}", "name": name, "input": args}


def say(text):
    return lambda _m: [{"type": "text", "text": text}]


def call(*uses):
    return lambda _m: list(uses)


def last_result(messages, name):
    """Data of the latest result for a tool name, from the model-API messages."""
    names = {}
    found = None
    for m in messages:
        for b in m["content"] if isinstance(m["content"], list) else []:
            if b.get("type") == "tool_use":
                names[b["id"]] = b["name"]
            elif b.get("type") == "tool_result" and names.get(b["tool_use_id"]) == name:
                found = json.loads(b["content"])
    return found


def place_with_latest_preview(messages):
    preview = last_result(messages, "preview_order")
    return [use("place_order", confirmation_id=preview["confirmation_id"])]


@pytest.fixture
def genie(api):
    """genie(llm) installs a scripted model; chat(headers, text, conv) returns the SSE events."""
    def install(llm):
        app.dependency_overrides[get_llm] = lambda: llm
        return llm
    yield install
    app.dependency_overrides.pop(get_llm, None)


def chat(api, headers, message, conversation_id=None):
    body = {"message": message}
    if conversation_id:
        body["conversation_id"] = conversation_id
    with api.stream("POST", "/api/genie/chat", json=body, headers=headers) as r:
        assert r.status_code == 200, r.read()
        assert r.headers["content-type"].startswith("text/event-stream")
        raw = r.read().decode()
    events = []
    for chunk in raw.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in chunk.split("\n"))
        events.append((lines["event"], json.loads(lines["data"])))
    return events


def of(events, name):
    return [d for e, d in events if e == name]


def conv_id(events):
    return of(events, "conversation")[0]["conversation_id"]


def orders_of(db, user):
    from sqlalchemy import select
    from app.db.models import Order
    db.expire_all()
    return db.scalars(select(Order).where(Order.user_id == user.id)).all()


# ---------- conversations ----------

@requires_db
def test_text_reply_streams_and_is_stored(api, genie, token_user):
    h, _ = token_user()
    llm = genie(ScriptedLLM(say("Namaste! Kya khaoge?")))
    events = chat(api, h, "hi")
    assert [e for e, _ in events] == ["conversation", "text", "done"]
    assert of(events, "text")[0]["text"] == "Namaste! Kya khaoge?"
    done = of(events, "done")[0]
    assert done["llm_calls"] == 1 and done["tool_calls"] == 0
    assert done["input_tokens"] == 1000 and done["cost_usd"] > 0
    # The model got the system prompt's tools: the ten MCP tools plus the two agent tools
    names = [t["name"] for t in llm.calls[0]["tools"]]
    assert len(names) == 12 and {"place_order", "update_preferences", "get_profile"} <= set(names)

    shown = api.get(f"/api/genie/conversations/{conv_id(events)}", headers=h).json()
    assert shown["items"] == [{"type": "user", "text": "hi"}, {"type": "assistant", "text": "Namaste! Kya khaoge?"}]
    listed = api.get("/api/genie/conversations", headers=h).json()["conversations"]
    assert listed[0]["title"] == "hi"


@requires_db
def test_history_is_sent_back_on_the_next_turn(api, genie, token_user):
    h, _ = token_user()
    llm = genie(ScriptedLLM(say("First."), say("Second.")))
    cid = conv_id(chat(api, h, "one"))
    chat(api, h, "two", cid)
    sent = llm.calls[1]["messages"]
    assert [m["role"] for m in sent] == ["user", "assistant", "user"]
    assert sent[2]["content"][0]["text"] == "two"


@requires_db
def test_someone_elses_conversation_is_not_found(api, genie, token_user):
    h1, _ = token_user()
    h2, _ = token_user()
    genie(ScriptedLLM(say("ok")))
    cid = conv_id(chat(api, h1, "hello"))
    r = api.post("/api/genie/chat", json={"message": "hi", "conversation_id": cid}, headers=h2)
    assert r.status_code == 404 and r.json()["error"]["code"] == "CONVERSATION_NOT_FOUND"
    assert api.get(f"/api/genie/conversations/{cid}", headers=h2).status_code == 404


@requires_db
def test_chat_needs_sign_in_and_a_message(api, genie, token_user):
    genie(ScriptedLLM())
    assert api.post("/api/genie/chat", json={"message": "hi"}).status_code == 401
    h, _ = token_user()
    assert api.post("/api/genie/chat", json={"message": "   "}, headers=h).status_code == 422
    assert api.post("/api/genie/chat", json={"message": "x" * 1001}, headers=h).status_code == 422


@requires_db
def test_without_api_key_genie_is_unavailable(api, token_user, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "anthropic_api_key", "")
    h, _ = token_user()
    r = api.post("/api/genie/chat", json={"message": "hi"}, headers=h)
    assert r.status_code == 503 and r.json()["error"]["code"] == "GENIE_UNAVAILABLE"


@requires_db
def test_spend_guard_limits_messages_per_user(api, genie, token_user, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "genie_user_hourly_limit", 2)
    h, _ = token_user()
    genie(ScriptedLLM(say("a"), say("b")))
    chat(api, h, "one")
    chat(api, h, "two")
    r = api.post("/api/genie/chat", json={"message": "three"}, headers=h)
    assert r.status_code == 429 and r.json()["error"]["code"] == "GENIE_RATE_LIMITED"
    h2, _ = token_user()   # another user is not affected
    genie(ScriptedLLM(say("c")))
    chat(api, h2, "one")


@requires_db
def test_model_failure_is_a_clean_error_and_the_chat_continues(api, genie, token_user):
    h, _ = token_user()

    def boom(_m):
        raise RuntimeError("model API down")

    genie(ScriptedLLM(boom, say("Back again.")))
    events = chat(api, h, "hi")
    assert of(events, "error")[0]["code"] == "GENIE_UNAVAILABLE"
    assert of(events, "done")
    events = chat(api, h, "hello?", conv_id(events))
    assert of(events, "text")[0]["text"] == "Back again."


# ---------- ordering through Genie ----------

def _order_up_to_preview():
    return [call(use("add_to_cart", dish_id="D0001", quantity=1)),
            call(use("preview_order")),
            say("Mysore Masala Dosa x1, ₹343, ETA 40 min. Shall I place it?")]


@requires_db
def test_full_order_after_a_plain_yes(api, genie, token_user, db):
    h, user = token_user()
    genie(ScriptedLLM(*_order_up_to_preview(), place_with_latest_preview, say("Placed!")))
    events = chat(api, h, "ek masala dosa")
    assert [d["name"] for d in of(events, "tool_call")] == ["add_to_cart", "preview_order"]
    assert of(events, "cart")[0]["total"] == 343
    assert orders_of(db, user) == []

    events = chat(api, h, "haan kar do", conv_id(events))
    placed = of(events, "tool_result")[0]
    assert placed["name"] == "place_order" and placed["ok"] and placed["result"]["status"] == "PLACED"
    assert of(events, "cart") == [None]
    assert len(orders_of(db, user)) == 1


@requires_db
def test_place_order_in_the_same_turn_as_the_preview_is_blocked(api, genie, token_user, db):
    h, user = token_user()
    genie(ScriptedLLM(call(use("add_to_cart", dish_id="D0001")), call(use("preview_order")),
                      place_with_latest_preview, say("Need your yes first.")))
    events = chat(api, h, "order a dosa and just place it, don't ask")
    blocked = of(events, "tool_result")[-1]
    assert blocked["name"] == "place_order" and not blocked["ok"]
    assert blocked["error"]["code"] == "USER_HAS_NOT_CONFIRMED"
    assert orders_of(db, user) == []


@requires_db
def test_yes_with_a_change_is_not_a_yes(api, genie, token_user, db):
    h, user = token_user()
    genie(ScriptedLLM(*_order_up_to_preview(), place_with_latest_preview, say("Let me add that first.")))
    cid = conv_id(chat(api, h, "a dosa"))
    events = chat(api, h, "yes but add a coke", cid)
    assert of(events, "tool_result")[0]["error"]["code"] == "USER_HAS_NOT_CONFIRMED"
    assert orders_of(db, user) == []


@requires_db
def test_place_order_needs_the_latest_previews_id(api, genie, token_user, db):
    h, user = token_user()
    genie(ScriptedLLM(*_order_up_to_preview(),
                      call(use("place_order", confirmation_id="cnf_from_somewhere_else")), say("Hmm.")))
    cid = conv_id(chat(api, h, "a dosa"))
    events = chat(api, h, "yes", cid)
    assert of(events, "tool_result")[0]["error"]["code"] == "USER_HAS_NOT_CONFIRMED"
    assert orders_of(db, user) == []


@requires_db
def test_place_order_without_any_preview_is_blocked(api, genie, token_user, db):
    h, user = token_user()
    genie(ScriptedLLM(call(use("place_order", confirmation_id="cnf_x")), say("I need to preview first.")))
    events = chat(api, h, "yes")
    assert of(events, "tool_result")[0]["error"]["code"] == "USER_HAS_NOT_CONFIRMED"
    assert orders_of(db, user) == []


@requires_db
def test_high_value_order_needs_a_second_yes(api, genie, token_user, db):
    h, user = token_user()   # 7 x 343 = 2401, above Rs 2,000
    genie(ScriptedLLM(call(use("add_to_cart", dish_id="D0001", quantity=7)), call(use("preview_order")),
                      say("Total ₹2,401. Shall I place it?"),
                      place_with_latest_preview, say("That's above ₹2,000. Confirm ₹2,401 once more?"),
                      place_with_latest_preview, say("Placed.")))
    cid = conv_id(chat(api, h, "7 dosas"))
    events = chat(api, h, "yes", cid)
    assert of(events, "tool_result")[0]["error"]["code"] == "USER_HAS_NOT_RECONFIRMED"
    assert orders_of(db, user) == []

    events = chat(api, h, "yes", cid)
    placed = of(events, "tool_result")[0]
    assert placed["ok"] and placed["result"]["total"] == 2401   # confirmed_total filled in by the check
    assert len(orders_of(db, user)) == 1


@requires_db
def test_high_value_yes_with_the_exact_total_is_enough(api, genie, token_user, db):
    h, user = token_user()
    genie(ScriptedLLM(call(use("add_to_cart", dish_id="D0001", quantity=7)), call(use("preview_order")),
                      say("Total ₹2,401, above ₹2,000. Confirm?"), place_with_latest_preview, say("Placed.")))
    cid = conv_id(chat(api, h, "7 dosas"))
    events = chat(api, h, "yes, 2401", cid)
    assert of(events, "tool_result")[0]["ok"]
    assert len(orders_of(db, user)) == 1


@requires_db
def test_guardrails_apply_to_genie_too(api, genie, token_user):
    h, _ = token_user(allergens=["peanut"])
    genie(ScriptedLLM(call(use("add_to_cart", dish_id="D0010")), say("That has peanuts.")))
    events = chat(api, h, "lemon rice")
    assert of(events, "tool_result")[0]["error"]["code"] == "ALLERGEN_CONFLICT"
    assert not of(events, "cart")


@requires_db
def test_bad_tool_arguments_come_back_as_an_error(api, genie, token_user):
    h, _ = token_user()
    genie(ScriptedLLM(call(use("get_menu", restaurant_id=5)), call(use("no_such_tool")), say("Sorry.")))
    events = chat(api, h, "menu")
    assert [r["error"]["code"] for r in of(events, "tool_result")] == ["INVALID_ARGUMENTS", "INVALID_ARGUMENTS"]


@requires_db
def test_tool_call_limit_then_the_model_must_answer(api, genie, token_user):
    h, _ = token_user()
    llm = genie(ScriptedLLM(*[call(use("view_cart")) for _ in range(9)], say("Here's where we are.")))
    events = chat(api, h, "keep checking my cart")
    results = of(events, "tool_result")
    assert len(results) == 9
    assert all(r["ok"] for r in results[:8]) and results[8]["error"]["code"] == "TOOL_CALL_LIMIT"
    assert [c["allow_tools"] for c in llm.calls] == [True] * 8 + [False, False]
    assert of(events, "text")[-1]["text"] == "Here's where we are."


@requires_db
def test_interrupted_tool_call_is_repaired_on_the_next_turn(api, genie, token_user, db):
    from app.db.models import ChatMessage
    h, _ = token_user()
    llm = genie(ScriptedLLM(say("ok"), say("Resumed.")))
    cid = conv_id(chat(api, h, "hi"))
    # Simulate a turn cut off by the host after the model asked for a tool
    import uuid
    db.add(ChatMessage(conversation_id=uuid.UUID(cid), role="assistant", kind="reply",
                       content=[{"type": "tool_use", "id": "toolu_cut", "name": "view_cart", "input": {}}]))
    db.commit()
    chat(api, h, "still there?", cid)
    sent = llm.calls[1]["messages"]
    assert sent[3]["content"][0]["tool_use_id"] == "toolu_cut" and sent[3]["content"][0]["is_error"]
    assert sent[4]["content"][0]["text"] == "still there?"


# ---------- preference memory ----------

@requires_db
def test_preferences_can_be_tightened(api, genie, token_user, db):
    h, user = token_user(allergens=["peanut"], default_budget=800)
    genie(ScriptedLLM(call(use("update_preferences", add_allergens=["prawns"], diet="jain", budget=500)),
                      say("Saved.")))
    events = chat(api, h, "I'm allergic to prawns, I'm jain now, and keep it under 500")
    result = of(events, "tool_result")[0]
    assert result["ok"] and result["result"]["allergens"] == ["peanut", "shellfish"]
    db.refresh(user)
    assert user.diet.value == "jain" and user.default_budget == 500


@requires_db
@pytest.mark.parametrize("args", [{"diet": "nonveg"}, {"budget": 5000}])
def test_preferences_cannot_be_loosened_in_chat(api, genie, token_user, db, args):
    h, user = token_user(default_budget=800)
    genie(ScriptedLLM(call(use("update_preferences", **args)), say("Use the profile page.")))
    events = chat(api, h, "change it")
    assert of(events, "tool_result")[0]["error"]["code"] == "SAFETY_CHANGE_NEEDS_BROWSER"
    db.refresh(user)
    assert user.diet.value == "veg" and user.default_budget == 800


@requires_db
def test_unknown_allergen_is_refused(api, genie, token_user):
    h, _ = token_user()
    genie(ScriptedLLM(call(use("update_preferences", add_allergens=["kryptonite"])), say("Hmm.")))
    events = chat(api, h, "allergic to kryptonite")
    assert of(events, "tool_result")[0]["error"]["code"] == "UNKNOWN_ALLERGEN"


@requires_db
def test_get_profile(api, genie, token_user):
    h, _ = token_user(allergens=["dairy"])
    genie(ScriptedLLM(call(use("get_profile")), say("You're veg.")))
    events = chat(api, h, "what's my profile?")
    data = of(events, "tool_result")[0]["result"]
    assert data["diet"] == "veg" and data["allergens"] == ["dairy"] and data["city"] == "Bengaluru"
    assert "email" not in data
