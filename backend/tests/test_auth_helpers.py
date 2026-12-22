"""Password hashing, API tokens and session JWTs. No database needed."""

import uuid
from datetime import datetime, timedelta, timezone

import jwt
import pytest

from app.auth import passwords, sessions, tokens
from app.config import settings


@pytest.fixture(autouse=True)
def jwt_secret(monkeypatch):
    monkeypatch.setattr(settings, "jwt_secret", "test-secret-" + "x" * 40)


# ---- passwords ----

def test_password_is_not_stored_in_plain_text():
    h = passwords.hash_password("correct horse")
    assert "correct horse" not in h
    assert h.startswith("$argon2")


def test_same_password_hashes_differently_each_time():
    # A random salt per hash: two users with the same password get different hashes
    assert passwords.hash_password("same-pass") != passwords.hash_password("same-pass")


def test_verify_password():
    h = passwords.hash_password("correct horse")
    assert passwords.verify_password("correct horse", h)
    assert not passwords.verify_password("wrong horse", h)


def test_verify_never_raises_on_missing_or_broken_hash():
    assert not passwords.verify_password("anything", None)  # eval users have no password
    assert not passwords.verify_password("anything", "not-a-hash")


# ---- api tokens ----

def test_new_token_returns_plain_and_matching_hash():
    plain, h = tokens.new_api_token()
    assert plain.startswith("twg_") and len(plain) > 40
    assert h == tokens.hash_token(plain)
    assert plain not in h and len(h) == 64


def test_tokens_are_unique():
    assert len({tokens.new_api_token()[0] for _ in range(100)}) == 100


# ---- session jwts ----

def test_session_round_trip():
    uid = uuid.uuid4()
    assert sessions.read_session_token(sessions.create_session_token(uid)) == uid


def test_expired_session_is_rejected():
    uid = uuid.uuid4()
    old = datetime.now(timezone.utc) - timedelta(hours=settings.session_ttl_hours + 1)
    assert sessions.read_session_token(sessions.create_session_token(uid, now=old)) is None


def test_tampered_session_is_rejected():
    token = sessions.create_session_token(uuid.uuid4())
    forged = jwt.encode({"sub": str(uuid.uuid4()), "iss": "twiggy", "exp": 9999999999},
                        "attacker-secret-" + "y" * 40, algorithm="HS256")
    assert sessions.read_session_token(forged) is None
    assert sessions.read_session_token(token[:-2] + "xx") is None
    assert sessions.read_session_token("garbage") is None


def test_unsigned_alg_none_token_is_rejected():
    # Classic JWT attack: claim "no signature needed"
    forged = jwt.encode({"sub": str(uuid.uuid4()), "iss": "twiggy", "exp": 9999999999}, None, algorithm="none")
    assert sessions.read_session_token(forged) is None


def test_missing_secret_fails_loudly(monkeypatch):
    monkeypatch.setattr(settings, "jwt_secret", "")
    with pytest.raises(RuntimeError):
        sessions.create_session_token(uuid.uuid4())
