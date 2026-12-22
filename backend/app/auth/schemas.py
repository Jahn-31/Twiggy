"""Request and response shapes for the auth endpoints.

Pydantic rejects anything outside these shapes with a clear 422 before our
code runs: unknown diets, unknown allergens, a budget of -5 and so on.
"""

import re
import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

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


class ProfileUpdateIn(BaseModel):
    """PATCH /api/me. Only the fields sent are changed.

    To clear the budget send null; to clear allergens send []. City and area
    must be sent together, so coordinates always match the city. Unknown keys
    are rejected, so a typo like "budget" fails loudly instead of doing nothing.
    """
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=80)
    diet: Diet | None = None
    allergens: list[Allergen] | None = None
    default_budget: int | None = Field(default=None, gt=0, le=100_000)
    city: str | None = None
    area: str | None = None
    address_text: str | None = Field(default=None, max_length=300)

    @field_validator("allergens")
    @classmethod
    def _dedupe(cls, v: list[str] | None) -> list[str] | None:
        return None if v is None else sorted(set(v))

    @model_validator(mode="after")
    def _check(self):
        sent = self.model_fields_set
        for field in ("name", "diet", "allergens", "city", "area", "address_text"):
            if field in sent and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null.")
        if ("city" in sent) != ("area" in sent):
            raise ValueError("Send city and area together.")
        return self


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


class TokenCreateIn(BaseModel):
    name: str | None = Field(default=None, max_length=40)


class TokenOut(BaseModel):
    """A token as listed. The secret itself is never shown again after creation."""
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str | None
    hint: str
    created_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None


class TokenCreatedOut(TokenOut):
    token: str  # shown once; only its hash is stored
