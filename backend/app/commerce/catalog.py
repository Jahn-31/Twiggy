"""search_restaurants and get_menu.

The user's diet and allergens are always applied; a caller can add filters
but can't switch those off. Restaurants with no dish that is safe for the user
don't appear at all, and closed restaurants are left out unless asked for.
"""

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.auth.locations import CITIES, normalise_city
from app.commerce import geo
from app.commerce.hours import RestaurantStatus, hours_label, restaurant_status
from app.commerce.schemas import (AppliedFilters, DishBrief, Menu, MenuDish, RestaurantResult,
                                  SearchResult)
from app.db.models import Dish, Restaurant, User, VegType
from app.errors import AppError
from app.guardrails.rules import dish_violations

TOP_DISHES = 3
DEFAULT_LIMIT = 10
MAX_LIMIT = 20


def _brief(d: Dish) -> DishBrief:
    return DishBrief(dish_id=d.id, name=d.name, price=d.price, veg_type=d.veg_type,
                     spice_level=d.spice_level, rating=d.rating)


def _dish_matches(d: Dish, f: AppliedFilters, query: str | None) -> bool:
    if f.max_price is not None and d.price > f.max_price:
        return False
    if f.min_spice is not None and d.spice_level < f.min_spice:
        return False
    if f.max_spice is not None and d.spice_level > f.max_spice:
        return False
    if f.veg_only and d.veg_type is not VegType.VEG:
        return False
    if query and query not in d.name.lower():
        return False
    return True


def search_restaurants(
    db: Session, user: User, now: datetime, *,
    city: str | None = None, cuisine: str | None = None, query: str | None = None,
    max_price: int | None = None, min_rating: float | None = None,
    max_eta_minutes: int | None = None, min_spice: int | None = None, max_spice: int | None = None,
    veg_only: bool = False, include_closed: bool = False, limit: int = DEFAULT_LIMIT,
) -> SearchResult:
    if city is None:
        city_name = user.city
    else:
        city_name = normalise_city(city)
        if city_name is None:
            raise AppError("UNKNOWN_CITY", f"Unknown city '{city}'. Supported: {', '.join(CITIES)}.")
    q = query.strip().lower() if query and query.strip() else None
    filters = AppliedFilters(
        city=city_name, diet=user.diet.value, allergens_excluded=sorted(user.allergens),
        cuisine=cuisine.strip() if cuisine else None, query=q, max_price=max_price,
        min_rating=min_rating, max_eta_minutes=max_eta_minutes, min_spice=min_spice,
        max_spice=max_spice, veg_only=veg_only, include_closed=include_closed,
    )

    stmt = select(Restaurant).where(Restaurant.city == city_name).options(selectinload(Restaurant.dishes))
    if filters.cuisine:
        stmt = stmt.where(Restaurant.cuisine.ilike(filters.cuisine))
    if min_rating is not None:
        stmt = stmt.where(Restaurant.rating >= min_rating)

    results = []
    for r in db.scalars(stmt):
        status = restaurant_status(r, now)
        if status is RestaurantStatus.CLOSED and not include_closed:
            continue
        # A query matching the restaurant's name or cuisine keeps all its dishes in play;
        # otherwise it has to match dish names.
        dish_query = None if q and (q in r.name.lower() or q in r.cuisine.lower()) else q
        dishes = [d for d in r.dishes
                  if not dish_violations(user, d) and _dish_matches(d, filters, dish_query)]
        km = geo.distance_km(r.lat, r.lng, user.lat, user.lng)
        if max_eta_minutes is not None:  # keep only dishes that arrive in time
            dishes = [d for d in dishes if geo.eta_minutes(d.prep_minutes, km) <= max_eta_minutes]
        if not dishes:
            continue
        eta = geo.eta_minutes(geo.typical_prep_minutes([d.prep_minutes for d in dishes]), km)
        top = sorted(dishes, key=lambda d: (-d.rating, d.price))[:TOP_DISHES]
        results.append(RestaurantResult(
            restaurant_id=r.id, name=r.name, cuisine=r.cuisine, city=r.city, rating=r.rating,
            price_band=r.price_band, hours=hours_label(r), open_now=status is RestaurantStatus.OPEN,
            status=status, distance_km=round(km, 1), eta_minutes=eta,
            matching_dishes=len(dishes), top_dishes=[_brief(d) for d in top],
        ))

    # Open now first (D-001), then better rated, then faster
    results.sort(key=lambda x: (not x.open_now, -x.rating, x.eta_minutes))
    limit = max(1, min(limit, MAX_LIMIT))
    return SearchResult(restaurants=results[:limit], filters=filters)


def get_restaurant(db: Session, restaurant_id: str) -> Restaurant:
    r = db.get(Restaurant, restaurant_id.strip().upper())
    if r is None:
        raise AppError("RESTAURANT_NOT_FOUND", f"No restaurant with id '{restaurant_id}'.")
    return r


def get_menu(db: Session, user: User, restaurant_id: str, now: datetime) -> Menu:
    """Every dish, each marked safe or not with the reason, so the agent can explain
    why a dish isn't possible and suggest another. Safe dishes come first."""
    r = get_restaurant(db, restaurant_id)
    status = restaurant_status(r, now)
    km = geo.distance_km(r.lat, r.lng, user.lat, user.lng)
    dishes = []
    for d in sorted(r.dishes, key=lambda d: d.id):
        violations = dish_violations(user, d)
        dishes.append(MenuDish(
            **_brief(d).model_dump(), allergens=sorted(d.allergens), jain_friendly=d.jain_friendly,
            prep_minutes=d.prep_minutes, eta_minutes=geo.eta_minutes(d.prep_minutes, km),
            safe_for_you=not violations, blocked_reasons=[v.message for v in violations],
        ))
    dishes.sort(key=lambda m: not m.safe_for_you)  # stable: keeps id order within each group
    return Menu(
        restaurant_id=r.id, name=r.name, cuisine=r.cuisine, city=r.city, rating=r.rating,
        hours=hours_label(r), open_now=status is RestaurantStatus.OPEN, status=status,
        delivers_to_you=r.city == user.city, distance_km=round(km, 1), dishes=dishes,
    )
