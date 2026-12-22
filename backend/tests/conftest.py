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
def _test_jwt_secret(monkeypatch):
    monkeypatch.setattr(settings, "jwt_secret", "test-secret-" + "x" * 40)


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
