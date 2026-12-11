"""Database engine, session factory, and FastAPI dependency."""

from collections.abc import Generator
from functools import lru_cache

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.core.logging_config import get_logger

logger = get_logger(__name__)


def build_engine(database_url: str | None = None) -> Engine:
    """Create a SQLAlchemy engine configured for PostgreSQL (or SQLite in tests)."""
    url = database_url or get_settings().DATABASE_URL
    assert url is not None

    if url.startswith("sqlite"):
        engine = create_engine(
            url,
            connect_args={"check_same_thread": False},
            future=True,
        )

        @event.listens_for(engine, "connect")
        def _enable_sqlite_fks(dbapi_connection, _connection_record) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        return engine

    return create_engine(
        url,
        pool_pre_ping=False,
        pool_recycle=300,
        pool_size=10,
        max_overflow=20,
        future=True,
    )


@lru_cache
def get_engine() -> Engine:
    """Lazily create and cache the application SQLAlchemy engine."""
    return build_engine()


@lru_cache
def get_session_factory() -> sessionmaker[Session]:
    """Lazily create and cache the sessionmaker bound to the application engine."""
    return sessionmaker(
        bind=get_engine(),
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
        class_=Session,
    )


def get_db() -> Generator[Session, None, None]:
    """Yield a database session and ensure safe rollback on unhandled errors."""
    db = get_session_factory()()
    try:
        yield db
    except Exception:
        db.rollback()
        logger.exception("Database session rolled back due to an unhandled exception")
        raise
    finally:
        db.close()
