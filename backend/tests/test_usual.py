"""G2 'your usual' (D-022): what counts, ties, cancelled orders, and a dish that is no longer safe.

Facts used (from data/): R001 (Bengaluru, open): D0001 Mysore Masala Dosa ₹343 and
D0005 Idli Sambar ₹286, no allergens; D0003 Rava Upma, veg, gluten and tree nut.
R049 (Bengaluru, open): D1201 Jeera Rice ₹184, no allergens.
"""

from sqlalchemy import update

from app.db.models import User
from app.genie import agent_tools
from tests.conftest import requires_db

pytestmark = requires_db


def _order(api, h, *dishes):
    """Place one order of these dishes (quantity 1 each) and return its id."""
    api.delete("/api/cart", headers=h)
    for dish_id in dishes:
        assert api.post("/api/cart/items", json={"dish_id": dish_id}, headers=h).status_code == 200
    preview = api.post("/api/orders/preview", headers=h).json()
    r = api.post("/api/orders", json={"confirmation_id": preview["confirmation_id"]}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()["order_id"]


def _usual(api, h):
    r = api.get("/api/orders/usual", headers=h)
    assert r.status_code == 200
    return r.json()["usual"]


def test_no_usual_until_two_orders_from_one_place(api, token_user):
    h, _ = token_user()
    assert _usual(api, h) is None
    _order(api, h, "D0001")
    assert _usual(api, h) is None          # once is "last time", not "your usual"
    _order(api, h, "D1201")
    assert _usual(api, h) is None          # twice, but from two places


def test_usual_is_the_most_ordered_place_with_its_latest_dishes(api, token_user):
    h, _ = token_user()
    _order(api, h, "D0001")
    _order(api, h, "D1201")
    _order(api, h, "D0005")
    u = _usual(api, h)
    assert u["restaurant_id"] == "R001" and u["times_ordered"] == 2
    assert [(i["dish_id"], i["quantity"], i["price"]) for i in u["items"]] == [("D0005", 1, 286)]
    assert u["total"] == 286 and u["all_safe"] and u["delivers_to_you"]


def test_a_tie_goes_to_the_place_ordered_from_last(api, token_user):
    h, _ = token_user()
    _order(api, h, "D0001")
    _order(api, h, "D0001")
    _order(api, h, "D1201")
    _order(api, h, "D1201")
    assert _usual(api, h)["restaurant_id"] == "R049"


def test_cancelled_orders_do_not_count(api, token_user):
    h, _ = token_user()
    _order(api, h, "D0001")
    cancelled = _order(api, h, "D0001")
    assert api.post(f"/api/orders/{cancelled}/cancel", headers=h).status_code == 200
    assert _usual(api, h) is None


def test_a_dish_that_breaks_a_new_rule_is_flagged(api, token_user, db):
    h, user = token_user()
    _order(api, h, "D0003")
    _order(api, h, "D0003")
    assert _usual(api, h)["all_safe"]
    db.execute(update(User).where(User.id == user.id).values(allergens=["gluten"]))
    db.commit()
    u = _usual(api, h)
    item = u["items"][0]
    assert not u["all_safe"] and not item["safe_for_you"] and item["blocked_reasons"]


def test_get_profile_carries_the_usual(api, token_user, db):
    h, user = token_user()
    assert agent_tools.run(db, user, "get_profile", {})["usual"] is None
    _order(api, h, "D0001")
    _order(api, h, "D0001")
    db.expire_all()
    usual = agent_tools.run(db, db.get(User, user.id), "get_profile", {})["usual"]
    assert usual["restaurant_name"] and usual["items"][0]["dish_id"] == "D0001"


def test_the_usual_is_private(api, token_user):
    h, _ = token_user()
    _order(api, h, "D0001")
    _order(api, h, "D0001")
    other, _ = token_user()
    assert _usual(api, other) is None
    assert api.get("/api/orders/usual").status_code == 401
