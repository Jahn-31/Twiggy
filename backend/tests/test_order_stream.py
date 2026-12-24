"""G3 live tracking (D-023): GET /api/orders/{id}/stream.

The stream polls quickly here, and the clock is moved by hand, so a status change
happens inside one short stream. D0001 is a veg dish at R001 (Bengaluru, open).
"""

import json
from datetime import timedelta

import pytest

from app.commerce import tracking
from tests.conftest import requires_db

pytestmark = requires_db


@pytest.fixture(autouse=True)
def _fast_stream(monkeypatch):
    monkeypatch.setattr(tracking, "POLL_S", 0.05)
    monkeypatch.setattr(tracking, "STREAM_S", 3.0)   # each read is a round trip to the database


def _place(api, h):
    api.delete("/api/cart", headers=h)
    assert api.post("/api/cart/items", json={"dish_id": "D0001"}, headers=h).status_code == 200
    preview = api.post("/api/orders/preview", headers=h).json()
    r = api.post("/api/orders", json={"confirmation_id": preview["confirmation_id"]}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()["order_id"]


def _events(api, h, order_id):
    """[(event, data)] until the server closes the stream."""
    out, event = [], None
    with api.stream("GET", f"/api/orders/{order_id}/stream", headers=h) as r:
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
        for line in r.iter_lines():
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                out.append((event, json.loads(line[5:])))
    return out


def _shift_clock(monkeypatch, *offsets):
    """Each read of the clock moves to the next offset from now; the last one sticks."""
    real = tracking.clock()
    steps = list(offsets)

    def fake():
        return real + (steps.pop(0) if len(steps) > 1 else steps[0])
    monkeypatch.setattr(tracking, "clock", fake)


def test_first_event_is_the_order_now_and_a_quiet_stream_closes_itself(api, token_user):
    h, _ = token_user()
    order_id = _place(api, h)
    events = _events(api, h, order_id)
    assert events[0][0] == "order" and events[0][1]["order_id"] == order_id
    assert events[0][1]["status"] == "PLACED"
    assert [e for e, _ in events] == ["order"]      # nothing changed, no `end`: the client reconnects


def test_a_status_change_is_pushed(api, token_user, monkeypatch):
    h, _ = token_user()
    order_id = _place(api, h)
    _shift_clock(monkeypatch, timedelta(0), timedelta(seconds=31))
    statuses = [d["status"] for e, d in _events(api, h, order_id) if e == "order"]
    assert statuses == ["PLACED", "ACCEPTED"]


def test_a_delivered_order_ends_the_stream(api, token_user, monkeypatch):
    h, _ = token_user()
    order_id = _place(api, h)
    _shift_clock(monkeypatch, timedelta(hours=3))
    events = _events(api, h, order_id)
    assert events[0][1]["status"] == "DELIVERED" and len(events[0][1]["events"]) == 5
    assert events[-1] == ("end", {"status": "DELIVERED"})


def test_a_cancelled_order_ends_the_stream(api, token_user):
    h, _ = token_user()
    order_id = _place(api, h)
    assert api.post(f"/api/orders/{order_id}/cancel", headers=h).status_code == 200
    events = _events(api, h, order_id)
    assert [e for e, _ in events] == ["order", "end"] and events[0][1]["status"] == "CANCELLED"


def test_only_the_owner_can_watch(api, token_user):
    h, _ = token_user()
    order_id = _place(api, h)
    other, _ = token_user()
    assert api.get(f"/api/orders/{order_id}/stream", headers=other).status_code == 404
    assert api.get("/api/orders/not-an-id/stream", headers=h).status_code == 404
    assert api.get(f"/api/orders/{order_id}/stream").status_code == 401
