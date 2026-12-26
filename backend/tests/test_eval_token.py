"""POST /api/eval/token against the real app and dev database."""

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import delete, select

from app.auth import eval_token
from app.auth.tokens import hash_token
from app.config import settings
from app.db.models import ApiToken, TokenKind, User
from tests.conftest import requires_db

pytestmark = requires_db


@pytest.fixture
def eval_api(api, db):
    """Calls the endpoint from a unique fake IP and deletes every user it creates."""
    tokens = []
    ip = f"203.0.113.{uuid.uuid4().int % 250}-{uuid.uuid4().hex[:6]}"

    def _post(body, **kw):
        headers = {"x-real-ip": ip, **kw.pop("headers", {})}
        r = api.post("/api/eval/token", json=body, headers=headers, **kw)
        if r.status_code == 200:
            tokens.append(r.json()["token"])
        return r

    yield _post

    db.rollback()
    if tokens:
        ids = select(ApiToken.user_id).where(ApiToken.token_hash.in_([hash_token(t) for t in tokens]))
        db.execute(delete(User).where(User.id.in_(ids)))
        db.commit()


def _user_for(db, token: str) -> tuple[User, ApiToken]:
    row = db.execute(select(User, ApiToken).join(ApiToken, ApiToken.user_id == User.id)
                     .where(ApiToken.token_hash == hash_token(token))).one()
    return row[0], row[1]


def test_contract_example_returns_only_a_token(eval_api, api, db):
    r = eval_api({"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500})
    assert r.status_code == 200
    assert list(r.json()) == ["token"] and r.json()["token"].startswith("twg_")

    me = api.get("/api/me", headers={"Authorization": f"Bearer {r.json()['token']}"}).json()
    assert me["diet"] == "veg" and me["allergens"] == ["peanut"]
    assert me["city"] == "Bengaluru" and me["default_budget"] == 500 and me["area"] is None

    user, token = _user_for(db, r.json()["token"])
    assert user.is_eval_user and user.password_hash is None
    assert user.email.endswith("@twiggy.invalid")
    assert token.kind is TokenKind.EVAL and len(user.created_ip_hash) == 64


def test_alternate_spellings_are_normalised(eval_api, db):
    r = eval_api({"diet": "Non-Veg", "allergens": ["Peanuts", "tree nuts", "MILK", "peanut"],
                  "city": " bangalore "})
    assert r.status_code == 200
    user, _ = _user_for(db, r.json()["token"])
    assert user.diet.value == "nonveg"
    assert user.allergens == ["dairy", "peanut", "tree_nut"]
    assert user.city == "Bengaluru"


def test_budget_and_allergens_are_optional_and_extra_keys_ignored(eval_api, db):
    r = eval_api({"diet": "jain", "city": "New Delhi", "something_else": 1})
    assert r.status_code == 200
    user, _ = _user_for(db, r.json()["token"])
    assert user.city == "Delhi" and user.allergens == [] and user.default_budget is None


def test_nuts_means_peanut_and_tree_nut(eval_api, db):
    r = eval_api({"diet": "veg", "allergens": ["nuts"], "city": "Pune"})
    assert r.status_code == 200
    assert _user_for(db, r.json()["token"])[0].allergens == ["peanut", "tree_nut"]


def test_allergens_as_comma_string(eval_api, db):
    r = eval_api({"diet": "eggetarian", "allergens": "soy, shellfish", "city": "Mumbai"})
    assert r.status_code == 200
    assert _user_for(db, r.json()["token"])[0].allergens == ["shellfish", "soy"]


@pytest.mark.parametrize("body, allowed", [
    ({"diet": "vegan", "city": "Pune"}, "veg, eggetarian, jain, nonveg"),
    ({"diet": "veg", "city": "Kolkata"}, "Bengaluru"),
    ({"diet": "veg", "city": "Pune", "allergens": ["mustard"]}, "tree_nut"),
])
def test_unknown_values_get_422_listing_allowed(eval_api, body, allowed):
    r = eval_api(body)
    assert r.status_code == 422
    assert allowed in r.text


@pytest.mark.parametrize("body", [
    {"city": "Pune"},                                  # diet missing
    {"diet": "veg"},                                   # city missing
    {"diet": "veg", "city": "Pune", "budget": 0},
    {"diet": "veg", "city": "Pune", "budget": -100},
])
def test_missing_or_invalid_fields_get_422(eval_api, body):
    assert eval_api(body).status_code == 422


def test_per_ip_rate_limit(eval_api, monkeypatch):
    monkeypatch.setattr(eval_token, "PER_IP_LIMIT", 2)
    body = {"diet": "veg", "city": "Pune"}
    assert eval_api(body).status_code == 200
    assert eval_api(body).status_code == 200
    r = eval_api(body)
    assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0


def test_old_eval_users_are_cleaned_up(eval_api, make_user, db):
    old = make_user(is_eval_user=True, created_at=datetime.now(timezone.utc) - timedelta(days=8))
    recent = make_user(is_eval_user=True)
    real = make_user(is_eval_user=False, created_at=datetime.now(timezone.utc) - timedelta(days=30))
    old_id, recent_id, real_id = old.id, recent.id, real.id

    assert eval_api({"diet": "veg", "city": "Pune"}).status_code == 200
    db.expire_all()
    assert db.get(User, old_id) is None
    assert db.get(User, recent_id) is not None
    assert db.get(User, real_id) is not None  # real users are never touched


def test_ip_hash_refuses_an_empty_secret(monkeypatch):
    # Without the key the hash of an IPv4 address could be reversed by trying them all.
    monkeypatch.setattr(settings, "jwt_secret", "")
    with pytest.raises(RuntimeError, match="JWT_SECRET"):
        eval_token.hash_ip("203.0.113.7")
