"""Pure rules, no database: guardrails, ETA maths, opening hours."""

from datetime import datetime, time, timezone

import pytest

from app.commerce import geo
from app.commerce.hours import RestaurantStatus, ensure_can_order, restaurant_status, within_hours
from app.config import settings
from app.db.models import Diet, Dish, Restaurant, User, VegType
from app.errors import CODES, AppError
from app.guardrails.rules import (check_dish, diet_allows, dish_violations, extra_confirmation_reasons,
                                  loosening_changes)


def _dish(veg_type="veg", jain=False, allergens=()):
    return Dish(id="D9999", name="Test dish", veg_type=VegType(veg_type), jain_friendly=jain,
                allergens=list(allergens), price=100, prep_minutes=10, spice_level=1, rating=4.0)


def _user(diet="veg", allergens=()):
    return User(diet=Diet(diet), allergens=list(allergens))


# ---------- diet ----------

@pytest.mark.parametrize("diet, veg_type, jain, allowed", [
    ("nonveg", "nonveg", False, True), ("nonveg", "egg", False, True), ("nonveg", "veg", False, True),
    ("eggetarian", "egg", False, True), ("eggetarian", "veg", False, True),
    ("eggetarian", "nonveg", False, False),
    ("veg", "veg", False, True), ("veg", "egg", False, False), ("veg", "nonveg", False, False),
    ("jain", "veg", True, True), ("jain", "veg", False, False), ("jain", "egg", False, False),
])
def test_diet_matrix(diet, veg_type, jain, allowed):
    assert diet_allows(Diet(diet), _dish(veg_type, jain)) is allowed


def test_allergen_conflict_is_reported_first():
    v = dish_violations(_user("veg", ["peanut"]), _dish("nonveg", allergens=["peanut", "soy"]))
    assert [x.code for x in v] == ["ALLERGEN_CONFLICT", "DIET_CONFLICT"]
    with pytest.raises(AppError) as e:
        check_dish(_user("veg", ["peanut"]), _dish("nonveg", allergens=["peanut"]))
    assert e.value.code == "ALLERGEN_CONFLICT" and "peanut" in e.value.message


def test_egg_allergy_is_separate_from_diet():
    # An eggetarian may eat egg dishes, but not with an egg allergy
    assert dish_violations(_user("eggetarian"), _dish("egg", allergens=["egg"])) == []
    assert [v.code for v in dish_violations(_user("eggetarian", ["egg"]), _dish("egg", allergens=["egg"]))] \
        == ["ALLERGEN_CONFLICT"]


def test_safe_dish_has_no_violations():
    assert dish_violations(_user("jain", ["dairy"]), _dish("veg", jain=True, allergens=["gluten"])) == []


# ---------- extra confirmation ----------

@pytest.mark.parametrize("total, budget, n_reasons", [
    (2000, None, 0), (2001, None, 1), (450, 500, 0), (650, 500, 1), (2500, 500, 2),
])
def test_extra_confirmation_reasons(total, budget, n_reasons):
    assert len(extra_confirmation_reasons(total, budget)) == n_reasons


# ---------- loosening ----------

def test_loosening_detects_only_weaker_rules():
    user = _user("veg", ["dairy", "peanut"])
    assert loosening_changes(user, Diet.JAIN, ["dairy", "peanut", "soy"]) == []   # tighter
    assert loosening_changes(user, None, None) == []
    assert loosening_changes(user, Diet.NONVEG, None) == ["relax diet from veg to nonveg"]
    assert loosening_changes(user, None, ["dairy"]) == ["remove allergen(s) peanut"]


# ---------- ETA ----------

def test_distance_and_travel():
    km = geo.distance_km(12.9750, 77.6060, 12.9350, 77.6240)  # MG Road -> Koramangala
    assert 4.5 < km < 5.0
    # 4.8 km * 1.3 road factor at 20 km/h = 19 min, + 5 handover
    assert geo.travel_minutes(km) == 24
    assert geo.eta_minutes(10, km) == 34
    assert geo.travel_minutes(0) == geo.HANDOVER_MINUTES


def test_cart_and_typical_prep():
    assert geo.cart_prep_minutes([10, 25, 18]) == 25   # cooked in parallel
    assert geo.typical_prep_minutes([10, 12, 30]) == 12


# ---------- opening hours ----------

@pytest.mark.parametrize("open_, close, now, inside", [
    ("10:00", "23:00", "09:59", False), ("10:00", "23:00", "10:00", True),
    ("10:00", "23:00", "22:59", True), ("10:00", "23:00", "23:00", False),
    ("18:00", "02:00", "17:59", False), ("18:00", "02:00", "18:00", True),
    ("18:00", "02:00", "23:30", True), ("18:00", "02:00", "01:59", True),
    ("18:00", "02:00", "02:00", False), ("18:00", "02:00", "12:00", False),
])
def test_within_hours_is_midnight_safe(open_, close, now, inside):
    t = lambda s: time.fromisoformat(s)
    assert within_hours(t(open_), t(close), t(now)) is inside


def _restaurant(is_open=True, open_="10:00", close="23:00"):
    return Restaurant(id="R999", name="Test", is_open=is_open,
                      open_time=time.fromisoformat(open_), close_time=time.fromisoformat(close))


def test_status_uses_ist_not_server_clock():
    r = _restaurant()
    # 18:00 UTC is 23:30 IST: outside 10:00-23:00, though 18:00 looks "inside"
    assert restaurant_status(r, datetime(2026, 12, 22, 18, 0, tzinfo=timezone.utc)) \
        is RestaurantStatus.OUTSIDE_HOURS
    assert restaurant_status(r, datetime(2026, 12, 22, 6, 0, tzinfo=timezone.utc)) is RestaurantStatus.OPEN


def test_is_open_false_always_closed():
    noon_ist = datetime(2026, 12, 22, 6, 30, tzinfo=timezone.utc)
    assert restaurant_status(_restaurant(is_open=False), noon_ist) is RestaurantStatus.CLOSED
    with pytest.raises(AppError) as e:
        ensure_can_order(_restaurant(is_open=False), noon_ist)
    assert e.value.code == "RESTAURANT_CLOSED"


def test_outside_hours_blocks_only_when_enforced(monkeypatch):
    late = datetime(2026, 12, 22, 18, 0, tzinfo=timezone.utc)  # 23:30 IST
    assert ensure_can_order(_restaurant(), late) is RestaurantStatus.OUTSIDE_HOURS
    monkeypatch.setattr(settings, "enforce_hours", True)
    with pytest.raises(AppError) as e:
        ensure_can_order(_restaurant(), late)
    assert e.value.code == "OUTSIDE_HOURS"


# ---------- error codes ----------

def test_error_codes_are_upper_snake_and_have_hints():
    for code, (status, hint) in CODES.items():
        assert code == code.upper() and " " not in code
        assert 400 <= status < 600 and hint
        # Only Genie's own failures are server errors; every rule the user can break is a 4xx
        assert status < 500 or code in {"TOOL_FAILED", "GENIE_UNAVAILABLE"}
    with pytest.raises(ValueError):
        AppError("not_a_code", "x")
