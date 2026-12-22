"""Cities and delivery areas with fixed coordinates.

Why a fixed list instead of geocoding a typed address: paid geocoding APIs
need keys and money, free ones have strict usage limits and can go down, and
browser location fails for testers outside India. A dropdown of real
neighbourhoods never fails and puts the ETA within a few minutes of reality.
The free-text address is still stored and shown on the order.

Coordinates are approximate neighbourhood centres. Every area lies inside the
box the dataset's restaurants cover for that city (a test checks this), so
travel times stay realistic. CITY_CENTRES is the middle of that box and is
used when only a city is known (eval-token users).
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Area:
    name: str
    lat: float
    lng: float


CITY_CENTRES: dict[str, tuple[float, float]] = {
    "Bengaluru": (12.9715, 77.5880),
    "Chennai": (13.0815, 80.2825),
    "Delhi": (28.6185, 77.2075),
    "Hyderabad": (17.3915, 78.4870),
    "Mumbai": (19.0705, 72.8795),
    "Pune": (18.5215, 73.8665),
}

AREAS: dict[str, list[Area]] = {
    "Bengaluru": [
        Area("MG Road", 12.9750, 77.6060),
        Area("Koramangala", 12.9350, 77.6240),
        Area("Indiranagar", 12.9710, 77.6410),
        Area("Jayanagar", 12.9250, 77.5830),
        Area("Malleshwaram", 13.0030, 77.5700),
    ],
    "Chennai": [
        Area("T. Nagar", 13.0420, 80.2340),
        Area("Mylapore", 13.0340, 80.2680),
        Area("Egmore", 13.0730, 80.2610),
        Area("Nungambakkam", 13.0600, 80.2420),
        Area("Adyar", 13.0070, 80.2570),
    ],
    "Delhi": [
        Area("Connaught Place", 28.6320, 77.2190),
        Area("Karol Bagh", 28.6520, 77.1900),
        Area("Lajpat Nagar", 28.5680, 77.2430),
        Area("Hauz Khas", 28.5500, 77.2000),
        Area("Civil Lines", 28.6810, 77.2220),
    ],
    "Hyderabad": [
        Area("Banjara Hills", 17.4150, 78.4350),
        Area("Ameerpet", 17.4370, 78.4480),
        Area("Begumpet", 17.4440, 78.4620),
        Area("Charminar", 17.3610, 78.4750),
        Area("Secunderabad", 17.4390, 78.4980),
    ],
    "Mumbai": [
        Area("Bandra West", 19.0600, 72.8360),
        Area("Andheri West", 19.1360, 72.8270),
        Area("Dadar", 19.0180, 72.8430),
        Area("Powai", 19.1180, 72.9060),
        Area("Chembur", 19.0620, 72.9000),
    ],
    "Pune": [
        Area("Koregaon Park", 18.5360, 73.8930),
        Area("Kothrud", 18.5070, 73.8070),
        Area("Shivajinagar", 18.5310, 73.8470),
        Area("Viman Nagar", 18.5670, 73.9140),
        Area("Hadapsar", 18.5080, 73.9260),
    ],
}

CITIES = sorted(CITY_CENTRES)


def find_area(city: str, area_name: str) -> Area | None:
    for area in AREAS.get(city, []):
        if area.name.lower() == area_name.strip().lower():
            return area
    return None


# Known alternate names. Keys are lower-case with spaces, hyphens and underscores removed.
CITY_ALIASES: dict[str, str] = {c.lower(): c for c in AREAS} | {
    "bangalore": "Bengaluru", "bombay": "Mumbai", "newdelhi": "Delhi", "madras": "Chennai",
}


def normalise_key(value: str) -> str:
    return "".join(ch for ch in value.lower() if ch not in " -_")


def normalise_city(value: str) -> str | None:
    """'bangalore ' -> 'Bengaluru'. None if the city isn't supported."""
    return CITY_ALIASES.get(normalise_key(value))
