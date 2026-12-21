"""Database tests: seed + constraints. Skipped automatically until DATABASE_URL is set.

Run against the Neon *dev* branch, never the live one.
"""

import uuid

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError, DataError

from app.config import settings

pytestmark = pytest.mark.skipif(not settings.database_url, reason="DATABASE_URL not set")


@pytest.fixture(scope="module")
def session():
    from app.db.dataset import load_dataset
    from app.db.session import get_session
    from scripts.seed import seed

    s = get_session()
    seed(s, load_dataset())
    yield s
    s.close()


def test_seed_counts(session):
    from app.db.models import Dish, Restaurant
    from sqlalchemy import func
    assert session.scalar(select(func.count()).select_from(Restaurant)) == 120
    assert session.scalar(select(func.count()).select_from(Dish)) == 3000


def test_seed_is_idempotent(session):
    from app.db.dataset import load_dataset
    from scripts.seed import seed
    counts = seed(session, load_dataset())  # second run
    assert counts["restaurants"] == 120 and counts["dishes"] == 3000


def test_past_midnight_hours_stored_as_two_times(session):
    from app.db.models import Restaurant
    r = session.get(Restaurant, "R010")
    assert r.close_time < r.open_time


def test_database_rejects_unknown_diet(session):
    with pytest.raises(DataError):
        session.execute(text(
            "INSERT INTO users (id, email, diet, allergens, city, lat, lng, name, address_text, is_eval_user)"
            " VALUES (:id, :email, 'vegan', '{}', 'Pune', 18.5, 73.8, '', '', true)"
        ), {"id": uuid.uuid4(), "email": f"t-{uuid.uuid4()}@test"})
    session.rollback()


def test_database_rejects_zero_quantity(session):
    from app.db.models import Cart, CartItem, Diet, User
    user = User(email=f"t-{uuid.uuid4()}@test", diet=Diet.VEG, allergens=[], city="Pune",
                lat=18.5, lng=73.8, is_eval_user=True)
    session.add(user)
    session.flush()
    cart = Cart(user_id=user.id, restaurant_id="R001")
    session.add(cart)
    session.flush()
    session.add(CartItem(cart_id=cart.id, dish_id="D0001", quantity=0))
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()
