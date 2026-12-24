"""Twiggy Commerce REST API. Thin: every rule lives in the services, which the
MCP tools call too, so REST and MCP can never disagree."""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.auth.current_user import get_current_user
from app.commerce import cart as cart_svc
from app.commerce import catalog, orders, tracking, usual
from app.commerce.schemas import CartView, Menu, OrderOut, PreviewOut, SearchResult, TrackOut
from app.db.models import User
from app.db.session import get_db

router = APIRouter(prefix="/api", tags=["commerce"])


def _now() -> datetime:
    return datetime.now(timezone.utc)


class AddToCartIn(BaseModel):
    dish_id: str
    quantity: int = 1
    replace_cart: bool = False


class UpdateCartItemIn(BaseModel):
    quantity: int = Field(ge=0)


class PlaceOrderIn(BaseModel):
    confirmation_id: str
    confirmed_total: int | None = None


@router.get("/restaurants", response_model=SearchResult)
def search_restaurants(
    city: str | None = None, cuisine: str | None = None, query: str | None = None,
    max_price: int | None = Query(None, gt=0), min_rating: float | None = Query(None, ge=0, le=5),
    max_eta_minutes: int | None = Query(None, gt=0), min_spice: int | None = Query(None, ge=0, le=5),
    max_spice: int | None = Query(None, ge=0, le=5), veg_only: bool = False,
    include_closed: bool = False, limit: int = Query(catalog.DEFAULT_LIMIT, ge=1, le=catalog.MAX_LIMIT),
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    return catalog.search_restaurants(
        db, user, _now(), city=city, cuisine=cuisine, query=query, max_price=max_price,
        min_rating=min_rating, max_eta_minutes=max_eta_minutes, min_spice=min_spice,
        max_spice=max_spice, veg_only=veg_only, include_closed=include_closed, limit=limit)


@router.get("/restaurants/{restaurant_id}/menu", response_model=Menu)
def get_menu(restaurant_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return catalog.get_menu(db, user, restaurant_id, _now())


@router.get("/cart", response_model=CartView)
def view_cart(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return cart_svc.view_cart(db, user, _now())


@router.post("/cart/items", response_model=CartView)
def add_to_cart(body: AddToCartIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return cart_svc.add_to_cart(db, user, body.dish_id, _now(), body.quantity, body.replace_cart)


@router.patch("/cart/items/{dish_id}", response_model=CartView)
def update_cart_item(dish_id: str, body: UpdateCartItemIn, user: User = Depends(get_current_user),
                     db: Session = Depends(get_db)):
    return cart_svc.update_cart_item(db, user, dish_id, body.quantity, _now())


@router.delete("/cart", response_model=CartView)
def clear_cart(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return cart_svc.clear_cart(db, user, _now())


@router.post("/orders/preview", response_model=PreviewOut)
def preview_order(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return orders.preview_order(db, user, _now())


@router.post("/orders", response_model=OrderOut, status_code=201)
def place_order(body: PlaceOrderIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return orders.place_order(db, user, body.confirmation_id, _now(), body.confirmed_total)


@router.get("/orders", response_model=list[OrderOut])
def list_orders(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return orders.list_orders(db, user, _now())


@router.get("/orders/usual", response_model=usual.UsualOut)
def your_usual(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """G2: the most-ordered restaurant and its last dishes, re-checked for today. null if none."""
    return {"usual": usual.find_usual(db, user, _now())}


@router.get("/orders/latest", response_model=TrackOut)
def track_latest_order(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return orders.track_order(db, user, None, _now())


@router.get("/orders/{order_id}", response_model=TrackOut)
def track_order(order_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return orders.track_order(db, user, order_id, _now())


@router.get("/orders/{order_id}/stream", response_class=StreamingResponse)
def stream_order(order_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """G3: Server-Sent Events with the order now and on every status change, then `end`."""
    order = orders._get_order(db, user, order_id)   # unknown or not yours: 404 before streaming
    return StreamingResponse(tracking.order_events(user.id, order.id), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/orders/{order_id}/cancel", response_model=OrderOut)
def cancel_order(order_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return orders.cancel_order(db, user, order_id, _now())
