"""SQLite engine, session factory, and transaction scope helpers."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker


def _configure_sqlite_connection(dbapi_connection: Any, _connection_record: Any) -> None:
    """Apply required SQLite safety, concurrency, and foreign-key PRAGMAs."""
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys = ON")
        cursor.execute("PRAGMA journal_mode = WAL")
        cursor.execute("PRAGMA busy_timeout = 5000")
        cursor.execute("PRAGMA synchronous = NORMAL")
    finally:
        cursor.close()


def sqlite_url_for_path(db_path: Path) -> str:
    """Return a SQLAlchemy SQLite URL for a resolved filesystem path."""
    return f"sqlite+pysqlite:///{db_path.resolve().as_posix()}"


def create_sqlite_engine(db_path: Path) -> Engine:
    """Create a SQLAlchemy engine for the local SQLite database with safe PRAGMAs."""
    engine = create_engine(
        sqlite_url_for_path(db_path),
        future=True,
        connect_args={"timeout": 5.0},
    )
    event.listen(engine, "connect", _configure_sqlite_connection)
    return engine


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create a SQLAlchemy session factory bound to the given engine."""
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)


@contextmanager
def session_scope(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    """Provide a transactional database session that commits or rolls back atomically."""
    session = session_factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
