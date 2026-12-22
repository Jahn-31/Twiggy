"""Database engine and sessions.

The engine is created lazily so code that never touches the database
(dataset validation, unit tests) runs without DATABASE_URL.
"""

from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import settings


@lru_cache
def get_engine() -> Engine:
    if not settings.database_url:
        raise RuntimeError("DATABASE_URL is not set. Copy backend/.env.example to backend/.env and fill it in.")
    # pool_pre_ping: Neon closes idle connections; check before reuse instead of failing mid-request
    return create_engine(settings.database_url, pool_pre_ping=True)


def get_session() -> Session:
    return sessionmaker(bind=get_engine(), expire_on_commit=False)()


def get_db() -> Iterator[Session]:
    """FastAPI dependency: one session per request, always closed afterwards."""
    session = get_session()
    try:
        yield session
    finally:
        session.close()
