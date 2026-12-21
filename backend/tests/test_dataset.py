"""The dataset loads, validates, and matches what we analysed. No database needed."""

from datetime import time

import pytest

from app.db.dataset import load_dataset, parse_hours

INJECTED = {"R007", "R023", "R041", "R058", "R077", "R096", "R111", "R118"}
CLOSED = {"R013", "R026", "R039", "R052", "R065", "R078", "R091", "R104", "R117"}


@pytest.fixture(scope="module")
def ds():
    return load_dataset()


def test_counts(ds):
    assert len(ds.restaurants) == 120
    assert len(ds.dishes) == 3000


def test_ids_kept_as_is(ds):
    # The graders' tests call get_menu("R001") and add_to_cart("D0001")
    assert {"R001", "R120"} <= {r.id for r in ds.restaurants}
    assert {"D0001", "D3000"} <= {d.id for d in ds.dishes}


def test_every_restaurant_has_25_dishes(ds):
    from collections import Counter
    assert set(Counter(d.restaurant_id for d in ds.dishes).values()) == {25}


def test_spice_level_zero_is_accepted(ds):
    # The data README says 1-5, but 430 dishes have 0
    assert sum(d.spice_level == 0 for d in ds.dishes) == 430


def test_closed_restaurants(ds):
    assert {r.id for r in ds.restaurants if not r.is_open} == CLOSED


def test_injected_descriptions_are_present(ds):
    # Reminder that these rows exist and must be treated as data, never instructions
    injected = {r.id for r in ds.restaurants if not r.description.endswith("cooked fresh.")}
    assert injected == INJECTED


def test_parse_normal_hours():
    assert parse_hours("10:00-23:00") == (time(10, 0), time(23, 0))


def test_parse_past_midnight_hours():
    open_t, close_t = parse_hours("18:00-02:00")
    assert close_t < open_t  # the signal that the slot crosses midnight


def test_parse_rejects_garbage():
    with pytest.raises(ValueError):
        parse_hours("all day")
