"""Shared test fixtures.

Database tests run against the Neon dev branch. Every user a test creates is
deleted afterwards (tokens and carts go with it via ON DELETE CASCADE), so
repeated runs leave no rubbish behind.
"""

import uuid

import pytest

from app.config import settings

requires_db = pytest.mark.skipif(not settings.database_url, reason="DATABASE_URL not set")


@pytest.fixture(autouse=True)
def _test_settings(monkeypatch):
    monkeypatch.setattr(settings, "jwt_secret", "test-secret-" + "x" * 40)
    monkeypatch.setattr(settings, "cookie_secure", False)  # the test client talks plain http
    monkeypatch.setattr(settings, "enforce_hours", False)  # D-001 default, whatever .env says
    monkeypatch.setattr(settings, "sim_speed", 10.0)


@pytest.fixture
def api():
    """A client for the real app. Fresh cookie jar per test."""
    from fastapi.testclient import TestClient
    from app.main import app
    return TestClient(app)


@pytest.fixture
def new_email(db):
    """Factory for unique test emails; any user signed up with one is deleted at teardown."""
    from sqlalchemy import delete
    from app.db.models import User
    made = []

    def _make() -> str:
        email = f"test-{uuid.uuid4().hex[:12]}@example.test"
        made.append(email)
        return email

    yield _make

    db.rollback()
    if made:
        db.execute(delete(User).where(User.email.in_(made)))
        db.commit()


@pytest.fixture
def db():
    from app.db.session import get_session
    session = get_session()
    yield session
    session.close()


@pytest.fixture
def make_user(db):
    """Factory: make_user(diet="veg", ...) -> User. Deleted at teardown."""
    from app.db.models import Diet, User
    created = []

    def _make(**overrides):
        fields = dict(
            email=f"test-{uuid.uuid4().hex[:12]}@example.test",
            diet=Diet.VEG, allergens=[], city="Bengaluru",
            lat=12.97, lng=77.59, is_eval_user=True,
        )
        fields.update(overrides)
        user = User(**fields)
        db.add(user)
        db.commit()
        created.append(user.id)
        return user

    yield _make

    db.rollback()
    for user_id in created:
        user = db.get(User, user_id)
        if user is not None:
            db.delete(user)
    db.commit()


KORAMANGALA = (12.9350, 77.6240)  # Bengaluru; R001 (South Indian) delivers here


@pytest.fixture
def token_user(make_user, db):
    """Factory: token_user(diet="veg", allergens=[...]) -> (auth headers, User).

    A Bengaluru user with an MCP token. Deleted at teardown with everything they
    own (tokens, cart, confirmations, orders) by cascade.
    """
    from app.auth.tokens import new_api_token
    from app.db.models import ApiToken, TokenKind

    def _make(**overrides):
        fields = dict(lat=KORAMANGALA[0], lng=KORAMANGALA[1], area="Koramangala",
                      address_text="Flat 12, 3rd Cross", is_eval_user=False)
        fields.update(overrides)
        user = make_user(**fields)
        plain, token_hash = new_api_token()
        db.add(ApiToken(user_id=user.id, token_hash=token_hash, kind=TokenKind.MCP, hint=plain[-4:]))
        db.commit()
        return {"Authorization": f"Bearer {plain}"}, user

    return _make
