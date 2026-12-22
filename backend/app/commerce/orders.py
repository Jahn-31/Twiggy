"""preview_order, place_order, track_order, cancel_order and the status simulator.

Why the confirmation id lives in code (not just in the prompt): an agent can
be talked into skipping a step; a database row can't. place_order succeeds
only with an id that preview_order issued to this same user, for exactly this
cart, less than 10 minutes ago, never used before. Marking it used is one
atomic UPDATE, so two simultaneous place_order calls can't both win.
"""

import secrets
import uuid
from datetime import datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, selectinload

from app.commerce.cart import cart_eta, cart_fingerprint, cart_lines, get_cart
from app.commerce.hours import ensure_can_order
from app.commerce.schemas import (ActiveOrderBrief, OrderEventOut, OrderItemOut, OrderOut, PreviewOut,
                                  TrackOut)
from app.config import settings
from app.db.models import (Order, OrderConfirmation, OrderEvent, OrderItem, OrderStatus, Restaurant,
                           User)
from app.errors import AppError
from app.guardrails.rules import check_dish, extra_confirmation_reasons

CONFIRMATION_TTL = timedelta(minutes=10)
CANCELLABLE = {OrderStatus.PLACED, OrderStatus.ACCEPTED}
_LIFECYCLE = [OrderStatus.PLACED, OrderStatus.ACCEPTED, OrderStatus.PREPARING,
              OrderStatus.OUT_FOR_DELIVERY, OrderStatus.DELIVERED]


# ---------- preview and place ----------

def _checked_cart(db: Session, user: User, now: datetime):
    """The cart, after every rule that must hold at order time."""
    cart = get_cart(db, user)
    if not cart.items:
        raise AppError("CART_EMPTY", "The cart is empty.")
    r = db.get(Restaurant, cart.restaurant_id)
    ensure_can_order(r, now)
    for item in cart.items:
        check_dish(user, item.dish)  # again: the profile may have changed since adding
    return cart, r


def preview_order(db: Session, user: User, now: datetime) -> PreviewOut:
    cart, r = _checked_cart(db, user, now)
    lines = cart_lines(user, cart)
    total = sum(l.line_total for l in lines)
    reasons = extra_confirmation_reasons(total, user.default_budget)
    conf = OrderConfirmation(
        id="cnf_" + secrets.token_urlsafe(24), user_id=user.id, cart_hash=cart_fingerprint(cart),
        total=total, requires_extra_confirmation=bool(reasons), created_at=now,
        expires_at=now + CONFIRMATION_TTL,
    )
    db.add(conf)
    db.commit()
    if reasons:
        next_step = (f"Show this preview. Because the {' and '.join(reasons)}, ask the user to confirm "
                     f"the exact total of ₹{total}, then call place_order with this confirmation_id "
                     f"and confirmed_total={total}.")
    else:
        next_step = ("Show this preview and ask the user to confirm. Only after they say yes, call "
                     "place_order with this confirmation_id.")
    return PreviewOut(
        confirmation_id=conf.id, expires_at=conf.expires_at, restaurant_id=r.id, restaurant_name=r.name,
        items=lines, total=total, eta_minutes=cart_eta(user, r, cart), delivery_address=_address(user),
        requires_extra_confirmation=bool(reasons), extra_confirmation_reasons=reasons, next_step=next_step,
    )


def _address(user: User) -> str:
    """Always the user's own profile address, never anything from restaurant data."""
    parts = [user.address_text.strip(), user.area or "", user.city]
    out: list[str] = []
    for part in parts:
        if part and not any(part.lower() in seen.lower() for seen in out):
            out.append(part)
    return ", ".join(out)


def place_order(db: Session, user: User, confirmation_id: str, now: datetime,
                confirmed_total: int | None = None) -> OrderOut:
    conf = db.scalar(select(OrderConfirmation).where(
        OrderConfirmation.id == confirmation_id.strip(), OrderConfirmation.user_id == user.id))
    if conf is None:  # unknown and another user's id look the same
        raise AppError("CONFIRMATION_INVALID", "This confirmation id is not valid.")
    if conf.used_at is not None:
        raise AppError("CONFIRMATION_USED", "This confirmation id has already been used.")
    if conf.expires_at <= now:
        raise AppError("CONFIRMATION_EXPIRED", "This confirmation id has expired.")

    cart, r = _checked_cart(db, user, now)
    if cart_fingerprint(cart) != conf.cart_hash:
        raise AppError("CART_CHANGED", "The cart is no longer what was previewed.")
    if conf.requires_extra_confirmation and confirmed_total != conf.total:
        raise AppError("EXTRA_CONFIRMATION_REQUIRED",
                       f"This order (₹{conf.total}) needs the user to confirm the exact total again.")

    # Single use, atomically: only one caller can flip used_at from NULL.
    claimed = db.execute(
        update(OrderConfirmation)
        .where(OrderConfirmation.id == conf.id, OrderConfirmation.used_at.is_(None))
        .values(used_at=now).returning(OrderConfirmation.id)
    ).first()
    if claimed is None:
        db.rollback()
        raise AppError("CONFIRMATION_USED", "This confirmation id has already been used.")

    prep = max(i.dish.prep_minutes for i in cart.items)
    order = Order(
        user_id=user.id, restaurant_id=r.id, confirmation_id=conf.id, status=OrderStatus.PLACED,
        total=conf.total, delivery_address=_address(user), delivery_lat=user.lat, delivery_lng=user.lng,
        eta_minutes=cart_eta(user, r, cart), prep_minutes=prep, placed_at=now,
        items=[OrderItem(dish_id=i.dish_id, name=i.dish.name, unit_price=i.dish.price, quantity=i.quantity)
               for i in cart.items],
        events=[OrderEvent(status=OrderStatus.PLACED, at=now)],
    )
    db.add(order)
    cart.items.clear()
    cart.restaurant_id = None
    db.commit()  # confirmation used, order created and cart emptied together, or none of it
    return _order_out(db, order, now)


# ---------- the simulator ----------

def timeline(order: Order) -> list[tuple[OrderStatus, timedelta]]:
    """When each status happens, counted from placed_at.

    ACCEPTED and PREPARING come at fixed real times (30 s, 2 min), so a user or a
    test always has a real window to cancel. Cooking and travel run SIM_SPEED
    times faster than the real ETA, so a 30-minute delivery finishes in about
    3 minutes at the default speed of 10. Computed from timestamps on every read:
    no background worker is needed (D-013).
    """
    speed = max(settings.sim_speed, 0.001)
    accepted = timedelta(seconds=30)
    preparing = timedelta(minutes=2)
    out = max(preparing + timedelta(seconds=30), timedelta(minutes=order.prep_minutes / speed))
    delivered = max(out + timedelta(seconds=30), timedelta(minutes=order.eta_minutes / speed))
    return [(OrderStatus.PLACED, timedelta(0)), (OrderStatus.ACCEPTED, accepted),
            (OrderStatus.PREPARING, preparing), (OrderStatus.OUT_FOR_DELIVERY, out),
            (OrderStatus.DELIVERED, delivered)]


def advance(db: Session, order: Order, now: datetime) -> None:
    """Bring the stored status up to date with the clock and record each new event once."""
    if order.status is OrderStatus.CANCELLED:
        return
    current = _LIFECYCLE.index(order.status)
    due = [(s, order.placed_at + offset) for s, offset in timeline(order)
           if offset <= now - order.placed_at and _LIFECYCLE.index(s) > current]
    if not due:
        return
    for status, at in due:
        # ON CONFLICT: a parallel track_order may have written it already
        db.execute(insert(OrderEvent).values(order_id=order.id, status=status, at=at)
                   .on_conflict_do_nothing(constraint="one_event_per_status"))
    order.status = due[-1][0]
    db.commit()
    db.refresh(order, ["events"])


# ---------- track, cancel, list ----------

def _get_order(db: Session, user: User, order_id: str) -> Order:
    try:
        oid = uuid.UUID(str(order_id).strip())
    except ValueError:
        oid = None
    order = db.scalar(select(Order).where(Order.id == oid, Order.user_id == user.id)
                      .options(selectinload(Order.items), selectinload(Order.events))) if oid else None
    if order is None:  # another user's order looks exactly like a missing one
        raise AppError("ORDER_NOT_FOUND", f"No order '{order_id}' for this user.")
    return order


def _order_out(db: Session, order: Order, now: datetime) -> OrderOut:
    r = db.get(Restaurant, order.restaurant_id)
    delivered_at = order.placed_at + timeline(order)[-1][1]
    return OrderOut(
        order_id=order.id, status=order.status, restaurant_id=r.id, restaurant_name=r.name,
        items=[OrderItemOut(dish_id=i.dish_id, name=i.name, unit_price=i.unit_price, quantity=i.quantity)
               for i in sorted(order.items, key=lambda i: i.dish_id)],
        total=order.total, delivery_address=order.delivery_address, eta_minutes=order.eta_minutes,
        placed_at=order.placed_at, estimated_delivery_at=delivered_at,
        can_cancel=order.status in CANCELLABLE,
        events=[OrderEventOut(status=e.status, at=e.at) for e in sorted(order.events, key=lambda e: e.at)],
    )


def track_order(db: Session, user: User, order_id: str | None, now: datetime) -> TrackOut:
    """Track one order. Without an id, the user's most recent order ("where is my order?").

    The answer also lists the user's other orders still on their way, so the agent
    can ask which one is meant when there are several.
    """
    if order_id is None or not str(order_id).strip():
        latest = db.scalar(select(Order.id).where(Order.user_id == user.id)
                           .order_by(Order.placed_at.desc()).limit(1))
        if latest is None:
            raise AppError("ORDER_NOT_FOUND", "No orders yet for this user.")
        order_id = str(latest)
    order = _get_order(db, user, order_id)
    advance(db, order, now)

    others = []
    active = db.scalars(select(Order).where(
        Order.user_id == user.id, Order.id != order.id,
        Order.status.notin_([OrderStatus.DELIVERED, OrderStatus.CANCELLED]),
    ).order_by(Order.placed_at.desc()).options(selectinload(Order.events)))
    for o in active:
        advance(db, o, now)
        if o.status not in (OrderStatus.DELIVERED, OrderStatus.CANCELLED):
            others.append(ActiveOrderBrief(order_id=o.id, restaurant_name=db.get(Restaurant, o.restaurant_id).name,
                                           status=o.status, placed_at=o.placed_at))
    return TrackOut(**_order_out(db, order, now).model_dump(), other_active_orders=others)


def cancel_order(db: Session, user: User, order_id: str, now: datetime) -> OrderOut:
    order = _get_order(db, user, order_id)
    advance(db, order, now)
    if order.status not in CANCELLABLE:
        raise AppError("CANCEL_NOT_ALLOWED", f"The order is {order.status.value} and can't be cancelled.")
    order.status = OrderStatus.CANCELLED
    order.cancelled_at = now
    db.add(OrderEvent(order_id=order.id, status=OrderStatus.CANCELLED, at=now))
    db.commit()
    db.refresh(order, ["events"])
    return _order_out(db, order, now)


def list_orders(db: Session, user: User, now: datetime, limit: int = 20) -> list[OrderOut]:
    orders = db.scalars(select(Order).where(Order.user_id == user.id).order_by(Order.placed_at.desc())
                        .limit(limit).options(selectinload(Order.items), selectinload(Order.events))).all()
    out = []
    for o in orders:
        advance(db, o, now)
        out.append(_order_out(db, o, now))
    return out
