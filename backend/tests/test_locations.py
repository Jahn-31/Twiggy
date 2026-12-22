"""Delivery areas must sit where the dataset's restaurants are, or ETAs turn silly. No database needed."""

import pytest

from app.auth.locations import AREAS, CITIES, CITY_CENTRES, find_area
from app.db.dataset import load_dataset


@pytest.fixture(scope="module")
def city_boxes():
    boxes = {}
    for r in load_dataset().restaurants:
        lat0, lat1, lng0, lng1 = boxes.get(r.city, (90, -90, 180, -180))
        boxes[r.city] = (min(lat0, r.lat), max(lat1, r.lat), min(lng0, r.lng), max(lng1, r.lng))
    return boxes


def test_cities_match_the_dataset(city_boxes):
    assert set(CITIES) == set(city_boxes) == set(AREAS)


def test_every_area_is_inside_its_citys_restaurant_box(city_boxes):
    for city, areas in AREAS.items():
        lat0, lat1, lng0, lng1 = city_boxes[city]
        for a in areas:
            assert lat0 <= a.lat <= lat1 and lng0 <= a.lng <= lng1, f"{city}/{a.name} is outside"


def test_city_centres_are_inside_the_box(city_boxes):
    for city, (lat, lng) in CITY_CENTRES.items():
        lat0, lat1, lng0, lng1 = city_boxes[city]
        assert lat0 <= lat <= lat1 and lng0 <= lng <= lng1


def test_find_area_ignores_case_and_spaces():
    assert find_area("Bengaluru", "  koramangala ").name == "Koramangala"
    assert find_area("Bengaluru", "Andheri West") is None  # wrong city
    assert find_area("Atlantis", "Koramangala") is None
