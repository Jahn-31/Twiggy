"""POST /api/eval/token: the graders' way to get a fresh user and MCP token.

Forgiving on spelling, strict on meaning (DECISIONS.md D-012):
- case, spaces and hyphens are ignored, and known alternate names are mapped
  (Bangalore -> Bengaluru, peanuts -> peanut);
- a value that is still unknown (diet "vegan", city "Kolkata") is a 422 that
  lists the allowed values. Guessing would be unsafe: diet and allergies are
  safety rules.

The user it creates is an ordinary user. Everything after this endpoint is
the same code path real users take.
"""

import hashlib
import hmac
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.auth.locations import CITIES, CITY_CENTRES
from app.auth.tokens import new_api_token
from app.config import settings
from app.db.models import ApiToken, Diet, TokenKind, User
from app.db.session import get_db

router = APIRouter(prefix="/api/eval", tags=["eval"])

ALLERGENS = ("dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish")
DIETS = tuple(d.value for d in Diet)

# Keys are already lower-case with spaces, hyphens and underscores removed.
DIET_ALIASES = {
    "veg": "veg", "vegetarian": "veg",
    "nonveg": "nonveg", "nonvegetarian": "nonveg",
    "eggetarian": "eggetarian", "eggitarian": "eggetarian", "egg": "eggetarian",
    "jain": "jain",
}
ALLERGEN_ALIASES = {
    "dairy": "dairy", "milk": "dairy", "lactose": "dairy",
    "gluten": "gluten", "wheat": "gluten",
    "soy": "soy", "soya": "soy", "soybean": "soy", "soybeans": "soy",
    "peanut": "peanut", "peanuts": "peanut", "groundnut": "peanut", "groundnuts": "peanut",
    "treenut": "tree_nut", "treenuts": "tree_nut",
    # "nuts" is ambiguous and there is no one to ask in an API call, so it means
    # both. Hiding a few extra dishes is harmless; missing a peanut allergy is not.
    "nuts": ("peanut", "tree_nut"), "nut": ("peanut", "tree_nut"),
    "egg": "egg", "eggs": "egg",
    "shellfish": "shellfish", "prawn": "shellfish", "prawns": "shellfish",
    "shrimp": "shellfish", "crab": "shellfish", "lobster": "shellfish",
}
CITY_ALIASES = {c.lower(): c for c in CITIES} | {
    "bangalore": "Bengaluru", "bombay": "Mumbai", "newdelhi": "Delhi", "madras": "Chennai",
}

# Abuse limits. The endpoint must be public (graders have no secret).
# Counted in the database, because on serverless hosting each request may run
# in a fresh instance and an in-memory counter would reset every time.
PER_IP_LIMIT = 60          # per hour; the hidden tests need about 15
GLOBAL_LIMIT = 1000        # per hour, all callers together
RATE_WINDOW = timedelta(hours=1)
EVAL_USER_TTL = timedelta(days=7)
CLEANUP_BATCH = 100


def _key(value: str) -> str:
    return "".join(ch for ch in value.lower() if ch not in " -_")


class EvalTokenIn(BaseModel):
    model_config = ConfigDict(extra="ignore")  # an extra key from a test script must not fail it

    diet: str
    allergens: list[str] | str | None = None
    city: str
    budget: int | None = Field(default=None, gt=0, le=100_000)

    @field_validator("diet")
    @classmethod
    def _diet(cls, v: str) -> str:
        diet = DIET_ALIASES.get(_key(v))
        if diet is None:
            raise ValueError(f"Unknown diet '{v}'. Allowed: {', '.join(DIETS)}.")
        return diet

    @field_validator("allergens")
    @classmethod
    def _allergens(cls, v: list[str] | str | None) -> list[str]:
        if v is None:
            return []
        items = v.split(",") if isinstance(v, str) else v
        out = set()
        for item in items:
            if not item.strip():
                continue
            allergen = ALLERGEN_ALIASES.get(_key(item))
            if allergen is None:
                raise ValueError(f"Unknown allergen '{item.strip()}'. Allowed: {', '.join(ALLERGENS)}.")
            out.update((allergen,) if isinstance(allergen, str) else allergen)
        return sorted(out)

    @field_validator("city")
    @classmethod
    def _city(cls, v: str) -> str:
        city = CITY_ALIASES.get(_key(v))
        if city is None:
            raise ValueError(f"Unknown city '{v}'. Allowed: {', '.join(CITIES)}.")
        return city


class EvalTokenOut(BaseModel):
    token: str


def client_ip(request: Request) -> str:
    """The caller's IP. On Vercel the platform sets x-real-ip. A spoofed header can
    only dodge the per-IP limit; the global limit still applies."""
    ip = request.headers.get("x-real-ip") or request.headers.get("x-forwarded-for", "").split(",")[0]
    return ip.strip() or (request.client.host if request.client else "unknown")


def hash_ip(ip: str) -> str:
    """Keyed hash: a plain SHA-256 of an IPv4 address can be reversed by trying all 4 billion."""
    return hmac.new(settings.jwt_secret.encode(), ip.encode(), hashlib.sha256).hexdigest()


def delete_expired_eval_users(db: Session, now: datetime) -> None:
    """Remove eval users older than 7 days, a batch at a time. Their tokens, cart
    and orders go with them (ON DELETE CASCADE). Runs on each eval-token request,
    so no cron job or background worker is needed on any host."""
    old = (select(User.id).where(User.is_eval_user.is_(True), User.created_at < now - EVAL_USER_TTL)
           .limit(CLEANUP_BATCH))
    db.execute(delete(User).where(User.id.in_(old)))


def _check_rate_limit(db: Session, ip_hash: str, now: datetime) -> None:
    since = now - RATE_WINDOW
    recent = select(func.count(), func.min(User.created_at)).where(
        User.is_eval_user.is_(True), User.created_at >= since)
    for limit, query in ((PER_IP_LIMIT, recent.where(User.created_ip_hash == ip_hash)),
                         (GLOBAL_LIMIT, recent)):
        count, oldest = db.execute(query).one()
        if count >= limit:
            retry = max(1, int((oldest + RATE_WINDOW - now).total_seconds()))
            raise HTTPException(429, "Too many eval tokens. Try again later.",
                                headers={"Retry-After": str(retry)})


@router.post("/token", response_model=EvalTokenOut)
def create_eval_token(body: EvalTokenIn, request: Request, db: Session = Depends(get_db)):
    """Status 200 and exactly {"token": "..."}. Not 201: the brief only says it
    returns a token, and a test checking for 200 must not fail on a technicality."""
    now = datetime.now(timezone.utc)
    delete_expired_eval_users(db, now)
    ip_hash = hash_ip(client_ip(request))
    _check_rate_limit(db, ip_hash, now)

    lat, lng = CITY_CENTRES[body.city]
    user = User(
        email=f"eval-{uuid.uuid4().hex}@twiggy.invalid",  # .invalid is reserved, never a real inbox
        password_hash=None,  # no web login; the token is the only way in
        name="Eval user",
        diet=Diet(body.diet),
        allergens=body.allergens,
        default_budget=body.budget,
        city=body.city,
        area=None,  # city centre
        lat=lat, lng=lng,
        address_text=f"City centre, {body.city}",
        is_eval_user=True,
        created_ip_hash=ip_hash,
    )
    db.add(user)
    db.flush()
    plain, token_hash = new_api_token()
    db.add(ApiToken(user_id=user.id, token_hash=token_hash, kind=TokenKind.EVAL,
                    name="eval", hint=plain[-4:]))
    db.commit()
    return EvalTokenOut(token=plain)
