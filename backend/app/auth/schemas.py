"""Request and response shapes for the auth endpoints.

Pydantic rejects anything outside these shapes with a clear 422 before our
code runs: unknown diets, unknown allergens, a budget of -5 and so on.
"""

import re
import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.auth.passwords import MIN_PASSWORD_LENGTH
from app.db.models import Diet

Allergen = Literal["dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"]

# Deliberately simple: one @, something on each side, a dot in the domain.
# Full RFC email validation is not worth a dependency for a demo app.
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _clean_email(value: str) -> str:
    value = value.strip().lower()
    if not _EMAIL_RE.match(value):
        raise ValueError("Enter a valid email address.")
    return value


class SignupIn(BaseModel):
    email: str
    password: str = Field(min_length=MIN_PASSWORD_LENGTH, max_length=128)
    name: str = Field(default="", max_length=80)
    diet: Diet
    allergens: list[Allergen] = []
    default_budget: int | None = Field(default=None, gt=0, le=100_000)
    city: str
    area: str
    address_text: str = Field(default="", max_length=300)

    _email = field_validator("email")(_clean_email)

    @field_validator("allergens")
    @classmethod
    def _dedupe(cls, v: list[str]) -> list[str]:
        return sorted(set(v))


class LoginIn(BaseModel):
    email: str
    password: str

    _email = field_validator("email")(_clean_email)


class UserOut(BaseModel):
    """What the API shows about a user. Never includes the password hash."""
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    name: str
    diet: Diet
    allergens: list[str]
    default_budget: int | None
    city: str
    area: str | None
    address_text: str


class AreaOut(BaseModel):
    name: str
    lat: float
    lng: float


class CityOut(BaseModel):
    city: str
    areas: list[AreaOut]
