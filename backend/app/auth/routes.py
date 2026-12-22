"""Sign up, log in, log out, and who-am-I for the Genie web app."""

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.current_user import get_current_user
from app.auth.locations import AREAS, CITIES, Area, find_area
from app.auth.passwords import hash_password, verify_password
from app.auth.schemas import AreaOut, CityOut, LoginIn, ProfileUpdateIn, SignupIn, UserOut
from app.auth.sessions import COOKIE_NAME, create_session_token
from app.config import settings
from app.db.models import User
from app.db.session import get_db
from app.errors import AppError
from app.guardrails.rules import loosening_changes

router = APIRouter(prefix="/api", tags=["auth"])

# Same message for "no such email" and "wrong password", so the login form
# can't be used to find out which emails are registered.
BAD_LOGIN = "Invalid email or password."


def _set_session_cookie(response: Response, user: User) -> None:
    response.set_cookie(
        COOKIE_NAME,
        create_session_token(user.id),
        max_age=settings.session_ttl_hours * 3600,
        httponly=True,     # page JavaScript can't read it, so XSS can't steal it
        secure=settings.cookie_secure,
        samesite="lax",    # not sent on cross-site POSTs, which blocks basic CSRF
        path="/",
    )


def _resolve_area(city: str, area_name: str) -> Area:
    """The Area for a city + area name, or a 422 that lists the valid choices."""
    if city not in AREAS:
        raise HTTPException(422, f"Unknown city. Choose one of: {', '.join(CITIES)}.")
    area = find_area(city, area_name)
    if area is None:
        names = ", ".join(a.name for a in AREAS[city])
        raise HTTPException(422, f"Unknown area for {city}. Choose one of: {names}.")
    return area


@router.get("/locations", response_model=list[CityOut])
def list_locations():
    """Cities and areas for the signup and profile dropdowns."""
    return [CityOut(city=c, areas=[AreaOut(**a.__dict__) for a in AREAS[c]]) for c in CITIES]


@router.post("/auth/signup", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def signup(body: SignupIn, response: Response, db: Session = Depends(get_db)):
    area = _resolve_area(body.city, body.area)

    user = User(
        email=body.email,
        password_hash=hash_password(body.password),
        name=body.name.strip(),
        diet=body.diet,
        allergens=body.allergens,
        default_budget=body.default_budget,
        city=body.city,
        area=area.name,
        lat=area.lat,
        lng=area.lng,
        address_text=body.address_text.strip(),
        is_eval_user=False,
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError:  # unique email; checking first would race with a parallel signup
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with this email already exists.")

    _set_session_cookie(response, user)
    return user


@router.post("/auth/login", response_model=UserOut)
def login(body: LoginIn, response: Response, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.email == body.email))
    if user is None or not verify_password(body.password, user.password_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, BAD_LOGIN)
    _set_session_cookie(response, user)
    return user


@router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(response: Response):
    response.delete_cookie(COOKIE_NAME, path="/", secure=settings.cookie_secure, httponly=True, samesite="lax")


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)):
    return user


@router.patch("/me", response_model=UserOut)
def update_profile(body: ProfileUpdateIn, request: Request, user: User = Depends(get_current_user),
                   db: Session = Depends(get_db)):
    """Change profile fields. Works with the browser session or an MCP token, so the
    agent can save a preference ("remember I'm allergic to peanuts").

    Changing diet or allergens with items already in the cart is safe: the guardrails
    check the cart again at preview and at place-order time, not only when adding.

    With an API token the safety rules can only be tightened (add an allergen, stricter
    diet). Loosening them needs the browser session, so a prompt injection or a
    misunderstood message can't switch safety off through the agent.
    """
    sent = body.model_fields_set
    if request.headers.get("authorization"):
        loosening = loosening_changes(user, body.diet if "diet" in sent else None,
                                      body.allergens if "allergens" in sent else None)
        if loosening:
            raise AppError("SAFETY_CHANGE_NEEDS_BROWSER",
                           f"Can't {' and '.join(loosening)} with an API token.")
    if "city" in sent:
        area = _resolve_area(body.city, body.area)
        user.city, user.area, user.lat, user.lng = body.city, area.name, area.lat, area.lng
    if "name" in sent:
        user.name = body.name.strip()
    if "diet" in sent:
        user.diet = body.diet
    if "allergens" in sent:
        user.allergens = body.allergens
    if "default_budget" in sent:
        user.default_budget = body.default_budget
    if "address_text" in sent:
        user.address_text = body.address_text.strip()
    db.commit()
    return user
