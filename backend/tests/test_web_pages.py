"""The website is served by the same app: pages, static files, and no clash with the API."""

import re
from pathlib import Path

import pytest

from app.web.pages import PAGES, PAGES_DIR, STATIC_DIR


@pytest.mark.parametrize("path", list(PAGES))
def test_pages_are_served_as_html(api, path):
    r = api.get(path)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    assert "<!DOCTYPE html>" in r.text


def test_static_files_are_served(api):
    for name in ("site.css", "app.css", "api.js", "site.js", "auth.js", "profile.js", "chat.css", "chat.js", "favicon.svg"):
        assert api.get(f"/static/{name}").status_code == 200


def test_every_local_asset_a_page_links_to_exists():
    for page in PAGES.values():
        html = (PAGES_DIR / page).read_text(encoding="utf-8")
        for ref in re.findall(r'(?:src|href)="/static/([^"]+)"', html):
            assert (STATIC_DIR / ref).is_file(), f"{page} links to missing /static/{ref}"


def test_pages_do_not_shadow_the_api(api):
    assert api.get("/health").json()["status"] == "ok"
    assert api.get("/static/../app/config.py").status_code == 404


def test_signup_form_offers_exactly_the_api_choices():
    """The form's diet and allergen values must match what the API accepts."""
    from typing import get_args

    from app.auth.schemas import Allergen
    from app.db.models import Diet

    html = (PAGES_DIR / "signup.html").read_text(encoding="utf-8")
    diets = set(re.findall(r'name="diet" value="([^"]+)"', html))
    allergens = set(re.findall(r'name="allergens" value="([^"]+)"', html))
    assert diets == {d.value for d in Diet}
    assert allergens == set(get_args(Allergen))


def test_chat_page_handles_every_event_genie_streams():
    """chat.js must draw every event the server can send, or part of a reply goes missing."""
    from app.genie import agent, routes

    sent = set()
    for module in (agent, routes):
        sent |= set(re.findall(r'"event": "([a-z_]+)"', Path(module.__file__).read_text(encoding="utf-8")))
    assert sent >= {"conversation", "text", "tool_call", "tool_result", "cart", "error", "done"}
    script = (STATIC_DIR / "chat.js").read_text(encoding="utf-8")
    handled = set(re.findall(r'event === "([a-z_]+)"', script))
    assert sent <= handled, f"chat.js ignores {sent - handled}"


def test_chat_page_handles_every_event_of_the_order_stream():
    """The tracking card listens for each event GET /api/orders/{id}/stream sends."""
    from app.commerce import tracking

    sent = set(re.findall(r'_event\("([a-z_]+)"', Path(tracking.__file__).read_text(encoding="utf-8")))
    assert sent == {"order", "end", "error"}
    script = (STATIC_DIR / "chat.js").read_text(encoding="utf-8")
    assert sent <= set(re.findall(r'addEventListener\("([a-z_]+)"', script))
