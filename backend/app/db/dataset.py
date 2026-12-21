"""Read and validate the organisers' dataset (data/*.json).

Every row passes through a Pydantic model before it reaches the database,
so a bad row fails loudly here with its id, instead of half-loading.
"""

import json
from datetime import time
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.config import settings

Allergen = Literal["dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"]


def parse_hours(value: str) -> tuple[time, time]:
    """'18:00-02:00' -> (time(18, 0), time(2, 0)). Close earlier than open means past midnight."""
    try:
        start, end = value.split("-")
        return time.fromisoformat(start.strip()), time.fromisoformat(end.strip())
    except ValueError as exc:
        raise ValueError(f"open_hours must look like 'HH:MM-HH:MM', got {value!r}") from exc


class RestaurantRow(BaseModel):
    id: str = Field(pattern=r"^R\d{3}$")
    name: str
    city: str
    cuisine: str
    description: str
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    rating: float = Field(ge=0, le=5)
    open_hours: str
    is_open: bool
    price_band: int = Field(ge=1, le=4)

    @field_validator("open_hours")
    @classmethod
    def _valid_hours(cls, v: str) -> str:
        parse_hours(v)
        return v


class DishRow(BaseModel):
    id: str = Field(pattern=r"^D\d{4}$")
    restaurant_id: str = Field(pattern=r"^R\d{3}$")
    name: str
    veg_type: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool
    spice_level: int = Field(ge=0, le=5)  # data has 0 even though its README says 1-5
    allergens: list[Allergen]
    price: int = Field(gt=0)
    prep_minutes: int = Field(gt=0)
    rating: float = Field(ge=0, le=5)


class Dataset(BaseModel):
    restaurants: list[RestaurantRow]
    dishes: list[DishRow]


def load_dataset(data_dir: Path | None = None) -> Dataset:
    data_dir = data_dir or settings.data_dir
    restaurants = json.loads((data_dir / "restaurants.json").read_text(encoding="utf-8"))
    dishes = json.loads((data_dir / "dishes.json").read_text(encoding="utf-8"))
    ds = Dataset(restaurants=restaurants, dishes=dishes)

    # Cross-file check: every dish must point at a real restaurant
    restaurant_ids = {r.id for r in ds.restaurants}
    orphans = [d.id for d in ds.dishes if d.restaurant_id not in restaurant_ids]
    if orphans:
        raise ValueError(f"{len(orphans)} dishes point at unknown restaurants, e.g. {orphans[:3]}")
    return ds
