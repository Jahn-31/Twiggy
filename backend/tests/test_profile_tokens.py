"""PATCH /api/me and MCP token management, against the real app and dev database."""

import pytest

from app.auth import token_routes
from tests.conftest import requires_db

pytestmark = requires_db


@pytest.fixture
def signed_in(api, new_email):
    """A browser-style client logged in as a fresh user (Bengaluru, Koramangala, veg)."""
    body = dict(email=new_email(), password="s3cret-pass", name="Asha", diet="veg",
                allergens=["peanut"], default_budget=400, city="Bengaluru",
                area="Koramangala", address_text="Flat 12")
    assert api.post("/api/auth/signup", json=body).status_code == 201
    return api


def _new_token(client, **body) -> dict:
    r = client.post("/api/tokens", json=body)
    assert r.status_code == 201, r.text
    return r.json()


# ---------- profile ----------

def test_patch_changes_only_fields_sent(signed_in):
    r = signed_in.patch("/api/me", json={"diet": "jain"})
    assert r.status_code == 200
    me = r.json()
    assert me["diet"] == "jain"
    assert me["allergens"] == ["peanut"] and me["default_budget"] == 400 and me["name"] == "Asha"


def test_patch_city_and_area_together_updates_location(signed_in, db):
    r = signed_in.patch("/api/me", json={"city": "Pune", "area": "kothrud"})
    assert r.status_code == 200
    assert r.json()["city"] == "Pune" and r.json()["area"] == "Kothrud"


@pytest.mark.parametrize("body", [
    {"city": "Pune"},                       # area missing
    {"area": "Kothrud"},                    # city missing
    {"city": "Pune", "area": "Koramangala"},  # area from another city
    {"diet": None},
    {"diet": "vegan"},
    {"allergens": ["mustard"]},
    {"default_budget": 0},
    {"budget": 300},                        # typo'd key is rejected, not ignored
])
def test_patch_rejects_bad_input(signed_in, body):
    assert signed_in.patch("/api/me", json=body).status_code == 422


def test_patch_null_budget_and_empty_allergens_clear_them(signed_in):
    me = signed_in.patch("/api/me", json={"default_budget": None, "allergens": []}).json()
    assert me["default_budget"] is None and me["allergens"] == []


def test_patch_works_with_bearer_token(signed_in, api):
    token = _new_token(signed_in)["token"]
    api.cookies.clear()
    # Adding an allergen tightens the rules, so a token may do it (loosening is tested in test_cart_orders)
    r = api.patch("/api/me", json={"allergens": ["peanut", "dairy"]},
                  headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200 and r.json()["allergens"] == ["dairy", "peanut"]


def test_patch_needs_auth(api):
    assert api.patch("/api/me", json={"diet": "veg"}).status_code == 401


# ---------- tokens ----------

def test_token_create_list_revoke(signed_in, api):
    created = _new_token(signed_in, name="Claude Desktop")
    plain = created["token"]
    assert plain.startswith("twg_") and created["hint"] == plain[-4:]
    assert created["name"] == "Claude Desktop" and created["revoked_at"] is None

    listed = signed_in.get("/api/tokens").json()
    assert [t["id"] for t in listed] == [created["id"]]
    assert "token" not in listed[0]  # the secret is never shown again

    auth = {"Authorization": f"Bearer {plain}"}
    cookies = dict(api.cookies)
    api.cookies.clear()
    assert api.get("/api/me", headers=auth).status_code == 200

    api.cookies.update(cookies)
    assert signed_in.delete(f"/api/tokens/{created['id']}").status_code == 204
    assert signed_in.delete(f"/api/tokens/{created['id']}").status_code == 204  # twice is fine
    assert signed_in.get("/api/tokens").json()[0]["revoked_at"] is not None

    api.cookies.clear()
    assert api.get("/api/me", headers=auth).status_code == 401


def test_tokens_cannot_be_managed_with_a_bearer_token(signed_in, api):
    created = _new_token(signed_in)
    auth = {"Authorization": f"Bearer {created['token']}"}
    api.cookies.clear()
    assert api.post("/api/tokens", json={}, headers=auth).status_code == 403
    assert api.get("/api/tokens", headers=auth).status_code == 403
    assert api.delete(f"/api/tokens/{created['id']}", headers=auth).status_code == 403


def test_cannot_revoke_another_users_token(signed_in, new_email):
    from fastapi.testclient import TestClient
    from app.main import app

    victim_token = _new_token(signed_in)
    other = TestClient(app)
    body = dict(email=new_email(), password="s3cret-pass", diet="veg",
                city="Pune", area="Kothrud")
    assert other.post("/api/auth/signup", json=body).status_code == 201
    assert other.delete(f"/api/tokens/{victim_token['id']}").status_code == 404
    assert other.get("/api/tokens").json() == []
    assert signed_in.get("/api/tokens").json()[0]["revoked_at"] is None


def test_active_token_limit(signed_in, monkeypatch):
    monkeypatch.setattr(token_routes, "MAX_ACTIVE_TOKENS", 2)
    first = _new_token(signed_in)
    _new_token(signed_in)
    assert signed_in.post("/api/tokens", json={}).status_code == 409
    signed_in.delete(f"/api/tokens/{first['id']}")
    _new_token(signed_in)  # revoking frees a slot


def test_tokens_need_a_session(api):
    assert api.get("/api/tokens").status_code == 401
