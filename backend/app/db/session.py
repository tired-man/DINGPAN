"""SQLAlchemy engine and session management for SQLite & PostgreSQL."""

from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.db.models import Base

_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None


def create_db_engine(database_url: str | None = None) -> Engine:
    url = database_url or get_settings().normalized_database_url
    connect_args: dict = {}
    engine_kwargs: dict = {"pool_pre_ping": True, "future": True}

    if url.startswith("sqlite"):
        connect_args["check_same_thread"] = False
        connect_args["timeout"] = 30
    else:
        engine_kwargs["pool_size"] = 5
        engine_kwargs["max_overflow"] = 10

    engine = create_engine(url, connect_args=connect_args, **engine_kwargs)

    if url.startswith("sqlite"):
        @event.listens_for(engine, "connect")
        def _set_sqlite_pragma(dbapi_connection, _connection_record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA journal_mode=WAL;")
            cursor.execute("PRAGMA synchronous=NORMAL;")
            cursor.execute("PRAGMA temp_store=MEMORY;")
            cursor.execute("PRAGMA cache_size=-32000;")
            cursor.execute("PRAGMA mmap_size=134217728;")
            cursor.execute("PRAGMA foreign_keys=ON;")
            cursor.close()
    elif url.startswith("postgresql"):
        @event.listens_for(engine, "connect")
        def _set_pg_timezone(dbapi_connection, _connection_record):
            cursor = dbapi_connection.cursor()
            cursor.execute("SET TIME ZONE 'Asia/Shanghai';")
            cursor.close()

    return engine


def get_engine() -> Engine:
    global _engine
    if _engine is None:
        _engine = create_db_engine()
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    global _session_factory
    if _session_factory is None:
        _session_factory = sessionmaker(
            bind=get_engine(),
            autocommit=False,
            autoflush=False,
            expire_on_commit=False,
        )
    return _session_factory


def reset_db_engine(database_url: str | None = None) -> Engine:
    """Re-initialize engine/session factory (primarily for tests or DB switching)."""
    global _engine, _session_factory
    if _engine is not None:
        _engine.dispose()
    _engine = create_db_engine(database_url)
    _session_factory = sessionmaker(
        bind=_engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    return _engine


def init_db(engine: Engine | None = None) -> None:
    target = engine or get_engine()
    Base.metadata.create_all(bind=target)


def get_db() -> Generator[Session, None, None]:
    db = get_session_factory()()
    try:
        yield db
    finally:
        db.close()


def check_db_connection() -> tuple[bool, str]:
    try:
        with get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
        return True, "ok"
    except Exception as exc:  # pragma: no cover - defensive
        return False, str(exc)
