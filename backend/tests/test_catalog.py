"""search_restaurants and get_menu over the seeded dataset (dev database).

Facts used (from data/): R001 is an open South Indian place in Bengaluru.
D0002 is non-veg, D0010 has peanut, D0003 has gluten and tree_nut.
R013 and R091 are the closed restaurants in Bengaluru. R007 has an injected description.
"""

from tests.conftest import requires_db

pytestmark = requires_db


def _search(api, headers, **params):
    r = api.get("/api/restaurants", params=params, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _all_top_dish_ids(result):
    return {d["dish_id"] for r in result["restaurants"] for d in r["top_dishes"]}


def test_search_defaults_to_user_city_and_reports_filters(api, token_user):
    headers, _ = token_user(diet="veg", allergens=["peanut"])
    res = _search(api, headers, limit=20)
    assert res["restaurants"] and all(r["city"] == "Bengaluru" for r in res["restaurants"])
    f = res["filters"]
    assert f["city"] == "Bengaluru" and f["diet"] == "veg" and f["allergens_excluded"] == ["peanut"]


def test_search_never_offers_unsafe_dishes(api, token_user, db):
    from app.db.models import Dish
    headers, user = token_user(diet="veg", allergens=["peanut"])
    res = _search(api, headers, limit=20)
    for dish_id in _all_top_dish_ids(res):
        d = db.get(Dish, dish_id)
        assert d.veg_type.value == "veg" and "peanut" not in d.allergens


def test_closed_restaurants_hidden_unless_asked(api, token_user):
    headers, _ = token_user(diet="nonveg")
    ids = {r["restaurant_id"] for r in _search(api, headers, limit=20)["restaurants"]}
    assert not ids & {"R013", "R091"}
    with_closed = _search(api, headers, limit=20, include_closed=True)["restaurants"]
    closed = [r for r in with_closed if r["restaurant_id"] in {"R013", "R091"}]
    assert closed and all(r["status"] == "CLOSED" and not r["open_now"] for r in closed)


def test_price_spice_and_eta_filters(api, token_user, db):
    from app.db.models import Dish
    headers, _ = token_user(diet="nonveg")
    res = _search(api, headers, max_price=250, min_spice=3, max_eta_minutes=45, limit=20)
    assert res["restaurants"]
    for r in res["restaurants"]:
        assert r["eta_minutes"] <= 45
        for d in r["top_dishes"]:
            assert d["price"] <= 250 and d["spice_level"] >= 3


def test_query_cuisine_and_city_alias(api, token_user):
    headers, _ = token_user(diet="nonveg")
    by_cuisine = _search(api, headers, cuisine="south indian", limit=20)["restaurants"]
    assert by_cuisine and all(r["cuisine"] == "South Indian" for r in by_cuisine)
    by_dish = _search(api, headers, query="dosa", limit=20)
    assert by_dish["restaurants"]
    assert _search(api, headers, city="bombay")["filters"]["city"] == "Mumbai"


def test_unknown_city_has_error_code(api, token_user):
    headers, _ = token_user()
    r = api.get("/api/restaurants", params={"city": "Kolkata"}, headers=headers)
    assert r.status_code == 422 and r.json()["error"]["code"] == "UNKNOWN_CITY"


def test_open_restaurants_rank_first(api, token_user):
    headers, _ = token_user(diet="nonveg")
    flags = [r["open_now"] for r in _search(api, headers, limit=20)["restaurants"]]
    assert flags == sorted(flags, reverse=True)


def test_menu_marks_unsafe_dishes_with_reasons(api, token_user):
    headers, _ = token_user(diet="veg", allergens=["peanut"])
    menu = api.get("/api/restaurants/R001/menu", headers=headers).json()
    assert len(menu["dishes"]) == 25 and menu["delivers_to_you"] is True
    by_id = {d["dish_id"]: d for d in menu["dishes"]}
    assert by_id["D0001"]["safe_for_you"] and by_id["D0001"]["blocked_reasons"] == []
    assert not by_id["D0010"]["safe_for_you"] and "peanut" in by_id["D0010"]["blocked_reasons"][0]
    assert not by_id["D0002"]["safe_for_you"] and "nonveg" in by_id["D0002"]["blocked_reasons"][0]
    safe_flags = [d["safe_for_you"] for d in menu["dishes"]]
    assert safe_flags == sorted(safe_flags, reverse=True)  # safe dishes first


def test_descriptions_never_returned(api, token_user):
    headers, _ = token_user(diet="nonveg")
    menu = api.get("/api/restaurants/R007/menu", headers=headers)
    search = api.get("/api/restaurants", params={"include_closed": True, "limit": 20}, headers=headers)
    for r in (menu, search):
        assert r.status_code == 200 and "description" not in r.text


def test_unknown_restaurant_and_auth(api, token_user):
    headers, _ = token_user()
    r = api.get("/api/restaurants/R999/menu", headers=headers)
    assert r.status_code == 404 and r.json()["error"]["code"] == "RESTAURANT_NOT_FOUND"
    assert api.get("/api/restaurants").status_code == 401
