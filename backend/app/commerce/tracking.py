"""Live order tracking over Server-Sent Events (G3, D-023).

GET /api/orders/{id}/stream sends the order as it is now, then again each time its
status changes, and an `end` event once it is delivered or cancelled.

- No background worker: the stream reads the order every POLL_S seconds, and reading
  is what moves the simulated order along (orders.advance, D-017).
- Each read opens and closes its own short database session, so an open stream does
  not hold a connection for its whole life.
- The host stops a function after 60 seconds, so the stream closes itself after
  STREAM_S. The browser's EventSource reconnects on its own (after `retry` ms) and
  gets the current state again; a client stops only on `end`.
"""

import json
import logging
import time
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timezone

import anyio
import anyio.to_thread

from app.commerce import orders
from app.db.models import OrderStatus, User
from app.db.session import get_session

log = logging.getLogger("twiggy.tracking")

POLL_S = 2.0
STREAM_S = 50.0
RETRY_MS = 3000
TERMINAL = {OrderStatus.DELIVERED.value, OrderStatus.CANCELLED.value}


def clock() -> datetime:
    return datetime.now(timezone.utc)


def _event(name: str, data) -> str:
    return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def snapshot(user_id: uuid.UUID, order_id: uuid.UUID) -> dict:
    """The order as track_order sees it now, moved along the simulator's clock first."""
    db = get_session()
    try:
        user = db.get(User, user_id)
        order = orders._get_order(db, user, str(order_id))
        now = clock()
        orders.advance(db, order, now)
        return orders._order_out(db, order, now).model_dump(mode="json")
    finally:
        db.close()


async def order_events(user_id: uuid.UUID, order_id: uuid.UUID) -> AsyncIterator[str]:
    started = time.monotonic()
    yield f"retry: {RETRY_MS}\n\n"
    last = None
    while True:
        try:
            data = await anyio.to_thread.run_sync(snapshot, user_id, order_id)
        except Exception as exc:  # noqa: BLE001  database hiccup: the client reconnects and tries again
            log.warning("order stream read failed: %s", type(exc).__name__)
            yield _event("error", {"code": "TRACKING_UNAVAILABLE", "message": "Tracking paused; reconnecting."})
            return
        key = (data["status"], len(data["events"]))
        if key != last:
            yield _event("order", data)
            last = key
        else:
            yield ": waiting\n\n"   # a comment line: keeps proxies from closing a quiet stream
        if data["status"] in TERMINAL:
            yield _event("end", {"status": data["status"]})
            return
        if time.monotonic() - started + POLL_S > STREAM_S:
            return
        await anyio.sleep(POLL_S)
