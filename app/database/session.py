from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool


class Base(DeclarativeBase):
    """Declarative base for all NetWatch SQLAlchemy ORM models."""


def _configure_sqlite_pragmas(dbapi_connection: Any, _connection_record: Any) -> None:
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA journal_mode=WAL;")
        cursor.execute("PRAGMA synchronous=NORMAL;")
        cursor.execute("PRAGMA foreign_keys=ON;")
        cursor.execute("PRAGMA busy_timeout=5000;")
    finally:
        cursor.close()


def create_db_engine(database_url: str = "sqlite:///data/netwatch.db") -> Engine:
    """Create a SQLAlchemy engine tuned for concurrent SQLite WAL access."""
    is_sqlite = database_url.startswith("sqlite")
    kwargs: dict[str, Any] = {"future": True}

    if is_sqlite:
        kwargs["connect_args"] = {"check_same_thread": False, "timeout": 5.0}
        if database_url.endswith(":memory:"):
            kwargs["poolclass"] = StaticPool
        else:
            raw_path = database_url.removeprefix("sqlite:///")
            if raw_path and raw_path != ":memory:":
                Path(raw_path).parent.mkdir(parents=True, exist_ok=True)

    engine = create_engine(database_url, **kwargs)
    if is_sqlite:
        event.listen(engine, "connect", _configure_sqlite_pragmas)
    return engine


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Build a session factory that keeps attributes readable after commit."""
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def _apply_sqlite_migrations(engine: Engine) -> None:
    """Apply idempotent column additions so existing v1.0/v1.1 SQLite volumes upgrade safely."""
    if engine.dialect.name != "sqlite":
        return

    with engine.begin() as conn:
        device_cols = {
            row[1] for row in conn.execute(text("PRAGMA table_info(devices)")).fetchall()
        }
        if device_cols and "last_probe_method" not in device_cols:
            conn.execute(text("ALTER TABLE devices ADD COLUMN last_probe_method VARCHAR(16)"))

        check_cols = {
            row[1] for row in conn.execute(text("PRAGMA table_info(check_results)")).fetchall()
        }
        if check_cols and "probe_method" not in check_cols:
            conn.execute(
                text(
                    "ALTER TABLE check_results "
                    "ADD COLUMN probe_method VARCHAR(16) NOT NULL DEFAULT 'icmp'"
                )
            )


def init_db(engine: Engine) -> None:
    """Create all database tables deterministically and apply idempotent migrations."""
    import app.database.models  # noqa: F401

    Base.metadata.create_all(bind=engine)
    _apply_sqlite_migrations(engine)

