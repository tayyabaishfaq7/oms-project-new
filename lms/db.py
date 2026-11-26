"""Database engine, session factory and declarative base (PostgreSQL in production, SQLite in tests)."""
from collections.abc import Iterator

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from lms.config import settings


class Base(DeclarativeBase):
    """Base class for every ORM model."""


# One session factory for the whole app; bound to an engine by configure().
SessionLocal = sessionmaker(autoflush=False, expire_on_commit=False)
engine: Engine


def configure(url: str) -> Engine:
    """Create the engine for a URL and bind the session factory to it (tests call this with SQLite)."""
    global engine
    kwargs: dict = {"future": True}
    if url.startswith("sqlite"):
        # SQLite: allow threads and wait for locks so concurrent tests behave.
        kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
    engine = create_engine(url, **kwargs)
    if url.startswith("sqlite"):
        @event.listens_for(engine, "connect")
        def _fk_on(dbapi_conn, _record):  # enforce foreign keys like PostgreSQL does
            dbapi_conn.execute("PRAGMA foreign_keys=ON")
    SessionLocal.configure(bind=engine)
    return engine


def get_db() -> Iterator[Session]:
    """FastAPI dependency: one session per request, always closed."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


configure(settings.database_url)
