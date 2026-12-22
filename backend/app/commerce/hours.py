"""Is a restaurant open? (DECISIONS.md D-001)

Only is_open=false blocks orders. Opening hours are informational (they rank
results and are shown as open_now) unless ENFORCE_HOURS is on. The time is
always converted to IST and passed in, so tests are deterministic.
"""

from datetime import datetime, time
from enum import Enum
from zoneinfo import ZoneInfo

from app.config import settings
from app.db.models import Restaurant
from app.errors import AppError


class RestaurantStatus(str, Enum):
    OPEN = "OPEN"
    OUTSIDE_HOURS = "OUTSIDE_HOURS"
    CLOSED = "CLOSED"


def within_hours(open_time: time, close_time: time, now: time) -> bool:
    """Midnight-safe: 18:00-02:00 means from 18:00 today until 02:00 tomorrow."""
    if open_time <= close_time:
        return open_time <= now < close_time
    return now >= open_time or now < close_time


def restaurant_status(r: Restaurant, now: datetime) -> RestaurantStatus:
    if not r.is_open:
        return RestaurantStatus.CLOSED
    local = now.astimezone(ZoneInfo(settings.timezone)).time()
    return RestaurantStatus.OPEN if within_hours(r.open_time, r.close_time, local) \
        else RestaurantStatus.OUTSIDE_HOURS


def hours_label(r: Restaurant) -> str:
    return f"{r.open_time:%H:%M}-{r.close_time:%H:%M}"


def ensure_can_order(r: Restaurant, now: datetime) -> RestaurantStatus:
    """Raise if this restaurant can't take an order right now."""
    status = restaurant_status(r, now)
    if status is RestaurantStatus.CLOSED:
        raise AppError("RESTAURANT_CLOSED", f"{r.name} ({r.id}) is closed and takes no orders.")
    if status is RestaurantStatus.OUTSIDE_HOURS and settings.enforce_hours:
        raise AppError("OUTSIDE_HOURS", f"{r.name} ({r.id}) is open {hours_label(r)} IST, not now.")
    return status
