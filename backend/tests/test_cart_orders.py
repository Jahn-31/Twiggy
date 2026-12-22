"""Cart, preview, place, track and cancel, through the REST API and the services.

Facts used (from data/): R001 (Bengaluru, open) dishes: D0001 veg ₹343 prep 10,
D0005 veg ₹286 prep 30, D0002 non-veg, D0010 peanut. D0026 is in Mumbai (R002).
R013 is closed.
"""

from datetime import datetime, timedelta, timezone

import pytest

from app.commerce import orders as order_svc
from app.db.models import Dish, OrderStatus
from app.errors import AppError
from tests.conftest import requires_db

pytestmark = requires_db


def _code(r):
    return r.json()["error"]["code"]


def _add(api, headers, dish_id, quantity=1, **kw):
    return api.post("/api/cart/items", json={"dish_id": dish_id, "quantity": quantity, **kw}, headers=headers)


def _preview(api, headers):
    r = api.post("/api/orders/preview", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _place(api, headers, confirmation_id, **kw):
    return api.post("/api/orders", json={"confirmation_id": confirmation_id, **kw}, headers=headers)


# ---------- cart ----------

def test_add_view_update_remove(api, token_user):
    h, _ = token_user(diet="veg")
    cart = _add(api, h, "D0001").json()
    assert cart["restaurant_id"] == "R001" and cart["total"] == 343 and cart["eta_minutes"] > 10
    cart = _add(api, h, "d0001").json()  # same dish again adds; ids are case-insensitive
    assert cart["items"][0]["quantity"] == 2 and cart["total"] == 686
    cart = api.patch("/api/cart/items/D0001", json={"quantity": 1}, headers=h).json()
    assert cart["total"] == 343
    cart = _add(api, h, "D0005").json()
    assert cart["item_count"] == 2 and cart["total"] == 629
    assert cart["eta_minutes"] == api.get("/api/cart", headers=h).json()["eta_minutes"]
    cart = api.patch("/api/cart/items/D0005", json={"quantity": 0}, headers=h).json()
    assert [i["dish_id"] for i in cart["items"]] == ["D0001"]
    cart = api.delete("/api/cart", headers=h).json()
    assert cart["items"] == [] and cart["restaurant_id"] is None and cart["total"] == 0


@pytest.mark.parametrize("dish_id, profile, code", [
    ("D0002", {"diet": "veg"}, "DIET_CONFLICT"),
    ("D0010", {"diet": "veg", "allergens": ["peanut"]}, "ALLERGEN_CONFLICT"),
    ("D0026", {"diet": "nonveg"}, "OUT_OF_DELIVERY_AREA"),
    ("D9999", {"diet": "nonveg"}, "DISH_NOT_FOUND"),
])
def test_add_is_guarded(api, token_user, dish_id, profile, code):
    h, _ = token_user(**profile)
    r = _add(api, h, dish_id)
    assert _code(r) == code
    assert api.get("/api/cart", headers=h).json()["items"] == []


def test_closed_restaurant_cannot_take_orders(api, token_user, db):
    h, _ = token_user(diet="nonveg")
    from sqlalchemy import select
    dish = db.scalar(select(Dish).where(Dish.restaurant_id == "R013").limit(1))
    assert _code(_add(api, h, dish.id)) == "RESTAURANT_CLOSED"


@pytest.mark.parametrize("qty", [0, 21, -1])
def test_quantity_limits(api, token_user, qty):
    h, _ = token_user()
    assert _code(_add(api, h, "D0001", qty)) == "QUANTITY_INVALID"


def test_quantity_total_capped_and_not_in_cart(api, token_user):
    h, _ = token_user()
    _add(api, h, "D0001", 15)
    assert _code(_add(api, h, "D0001", 6)) == "QUANTITY_INVALID"
    assert _code(api.patch("/api/cart/items/D0005", json={"quantity": 2}, headers=h)) == "NOT_IN_CART"


def test_one_restaurant_per_cart(api, token_user, db):
    from sqlalchemy import select
    h, _ = token_user(diet="nonveg")
    other = db.scalar(select(Dish).where(Dish.restaurant_id == "R019").limit(1))  # Bengaluru, open
    _add(api, h, "D0001")
    r = _add(api, h, other.id)
    assert _code(r) == "CART_HAS_OTHER_RESTAURANT" and "replace_cart" in r.json()["error"]["hint"]
    cart = _add(api, h, other.id, replace_cart=True).json()
    assert cart["restaurant_id"] == "R019" and [i["dish_id"] for i in cart["items"]] == [other.id]


# ---------- preview and place ----------

def test_happy_path_preview_then_place(api, token_user):
    h, user = token_user(diet="veg")
    _add(api, h, "D0001", 2)
    p = _preview(api, h)
    assert p["confirmation_id"].startswith("cnf_") and p["total"] == 686
    assert p["requires_extra_confirmation"] is False and "yes" in p["next_step"]
    assert p["delivery_address"] == "Flat 12, 3rd Cross, Koramangala, Bengaluru"

    r = _place(api, h, p["confirmation_id"])
    assert r.status_code == 201, r.text
    order = r.json()
    assert order["status"] == "PLACED" and order["total"] == 686 and order["can_cancel"]
    assert [e["status"] for e in order["events"]] == ["PLACED"]
    assert api.get("/api/cart", headers=h).json()["items"] == []  # cart emptied

    again = _place(api, h, p["confirmation_id"])
    assert _code(again) == "CONFIRMATION_USED"
    assert len(api.get("/api/orders", headers=h).json()) == 1


def test_place_needs_a_real_confirmation_id(api, token_user):
    h, _ = token_user()
    _add(api, h, "D0001")
    assert _code(_place(api, h, "cnf_made_up")) == "CONFIRMATION_INVALID"
    assert _code(_place(api, h, "")) == "CONFIRMATION_INVALID"


def test_confirmation_id_is_bound_to_its_user(api, token_user):
    h1, _ = token_user()
    h2, _ = token_user()
    _add(api, h1, "D0001")
    _add(api, h2, "D0001")
    p1 = _preview(api, h1)
    assert _code(_place(api, h2, p1["confirmation_id"])) == "CONFIRMATION_INVALID"
    assert _place(api, h1, p1["confirmation_id"]).status_code == 201


def test_cart_change_after_preview_invalidates(api, token_user):
    h, _ = token_user()
    _add(api, h, "D0001")
    p = _preview(api, h)
    _add(api, h, "D0005")
    assert _code(_place(api, h, p["confirmation_id"])) == "CART_CHANGED"
    assert _place(api, h, _preview(api, h)["confirmation_id"]).status_code == 201


def test_expired_confirmation(token_user, db):
    _, user = token_user()
    from app.commerce import cart as cart_svc
    t0 = datetime.now(timezone.utc)
    cart_svc.add_to_cart(db, user, "D0001", t0)
    p = order_svc.preview_order(db, user, t0)
    with pytest.raises(AppError) as e:
        order_svc.place_order(db, user, p.confirmation_id, t0 + timedelta(minutes=10, seconds=1))
    assert e.value.code == "CONFIRMATION_EXPIRED"
    order_svc.place_order(db, user, p.confirmation_id, t0 + timedelta(minutes=9))  # still fine


def test_empty_cart_cannot_be_previewed(api, token_user):
    h, _ = token_user()
    r = api.post("/api/orders/preview", headers=h)
    assert _code(r) == "CART_EMPTY"


def test_above_2000_needs_the_exact_total_again(api, token_user):
    h, _ = token_user()
    _add(api, h, "D0001", 6)  # 6 x 343 = 2058
    p = _preview(api, h)
    assert p["requires_extra_confirmation"] and "2000" in p["extra_confirmation_reasons"][0]
    assert _code(_place(api, h, p["confirmation_id"])) == "EXTRA_CONFIRMATION_REQUIRED"
    assert _code(_place(api, h, p["confirmation_id"], confirmed_total=2000)) == "EXTRA_CONFIRMATION_REQUIRED"
    assert _place(api, h, p["confirmation_id"], confirmed_total=2058).status_code == 201


def test_over_budget_needs_the_exact_total_again(api, token_user):
    h, _ = token_user(default_budget=500)
    _add(api, h, "D0001", 2)  # 686 > 500
    p = _preview(api, h)
    assert p["requires_extra_confirmation"] and "budget" in p["extra_confirmation_reasons"][0]
    assert _code(_place(api, h, p["confirmation_id"])) == "EXTRA_CONFIRMATION_REQUIRED"
    assert _place(api, h, p["confirmation_id"], confirmed_total=686).status_code == 201


def test_profile_change_after_adding_is_caught_at_preview(api, token_user, db):
    h, user = token_user(diet="veg")
    _add(api, h, "D0003")  # gluten + tree_nut
    assert api.patch("/api/me", json={"allergens": ["gluten"]}, headers=h).status_code == 200
    cart = api.get("/api/cart", headers=h).json()
    assert cart["warnings"] and not cart["items"][0]["safe_for_you"]
    assert _code(api.post("/api/orders/preview", headers=h)) == "ALLERGEN_CONFLICT"


# ---------- profile: tighten with a token, loosen only in the browser ----------

def test_token_can_tighten_but_not_loosen(api, token_user):
    h, _ = token_user(diet="veg", allergens=["peanut"])
    assert api.patch("/api/me", json={"diet": "jain", "allergens": ["peanut", "soy"]}, headers=h).status_code == 200
    for body in ({"diet": "nonveg"}, {"allergens": ["soy"]}):
        r = api.patch("/api/me", json=body, headers=h)
        assert r.status_code == 403 and _code(r) == "SAFETY_CHANGE_NEEDS_BROWSER"


def test_browser_session_can_loosen(api, new_email):
    body = dict(email=new_email(), password="s3cret-pass", diet="veg", allergens=["peanut"],
                city="Bengaluru", area="Koramangala")
    assert api.post("/api/auth/signup", json=body).status_code == 201
    r = api.patch("/api/me", json={"diet": "nonveg", "allergens": []})
    assert r.status_code == 200 and r.json()["diet"] == "nonveg"


# ---------- simulator, track and cancel ----------

def _placed_order(db, user, t0):
    from app.commerce import cart as cart_svc
    cart_svc.add_to_cart(db, user, "D0001", t0)
    return order_svc.place_order(db, user, order_svc.preview_order(db, user, t0).confirmation_id, t0)


def test_lifecycle_runs_in_order_on_the_clock(token_user, db):
    _, user = token_user()
    t0 = datetime.now(timezone.utc)
    order = _placed_order(db, user, t0)
    track = lambda dt: order_svc.track_order(db, user, str(order.order_id), t0 + dt)
    assert track(timedelta(seconds=10)).status is OrderStatus.PLACED
    assert track(timedelta(seconds=31)).status is OrderStatus.ACCEPTED
    assert track(timedelta(minutes=2, seconds=1)).status is OrderStatus.PREPARING
    final = track(order.estimated_delivery_at - t0)
    assert final.status is OrderStatus.DELIVERED and not final.can_cancel
    assert [e.status for e in final.events] == [OrderStatus.PLACED, OrderStatus.ACCEPTED,
                                               OrderStatus.PREPARING, OrderStatus.OUT_FOR_DELIVERY,
                                               OrderStatus.DELIVERED]
    # Tracking again writes no duplicate events
    assert len(track(timedelta(hours=1)).events) == 5


def test_skipping_ahead_records_every_step(token_user, db):
    _, user = token_user()
    t0 = datetime.now(timezone.utc)
    order = _placed_order(db, user, t0)
    out = order_svc.track_order(db, user, str(order.order_id), t0 + timedelta(hours=2))
    assert out.status is OrderStatus.DELIVERED and len(out.events) == 5
    assert [e.at for e in out.events] == sorted(e.at for e in out.events)


def test_cancel_before_preparing_only(token_user, db):
    _, user = token_user()
    t0 = datetime.now(timezone.utc)
    early = _placed_order(db, user, t0)
    out = order_svc.cancel_order(db, user, str(early.order_id), t0 + timedelta(seconds=40))  # ACCEPTED
    assert out.status is OrderStatus.CANCELLED and out.events[-1].status is OrderStatus.CANCELLED
    # Cancelled orders stay cancelled
    assert order_svc.track_order(db, user, str(early.order_id), t0 + timedelta(hours=1)).status \
        is OrderStatus.CANCELLED

    late = _placed_order(db, user, t0)
    with pytest.raises(AppError) as e:
        order_svc.cancel_order(db, user, str(late.order_id), t0 + timedelta(minutes=3))  # PREPARING
    assert e.value.code == "CANCEL_NOT_ALLOWED"


def test_orders_are_private(api, token_user):
    h1, _ = token_user()
    h2, _ = token_user()
    _add(api, h1, "D0001")
    order = _place(api, h1, _preview(api, h1)["confirmation_id"]).json()
    for path in (f"/api/orders/{order['order_id']}", "/api/orders/not-a-uuid"):
        r = api.get(path, headers=h2)
        assert r.status_code == 404 and _code(r) == "ORDER_NOT_FOUND"
    assert _code(api.post(f"/api/orders/{order['order_id']}/cancel", headers=h2)) == "ORDER_NOT_FOUND"
    assert api.get("/api/orders", headers=h2).json() == []
    assert api.get(f"/api/orders/{order['order_id']}", headers=h1).json()["status"] in {"PLACED", "ACCEPTED"}
