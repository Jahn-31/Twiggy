"""Typed results of the commerce services.

The REST API returns these as JSON, and the MCP tools will use them as their
output schemas, so both always describe the same data.

Restaurant descriptions are deliberately absent: some contain prompt
injections, and what never reaches the model can't mislead it (D-006).
"""

import uuid
from datetime import datetime

from pydantic import BaseModel

from app.commerce.hours import RestaurantStatus
from app.db.models import OrderStatus, VegType


class DishBrief(BaseModel):
    dish_id: str
    name: str
    price: int
    veg_type: VegType
    spice_level: int
    rating: float


class RestaurantResult(BaseModel):
    restaurant_id: str
    name: str
    cuisine: str
    city: str
    rating: float
    price_band: int
    hours: str               # "10:00-23:00", IST
    open_now: bool
    status: RestaurantStatus
    distance_km: float
    eta_minutes: int         # typical cooking time of the matching dishes + travel
    matching_dishes: int     # dishes that fit the user's profile and the filters
    top_dishes: list[DishBrief]


class AppliedFilters(BaseModel):
    """What the search actually used, so the caller can tell the user."""
    city: str
    diet: str                # from the user's profile; always applied
    allergens_excluded: list[str]  # from the user's profile; always applied
    cuisine: str | None = None
    query: str | None = None
    max_price: int | None = None
    min_rating: float | None = None
    max_eta_minutes: int | None = None
    min_spice: int | None = None
    max_spice: int | None = None
    veg_only: bool = False
    include_closed: bool = False


class SearchResult(BaseModel):
    restaurants: list[RestaurantResult]
    filters: AppliedFilters


class MenuDish(DishBrief):
    allergens: list[str]
    jain_friendly: bool
    prep_minutes: int
    eta_minutes: int
    safe_for_you: bool
    blocked_reasons: list[str]  # why it isn't safe; empty when safe_for_you


class Menu(BaseModel):
    restaurant_id: str
    name: str
    cuisine: str
    city: str
    rating: float
    hours: str
    open_now: bool
    status: RestaurantStatus
    delivers_to_you: bool    # same city as the user
    distance_km: float
    dishes: list[MenuDish]   # safe dishes first


class CartLine(BaseModel):
    dish_id: str
    name: str
    unit_price: int
    quantity: int
    line_total: int
    veg_type: VegType
    allergens: list[str]
    safe_for_you: bool


class CartView(BaseModel):
    restaurant_id: str | None
    restaurant_name: str | None
    restaurant_status: RestaurantStatus | None
    items: list[CartLine]
    item_count: int
    total: int               # rupees; no delivery fee or tax (D-015)
    eta_minutes: int | None
    warnings: list[str]      # e.g. a dish that became unsafe after a profile change


class PreviewOut(BaseModel):
    confirmation_id: str
    expires_at: datetime
    restaurant_id: str
    restaurant_name: str
    items: list[CartLine]
    total: int
    eta_minutes: int
    delivery_address: str
    requires_extra_confirmation: bool
    extra_confirmation_reasons: list[str]
    next_step: str           # plain instruction for the agent


class OrderEventOut(BaseModel):
    status: OrderStatus
    at: datetime


class OrderItemOut(BaseModel):
    dish_id: str
    name: str
    unit_price: int
    quantity: int


class OrderOut(BaseModel):
    order_id: uuid.UUID
    status: OrderStatus
    restaurant_id: str
    restaurant_name: str
    items: list[OrderItemOut]
    total: int
    delivery_address: str
    eta_minutes: int
    placed_at: datetime
    estimated_delivery_at: datetime  # on the simulator's clock
    can_cancel: bool
    events: list[OrderEventOut]


class ActiveOrderBrief(BaseModel):
    order_id: uuid.UUID
    restaurant_name: str
    status: OrderStatus
    placed_at: datetime


class TrackOut(OrderOut):
    # Other orders of this user still on their way, so the agent can ask which one
    # the user means when several are active
    other_active_orders: list[ActiveOrderBrief]
