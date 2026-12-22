"""The user's cart: one per user, one restaurant per cart.

Every dish goes through the guardrails when it is added or its quantity
changes. preview_order and place_order check again, because the profile may
have changed since.
"""

import hashlib
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, selectinload

from app.commerce import geo
from app.commerce.hours import ensure_can_order, restaurant_status
from app.commerce.schemas import CartLine, CartView
from app.db.models import Cart, CartItem, Dish, Restaurant, User
from app.errors import AppError
from app.guardrails.rules import check_dish, dish_violations

MAX_QUANTITY = 20  # per dish; "10 biryanis for the office" fits


def get_cart(db: Session, user: User) -> Cart:
    """The user's cart, created on first use. Safe if two requests create it at once."""
    db.execute(insert(Cart).values(user_id=user.id).on_conflict_do_nothing(index_elements=["user_id"]))
    return db.scalar(select(Cart).where(Cart.user_id == user.id)
                     .options(selectinload(Cart.items).selectinload(CartItem.dish)))


def cart_fingerprint(cart: Cart) -> str:
    """Restaurant, dishes, quantities and current prices. Any change gives a new value,
    which is how place_order knows the cart is still exactly what was previewed."""
    parts = [cart.restaurant_id or ""] + sorted(
        f"{i.dish_id}:{i.quantity}:{i.dish.price}" for i in cart.items)
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


def cart_lines(user: User, cart: Cart) -> list[CartLine]:
    return [CartLine(dish_id=i.dish_id, name=i.dish.name, unit_price=i.dish.price, quantity=i.quantity,
                     line_total=i.dish.price * i.quantity, veg_type=i.dish.veg_type,
                     allergens=sorted(i.dish.allergens), safe_for_you=not dish_violations(user, i.dish))
            for i in sorted(cart.items, key=lambda i: i.dish_id)]


def cart_eta(user: User, restaurant: Restaurant, cart: Cart) -> int:
    km = geo.distance_km(restaurant.lat, restaurant.lng, user.lat, user.lng)
    return geo.eta_minutes(geo.cart_prep_minutes([i.dish.prep_minutes for i in cart.items]), km)


def view_cart(db: Session, user: User, now: datetime) -> CartView:
    cart = get_cart(db, user)
    db.commit()
    if not cart.items:
        return CartView(restaurant_id=None, restaurant_name=None, restaurant_status=None, items=[],
                        item_count=0, total=0, eta_minutes=None, warnings=[])
    r = db.get(Restaurant, cart.restaurant_id)
    lines = cart_lines(user, cart)
    status = restaurant_status(r, now)
    warnings = [f"{l.name} ({l.dish_id}) no longer fits the user's profile; remove it."
                for l in lines if not l.safe_for_you]
    if status.value == "CLOSED":
        warnings.append(f"{r.name} is closed and can't take this order.")
    return CartView(restaurant_id=r.id, restaurant_name=r.name, restaurant_status=status, items=lines,
                    item_count=sum(l.quantity for l in lines), total=sum(l.line_total for l in lines),
                    eta_minutes=cart_eta(user, r, cart), warnings=warnings)


def _check_quantity(quantity: int) -> None:
    if not 1 <= quantity <= MAX_QUANTITY:
        raise AppError("QUANTITY_INVALID", f"Quantity {quantity} is not allowed; use 1 to {MAX_QUANTITY}.")


def _get_dish(db: Session, dish_id: str) -> Dish:
    dish = db.get(Dish, dish_id.strip().upper())
    if dish is None:
        raise AppError("DISH_NOT_FOUND", f"No dish with id '{dish_id}'.")
    return dish


def add_to_cart(db: Session, user: User, dish_id: str, now: datetime, quantity: int = 1,
                replace_cart: bool = False) -> CartView:
    """Add quantity of a dish (adds to any already in the cart)."""
    _check_quantity(quantity)
    dish = _get_dish(db, dish_id)
    r = dish.restaurant
    if r.city != user.city:
        raise AppError("OUT_OF_DELIVERY_AREA",
                       f"{r.name} is in {r.city}; the user's delivery address is in {user.city}.")
    ensure_can_order(r, now)
    check_dish(user, dish)

    cart = get_cart(db, user)
    if cart.items and cart.restaurant_id != r.id:
        if not replace_cart:
            current = db.get(Restaurant, cart.restaurant_id)
            raise AppError("CART_HAS_OTHER_RESTAURANT",
                           f"The cart has dishes from {current.name} ({current.id}); "
                           f"{dish.name} is from {r.name} ({r.id}). One restaurant per cart.")
        cart.items.clear()
    cart.restaurant_id = r.id

    item = next((i for i in cart.items if i.dish_id == dish.id), None)
    if item is None:
        cart.items.append(CartItem(dish_id=dish.id, quantity=quantity, dish=dish))
    else:
        _check_quantity(item.quantity + quantity)
        item.quantity += quantity
    db.commit()
    return view_cart(db, user, now)


def update_cart_item(db: Session, user: User, dish_id: str, quantity: int, now: datetime) -> CartView:
    """Set a dish's quantity exactly; 0 removes it ("make it two", "remove the naan")."""
    cart = get_cart(db, user)
    key = dish_id.strip().upper()
    item = next((i for i in cart.items if i.dish_id == key), None)
    if item is None:
        raise AppError("NOT_IN_CART", f"Dish '{dish_id}' is not in the cart.")
    if quantity == 0:
        cart.items.remove(item)
        if not cart.items:
            cart.restaurant_id = None
    else:
        _check_quantity(quantity)
        check_dish(user, item.dish)  # the profile may have changed since it was added
        item.quantity = quantity
    db.commit()
    return view_cart(db, user, now)


def clear_cart(db: Session, user: User, now: datetime) -> CartView:
    cart = get_cart(db, user)
    cart.items.clear()
    cart.restaurant_id = None
    db.commit()
    return view_cart(db, user, now)
