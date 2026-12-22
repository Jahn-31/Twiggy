"""Who-is-calling checks: bearer tokens, session cookies, and the 401 cases."""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.auth.current_user import get_current_user
from app.auth.sessions import COOKIE_NAME, create_session_token
from app.auth.tokens import new_api_token
from app.db.models import ApiToken, TokenKind, User
from tests.conftest import requires_db

pytestmark = requires_db


@pytest.fixture
def client():
    # A tiny app with one protected route, so these tests check only the auth layer
    app = FastAPI()

    @app.get("/whoami")
    def whoami(user: User = Depends(get_current_user)):
        return {"id": str(user.id), "email": user.email}

    return TestClient(app)


def _give_token(db, user, revoked=False) -> str:
    plain, token_hash = new_api_token()
    db.add(ApiToken(user_id=user.id, token_hash=token_hash, kind=TokenKind.MCP,
                    revoked_at=datetime.now(timezone.utc) if revoked else None))
    db.commit()
    return plain


def test_valid_bearer_token_identifies_its_owner(client, db, make_user):
    user = make_user()
    token = _give_token(db, user)
    r = client.get("/whoami", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200 and r.json()["id"] == str(user.id)


def test_two_users_tokens_map_to_the_right_users(client, db, make_user):
    alice, bob = make_user(), make_user()
    ta, tb = _give_token(db, alice), _give_token(db, bob)
    assert client.get("/whoami", headers={"Authorization": f"Bearer {ta}"}).json()["id"] == str(alice.id)
    assert client.get("/whoami", headers={"Authorization": f"Bearer {tb}"}).json()["id"] == str(bob.id)


def test_unknown_token_is_401(client):
    r = client.get("/whoami", headers={"Authorization": "Bearer twg_not-a-real-token"})
    assert r.status_code == 401
    assert r.headers["www-authenticate"] == "Bearer"


def test_revoked_token_is_401(client, db, make_user):
    token = _give_token(db, make_user(), revoked=True)
    assert client.get("/whoami", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_malformed_authorization_header_is_401(client, db, make_user):
    token = _give_token(db, make_user())
    assert client.get("/whoami", headers={"Authorization": token}).status_code == 401  # no "Bearer"
    assert client.get("/whoami", headers={"Authorization": "Basic abc"}).status_code == 401
    assert client.get("/whoami", headers={"Authorization": "Bearer "}).status_code == 401


def test_no_credentials_is_401(client):
    assert client.get("/whoami").status_code == 401


def test_session_cookie_identifies_user(client, make_user):
    user = make_user()
    client.cookies.set(COOKIE_NAME, create_session_token(user.id))
    r = client.get("/whoami")
    assert r.status_code == 200 and r.json()["id"] == str(user.id)


def test_expired_session_cookie_is_401(client, make_user):
    user = make_user()
    client.cookies.set(COOKIE_NAME, create_session_token(user.id, now=datetime.now(timezone.utc) - timedelta(days=30)))
    assert client.get("/whoami").status_code == 401


def test_bad_bearer_never_falls_back_to_cookie(client, make_user):
    # Logged in via cookie, but a wrong token is sent: must be rejected, not treated as the cookie user
    user = make_user()
    client.cookies.set(COOKIE_NAME, create_session_token(user.id))
    r = client.get("/whoami", headers={"Authorization": "Bearer twg_wrong"})
    assert r.status_code == 401


def test_last_used_at_is_recorded(client, db, make_user):
    user = make_user()
    token = _give_token(db, user)
    client.get("/whoami", headers={"Authorization": f"Bearer {token}"})
    db.expire_all()
    row = db.query(ApiToken).filter_by(user_id=user.id).one()
    assert row.last_used_at is not None
