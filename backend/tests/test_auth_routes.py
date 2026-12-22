"""Sign up, log in, log out and /api/me against the real app and the dev database."""

from app.auth.sessions import COOKIE_NAME
from app.db.models import User
from tests.conftest import requires_db

pytestmark = requires_db


def _signup_body(email, **overrides):
    body = dict(email=email, password="s3cret-pass", name="Asha", diet="veg",
                allergens=["peanut"], default_budget=400, city="Bengaluru",
                area="Koramangala", address_text="Flat 12, 3rd Cross")
    body.update(overrides)
    return body


def test_locations_are_public(api):
    r = api.get("/api/locations")
    assert r.status_code == 200
    cities = {c["city"] for c in r.json()}
    assert cities == {"Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"}


def test_signup_creates_user_and_logs_in(api, new_email, db):
    email = new_email()
    r = api.post("/api/auth/signup", json=_signup_body(email))
    assert r.status_code == 201
    body = r.json()
    assert body["email"] == email and body["area"] == "Koramangala"
    assert "password" not in body and "password_hash" not in body
    assert COOKIE_NAME in r.cookies

    user = db.query(User).filter_by(email=email).one()
    assert user.password_hash.startswith("$argon2") and "s3cret-pass" not in user.password_hash
    assert (round(user.lat, 3), round(user.lng, 3)) == (12.935, 77.624)  # Koramangala
    assert user.is_eval_user is False

    assert api.get("/api/me").json()["email"] == email  # the cookie works


def test_session_cookie_is_httponly(api, new_email):
    r = api.post("/api/auth/signup", json=_signup_body(new_email()))
    set_cookie = r.headers["set-cookie"].lower()
    assert "httponly" in set_cookie and "samesite=lax" in set_cookie


def test_email_is_normalised(api, new_email):
    email = new_email()
    r = api.post("/api/auth/signup", json=_signup_body("  " + email.upper() + " "))
    assert r.status_code == 201 and r.json()["email"] == email


def test_duplicate_email_is_409(api, new_email):
    email = new_email()
    assert api.post("/api/auth/signup", json=_signup_body(email)).status_code == 201
    assert api.post("/api/auth/signup", json=_signup_body(email)).status_code == 409


def test_signup_rejects_bad_input(api, new_email):
    email = new_email()
    bad = [
        {"password": "short"},
        {"diet": "vegan"},
        {"allergens": ["kryptonite"]},
        {"default_budget": -5},
        {"email": "not-an-email"},
        {"city": "Atlantis"},
        {"area": "Andheri West"},  # a Mumbai area, but city is Bengaluru
    ]
    for override in bad:
        body = {**_signup_body(email), **override}
        r = api.post("/api/auth/signup", json=body)
        assert r.status_code == 422, override


def test_login_and_logout(api, new_email):
    email = new_email()
    api.post("/api/auth/signup", json=_signup_body(email))
    api.cookies.clear()
    assert api.get("/api/me").status_code == 401

    r = api.post("/api/auth/login", json={"email": email, "password": "s3cret-pass"})
    assert r.status_code == 200 and api.get("/api/me").status_code == 200

    assert api.post("/api/auth/logout").status_code == 204
    assert api.get("/api/me").status_code == 401


def test_wrong_password_and_unknown_email_look_the_same(api, new_email):
    email = new_email()
    api.post("/api/auth/signup", json=_signup_body(email))
    wrong_pass = api.post("/api/auth/login", json={"email": email, "password": "nope-nope"})
    no_user = api.post("/api/auth/login", json={"email": "nobody@example.test", "password": "nope-nope"})
    assert wrong_pass.status_code == no_user.status_code == 401
    assert wrong_pass.json() == no_user.json()
