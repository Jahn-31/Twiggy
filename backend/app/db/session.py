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
    return create_engine(
        settings.database_url,
        # Neon closes idle connections: check before reuse instead of failing mid-request
        pool_pre_ping=True,
        pool_recycle=300,
        # Serverless: many small instances, each needs only a few connections.
        # Neon's pooler (PgBouncer) multiplexes them onto the database.
        pool_size=2,
        max_overflow=3,
        # PgBouncer in transaction mode cannot keep server-side prepared statements
        # between transactions. Turn them off; harmless on a direct connection too.
        connect_args={"prepare_threshold": None},
    )


def get_session() -> Session:
    return sessionmaker(bind=get_engine(), expire_on_commit=False)()


def get_db() -> Iterator[Session]:
    """FastAPI dependency: one session per request, always closed afterwards."""
    session = get_session()
    try:
        yield session
    finally:
        session.close()
