"""'Your usual' from past orders (G2, D-022).

Computed in code, not by the model: the restaurant the user has ordered from most
(cancelled orders don't count), at least twice; on a tie, the one ordered from most
recently. The dishes are those of the latest order there, re-checked against today's
menu and today's profile: prices may have changed, and a dish that broke no rule then
can break one now (a newly added allergy). Offering the usual never places anything:
it goes to the cart, the preview and the user's yes like any other order.
"""

from datetime import datetime

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.commerce.hours import RestaurantStatus, restaurant_status
from app.db.models import Dish, Order, OrderStatus, Restaurant, User
from app.guardrails.rules import dish_violations

MIN_ORDERS = 2   # one order is "last time", not "your usual"


class UsualItem(BaseModel):
    dish_id: str
    name: str
    quantity: int
    price: int                  # today's price, rupees
    safe_for_you: bool          # against today's profile
    blocked_reasons: list[str]


class Usual(BaseModel):
    restaurant_id: str
    restaurant_name: str
    times_ordered: int
    last_ordered_at: datetime
    restaurant_status: RestaurantStatus
    delivers_to_you: bool       # same city as the user today
    items: list[UsualItem]      # from the latest order there
    total: int                  # those items at today's prices
    all_safe: bool


class UsualOut(BaseModel):
    usual: Usual | None


def find_usual(db: Session, user: User, now: datetime) -> Usual | None:
    counted = Order.status != OrderStatus.CANCELLED
    rows = db.execute(
        select(Order.restaurant_id, func.count(), func.max(Order.placed_at))
        .where(Order.user_id == user.id, counted).group_by(Order.restaurant_id)
    ).all()
    if not rows:
        return None
    restaurant_id, times, last = max(rows, key=lambda r: (r[1], r[2]))
    if times < MIN_ORDERS:
        return None

    latest = db.scalars(
        select(Order).where(Order.user_id == user.id, Order.restaurant_id == restaurant_id, counted)
        .order_by(Order.placed_at.desc()).limit(1).options(selectinload(Order.items))
    ).one()
    restaurant = db.get(Restaurant, restaurant_id)
    dishes = {d.id: d for d in db.scalars(select(Dish).where(Dish.id.in_([i.dish_id for i in latest.items])))}

    items = []
    for line in sorted(latest.items, key=lambda i: i.dish_id):
        dish = dishes[line.dish_id]
        problems = [v.message for v in dish_violations(user, dish)]
        items.append(UsualItem(dish_id=dish.id, name=dish.name, quantity=line.quantity, price=dish.price,
                               safe_for_you=not problems, blocked_reasons=problems))
    return Usual(
        restaurant_id=restaurant.id, restaurant_name=restaurant.name, times_ordered=times, last_ordered_at=last,
        restaurant_status=restaurant_status(restaurant, now), delivers_to_you=restaurant.city == user.city,
        items=items, total=sum(i.price * i.quantity for i in items), all_safe=all(i.safe_for_you for i in items),
    )
