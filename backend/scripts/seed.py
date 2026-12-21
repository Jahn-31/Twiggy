"""Load the dataset into the database.

Usage (from backend/):  uv run python -m scripts.seed

Idempotent: rows are upserted by id, so running it twice changes nothing and
never creates duplicates. Ends with checks that the expected counts arrived.
"""

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.db.dataset import Dataset, load_dataset, parse_hours
from app.db.models import Dish, Restaurant
from app.db.session import get_session

EXPECTED = {"restaurants": 120, "dishes": 3000}


def _upsert(session: Session, model, rows: list[dict]) -> None:
    stmt = insert(model).values(rows)
    update_cols = {c: stmt.excluded[c] for c in rows[0] if c != "id"}
    session.execute(stmt.on_conflict_do_update(index_elements=["id"], set_=update_cols))


def seed(session: Session, ds: Dataset) -> dict:
    restaurant_rows = []
    for r in ds.restaurants:
        open_time, close_time = parse_hours(r.open_hours)
        row = r.model_dump(exclude={"open_hours"})
        restaurant_rows.append({**row, "open_time": open_time, "close_time": close_time})
    _upsert(session, Restaurant, restaurant_rows)

    dish_rows = [d.model_dump() for d in ds.dishes]
    for i in range(0, len(dish_rows), 500):  # batches keep each statement a sensible size
        _upsert(session, Dish, dish_rows[i : i + 500])
    session.commit()

    return {
        "restaurants": session.scalar(select(func.count()).select_from(Restaurant)),
        "dishes": session.scalar(select(func.count()).select_from(Dish)),
        "closed": session.scalar(select(func.count()).where(Restaurant.is_open.is_(False))),
    }


def main() -> None:
    ds = load_dataset()
    print(f"Validated dataset: {len(ds.restaurants)} restaurants, {len(ds.dishes)} dishes")
    with get_session() as session:
        counts = seed(session, ds)
    print(f"In database: {counts}")
    for table, expected in EXPECTED.items():
        if counts[table] != expected:
            raise SystemExit(f"FAILED: expected {expected} {table}, found {counts[table]}")
    print("Seed OK")


if __name__ == "__main__":
    main()
