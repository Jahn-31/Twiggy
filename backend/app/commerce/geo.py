"""Delivery ETA = cooking time + travel time (dataset README).

Travel uses the straight-line distance, stretched because roads are never
straight, at an average city bike speed, plus a fixed pickup and handover
time. A routing API would be more exact but costs money and can fail; this is
free, never fails, and is within a few minutes for city distances.
"""

import math
import statistics

ROAD_FACTOR = 1.3       # road distance / straight-line distance
SPEED_KMPH = 20.0       # average delivery speed in city traffic
HANDOVER_MINUTES = 5    # pickup at the restaurant + handover at the door
EARTH_RADIUS_KM = 6371.0


def distance_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle (haversine) distance."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(a))


def travel_minutes(km: float) -> int:
    return math.ceil(km * ROAD_FACTOR / SPEED_KMPH * 60) + HANDOVER_MINUTES


def eta_minutes(prep_minutes: int, km: float) -> int:
    return prep_minutes + travel_minutes(km)


def cart_prep_minutes(prep_times: list[int]) -> int:
    """Dishes cook in parallel, so the slowest one decides."""
    return max(prep_times)


def typical_prep_minutes(prep_times: list[int]) -> int:
    """For a restaurant in search results: the median of the matching dishes."""
    return math.ceil(statistics.median(prep_times))
