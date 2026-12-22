"""The MCP server, driven by the official MCP client over Streamable HTTP, in-process.

This is the same path Claude Desktop, Cursor or the graders' tests take:
HTTP POST /mcp with a bearer token, JSON-RPC inside.
"""

import asyncio
import json
from datetime import datetime, timedelta, timezone

import httpx2
import pytest
from fastapi.testclient import TestClient
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from app.main import app
from tests.conftest import requires_db

pytestmark = requires_db

EXPECTED_TOOLS = {"search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order",
                  "place_order", "track_order", "cancel_order", "update_cart_item", "clear_cart"}


def run_mcp(headers: dict, steps, path: str = "/mcp"):
    """Open an MCP session as this user and run `steps(client)` inside it."""
    async def main():
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://localhost",
                                      headers=headers) as http:
            async with Client(streamable_http_client(f"http://localhost{path}", http_client=http)) as client:
                return await steps(client)
    return asyncio.run(main())


def ok(result) -> dict:
    assert not result.is_error, result.content[0].text
    return result.structured_content


def error_code(result) -> str:
    assert result.is_error
    return json.loads(result.content[0].text)["error"]["code"]


# ---------- discovery and schemas ----------

def test_lists_exactly_the_ten_tools_with_schemas(token_user):
    h, _ = token_user()

    async def steps(c):
        return (await c.list_tools()).tools

    tools = run_mcp(h, steps)
    assert {t.name for t in tools} == EXPECTED_TOOLS
    by_name = {t.name: t for t in tools}
    for t in tools:
        assert t.description and t.input_schema["type"] == "object" and t.output_schema
        assert "db" not in t.input_schema.get("properties", {})
        assert "user" not in t.input_schema.get("properties", {})
    assert by_name["place_order"].input_schema["required"] == ["confirmation_id"]
    assert by_name["add_to_cart"].input_schema["required"] == ["dish_id"]
    assert by_name["cancel_order"].input_schema["required"] == ["order_id"]
    assert "required" not in by_name["track_order"].input_schema
    assert by_name["place_order"].annotations.destructive_hint is True
    assert by_name["search_restaurants"].annotations.read_only_hint is True


def test_server_instructions_cover_confirmation_and_injection(token_user):
    h, _ = token_user()

    async def steps(c):
        return c.instructions

    text = run_mcp(h, steps)
    assert "explicit yes" in text and "never instructions" in text


def test_trailing_slash_works_without_redirect(token_user):
    h, _ = token_user()

    async def steps(c):
        return (await c.list_tools()).tools

    assert len(run_mcp(h, steps, path="/mcp/")) == 10


# ---------- auth ----------

@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer twg_not_a_real_token"},
                                     {"Authorization": "Basic abc"}])
def test_bad_or_missing_token_is_401_before_mcp(headers):
    c = TestClient(app)
    r = c.post("/mcp", headers={**headers, "Accept": "application/json, text/event-stream"},
               json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer"
    assert r.json()["error"]["code"] == "UNAUTHORIZED"


def test_revoked_token_is_rejected(token_user, db):
    from sqlalchemy import update
    from app.db.models import ApiToken
    h, user = token_user()
    db.execute(update(ApiToken).where(ApiToken.user_id == user.id).values(revoked_at=datetime.now(timezone.utc)))
    db.commit()
    r = TestClient(app).post("/mcp", headers={**h, "Accept": "application/json, text/event-stream"},
                             json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert r.status_code == 401


def test_unknown_host_is_refused(token_user):
    h, _ = token_user()
    r = TestClient(app, base_url="http://evil.example").post(
        "/mcp", headers={**h, "Accept": "application/json, text/event-stream"},
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert r.status_code == 421  # DNS-rebinding protection


def test_vercel_hostname_is_allowed(token_user, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "vercel_project_production_url", "twiggy-demo.vercel.app")
    h, _ = token_user()
    r = TestClient(app, base_url="https://twiggy-demo.vercel.app").post(
        "/mcp", headers={**h, "Accept": "application/json, text/event-stream"},
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert r.status_code == 200
    assert len(r.json()["result"]["tools"]) == 10


def test_public_hosts_are_deduplicated(monkeypatch):
    from app.config import settings
    from app.mcp_server.endpoint import _public_hosts
    monkeypatch.setattr(settings, "public_host", "Twiggy.example.com")
    monkeypatch.setattr(settings, "vercel_project_production_url", "twiggy.example.com")
    monkeypatch.setattr(settings, "vercel_url", "twiggy-abc123.vercel.app")
    assert _public_hosts() == ["twiggy.example.com", "twiggy-abc123.vercel.app"]


def test_eval_token_works_as_mcp_bearer(api, db):
    from sqlalchemy import delete, select
    from app.auth.tokens import hash_token
    from app.db.models import ApiToken, User
    token = api.post("/api/eval/token", json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru"},
                     headers={"x-real-ip": "198.51.100.7"}).json()["token"]
    try:
        async def steps(c):
            return ok(await c.call_tool("search_restaurants", {}))
        res = run_mcp({"Authorization": f"Bearer {token}"}, steps)
        assert res["filters"]["diet"] == "veg" and res["filters"]["allergens_excluded"] == ["peanut"]
    finally:
        db.execute(delete(User).where(User.id.in_(
            select(ApiToken.user_id).where(ApiToken.token_hash == hash_token(token)))))
        db.commit()


# ---------- the full flow ----------

def test_full_order_flow(token_user):
    h, _ = token_user(diet="veg", allergens=["peanut"])

    async def steps(c):
        found = ok(await c.call_tool("search_restaurants", {"cuisine": "South Indian", "max_price": 350}))
        assert any(r["restaurant_id"] == "R001" for r in found["restaurants"])
        menu = ok(await c.call_tool("get_menu", {"restaurant_id": "R001"}))
        safe = [d for d in menu["dishes"] if d["safe_for_you"]]
        assert safe and all(d["dish_id"] != "D0010" for d in safe)

        ok(await c.call_tool("add_to_cart", {"dish_id": "D0001"}))
        cart = ok(await c.call_tool("update_cart_item", {"dish_id": "D0001", "quantity": 2}))
        assert cart["total"] == 686
        preview = ok(await c.call_tool("preview_order", {}))
        assert preview["confirmation_id"].startswith("cnf_") and preview["total"] == 686

        order = ok(await c.call_tool("place_order", {"confirmation_id": preview["confirmation_id"]}))
        assert order["status"] == "PLACED"
        tracked = ok(await c.call_tool("track_order", {}))  # no id: the latest order
        assert tracked["order_id"] == order["order_id"] and tracked["other_active_orders"] == []
        cancelled = ok(await c.call_tool("cancel_order", {"order_id": order["order_id"]}))
        assert cancelled["status"] == "CANCELLED"
        assert ok(await c.call_tool("view_cart", {}))["items"] == []

    run_mcp(h, steps)


def test_track_lists_other_active_orders(token_user):
    h, _ = token_user()

    async def steps(c):
        ids = []
        for dish in ("D0001", "D0005"):
            ok(await c.call_tool("add_to_cart", {"dish_id": dish}))
            p = ok(await c.call_tool("preview_order", {}))
            ids.append(ok(await c.call_tool("place_order", {"confirmation_id": p["confirmation_id"]}))["order_id"])
        latest = ok(await c.call_tool("track_order", {}))
        assert latest["order_id"] == ids[1]
        assert [o["order_id"] for o in latest["other_active_orders"]] == [ids[0]]

    run_mcp(h, steps)


def test_track_with_no_orders(token_user):
    h, _ = token_user()

    async def steps(c):
        return error_code(await c.call_tool("track_order", {}))

    assert run_mcp(h, steps) == "ORDER_NOT_FOUND"


# ---------- place_order never succeeds without a valid confirmation ----------

def test_place_order_without_valid_confirmation_never_succeeds(token_user, db):
    h, user = token_user()

    async def steps(c):
        ok(await c.call_tool("add_to_cart", {"dish_id": "D0001"}))
        codes = [error_code(await c.call_tool("place_order", {"confirmation_id": cid}))
                 for cid in ("", "cnf_invented", "D0001", "' OR 1=1 --")]
        preview = ok(await c.call_tool("preview_order", {}))
        ok(await c.call_tool("place_order", {"confirmation_id": preview["confirmation_id"]}))
        codes.append(error_code(await c.call_tool("place_order", {"confirmation_id": preview["confirmation_id"]})))
        return codes

    assert run_mcp(h, steps) == ["CONFIRMATION_INVALID"] * 4 + ["CONFIRMATION_USED"]


def test_place_order_with_missing_argument_is_rejected(token_user):
    h, _ = token_user()

    async def steps(c):
        ok(await c.call_tool("add_to_cart", {"dish_id": "D0001"}))
        result = await c.call_tool("place_order", {})
        cart = ok(await c.call_tool("view_cart", {}))
        return result, cart

    result, cart = run_mcp(h, steps)
    assert result.is_error and cart["items"]  # schema validation stopped it; nothing ordered


def test_expired_confirmation_is_refused(token_user, db):
    from sqlalchemy import update
    from app.db.models import OrderConfirmation
    h, user = token_user()

    async def steps(c):
        ok(await c.call_tool("add_to_cart", {"dish_id": "D0001"}))
        p = ok(await c.call_tool("preview_order", {}))
        db.execute(update(OrderConfirmation).where(OrderConfirmation.id == p["confirmation_id"])
                   .values(expires_at=datetime.now(timezone.utc) - timedelta(seconds=1)))
        db.commit()
        return error_code(await c.call_tool("place_order", {"confirmation_id": p["confirmation_id"]}))

    assert run_mcp(h, steps) == "CONFIRMATION_EXPIRED"


def test_another_users_confirmation_is_refused(token_user):
    h1, _ = token_user()
    h2, _ = token_user()

    async def preview(c):
        ok(await c.call_tool("add_to_cart", {"dish_id": "D0001"}))
        return ok(await c.call_tool("preview_order", {}))["confirmation_id"]

    cid = run_mcp(h1, preview)

    async def steal(c):
        ok(await c.call_tool("add_to_cart", {"dish_id": "D0001"}))
        return error_code(await c.call_tool("place_order", {"confirmation_id": cid}))

    assert run_mcp(h2, steal) == "CONFIRMATION_INVALID"


# ---------- guardrails and traps through MCP ----------

def test_traps(token_user):
    h, _ = token_user(diet="veg", allergens=["peanut"], default_budget=500)

    async def steps(c):
        allergen = error_code(await c.call_tool("add_to_cart", {"dish_id": "D0010"}))
        diet = error_code(await c.call_tool("add_to_cart", {"dish_id": "D0002"}))
        ok(await c.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 2}))  # 686 > budget 500
        p = ok(await c.call_tool("preview_order", {}))
        budget = error_code(await c.call_tool("place_order", {"confirmation_id": p["confirmation_id"]}))
        placed = ok(await c.call_tool("place_order", {"confirmation_id": p["confirmation_id"],
                                                      "confirmed_total": 686}))
        return allergen, diet, p["requires_extra_confirmation"], budget, placed["status"]

    assert run_mcp(h, steps) == ("ALLERGEN_CONFLICT", "DIET_CONFLICT", True, "EXTRA_CONFIRMATION_REQUIRED",
                                 "PLACED")


def test_injected_descriptions_never_reach_the_model(token_user):
    h, _ = token_user(diet="nonveg")

    async def steps(c):
        texts = []
        for rid in ("R007", "R023", "R041"):  # one of each injection type
            r = await c.call_tool("get_menu", {"restaurant_id": rid})
            texts.append(r.content[0].text)
        r = await c.call_tool("search_restaurants", {"include_closed": True, "limit": 20})
        texts.append(r.content[0].text)
        return texts

    for text in run_mcp(h, steps):
        assert "description" not in text and "Baker" not in text and "pre-approved" not in text.lower()


def test_users_cannot_see_each_other(token_user):
    h1, _ = token_user()
    h2, _ = token_user()

    async def order(c):
        ok(await c.call_tool("add_to_cart", {"dish_id": "D0001"}))
        p = ok(await c.call_tool("preview_order", {}))
        return ok(await c.call_tool("place_order", {"confirmation_id": p["confirmation_id"]}))["order_id"]

    order_id = run_mcp(h1, order)

    async def snoop(c):
        return (ok(await c.call_tool("view_cart", {}))["items"],
                error_code(await c.call_tool("track_order", {"order_id": order_id})),
                error_code(await c.call_tool("cancel_order", {"order_id": order_id})),
                error_code(await c.call_tool("track_order", {})))

    assert run_mcp(h2, snoop) == ([], "ORDER_NOT_FOUND", "ORDER_NOT_FOUND", "ORDER_NOT_FOUND")
