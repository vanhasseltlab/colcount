"""Database engine, sessions and migrations (build plan 2.1).

One SQLite file in the data root, WAL mode, foreign keys on. The schema is
created and upgraded only through Alembic (``colcount/data/migrations``), so
a lab PC with an older database is upgraded in place by ``upgrade()``.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

DB_FILENAME = "colcount.sqlite"
MIGRATIONS = Path(__file__).resolve().parent / "migrations"


def db_url(path: Path) -> str:
    return f"sqlite:///{path.as_posix()}"


def make_engine(path: Path) -> Engine:
    engine = create_engine(db_url(path))

    @event.listens_for(engine, "connect")
    def _pragmas(dbapi_conn: Any, _record: Any) -> None:
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.close()

    return engine


def alembic_config(path: Path) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    cfg.set_main_option("sqlalchemy.url", db_url(path))
    return cfg


def upgrade(path: Path, revision: str = "head") -> None:
    """Create the database if needed and migrate it to ``revision``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    command.upgrade(alembic_config(path), revision)


class Database:
    """Engine + session factory for one SQLite file, upgraded to the latest schema."""

    def __init__(self, path: Path, migrate: bool = True) -> None:
        self.path = path
        if migrate:
            upgrade(path)
        self.engine = make_engine(path)
        self._factory = sessionmaker(self.engine, expire_on_commit=False)

    @contextmanager
    def session(self) -> Iterator[Session]:
        """A session that commits on success and rolls back on error."""
        s = self._factory()
        try:
            yield s
            s.commit()
        except BaseException:
            s.rollback()
            raise
        finally:
            s.close()

    def dispose(self) -> None:
        self.engine.dispose()
