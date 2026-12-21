"""SQLite engine, connection pragmas and migrations.

- WAL journal: readers never block the transcript writer; crash-safe.
- ``foreign_keys=ON`` per connection: deleting a meeting cascades to its data.
- The database file is created 0600 inside the 0700 data directory.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config as AlembicConfig
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

MIGRATIONS = Path(__file__).with_name("migrations")
DB_FILENAME = "stenivo.db"


def _set_pragmas(dbapi_connection: Any, _record: Any) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.execute("PRAGMA busy_timeout=5000")
    cursor.close()


def sync_engine(path: Path) -> Engine:
    engine = create_engine(f"sqlite:///{path}")
    event.listen(engine, "connect", _set_pragmas)
    return engine


def alembic_config(path: Path) -> AlembicConfig:
    cfg = AlembicConfig()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{path}")
    return cfg


def upgrade(path: Path, revision: str = "head") -> None:
    _touch_private(path)
    engine = sync_engine(path)
    try:
        with engine.begin() as connection:
            cfg = alembic_config(path)
            cfg.attributes["connection"] = connection
            command.upgrade(cfg, revision)
    finally:
        engine.dispose()


def downgrade(path: Path, revision: str) -> None:
    engine = sync_engine(path)
    try:
        with engine.begin() as connection:
            cfg = alembic_config(path)
            cfg.attributes["connection"] = connection
            command.downgrade(cfg, revision)
    finally:
        engine.dispose()


def _touch_private(path: Path) -> None:
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_CREAT | os.O_WRONLY, 0o600)
        os.close(fd)
    os.chmod(path, 0o600)


class Database:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.engine: AsyncEngine = create_async_engine(f"sqlite+aiosqlite:///{path}")
        event.listen(self.engine.sync_engine, "connect", _set_pragmas)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)

    @classmethod
    async def open(cls, data_dir: Path) -> Database:
        """Migrate to the latest schema, then open the async engine."""
        path = data_dir / DB_FILENAME
        await asyncio.to_thread(upgrade, path)
        return cls(path)

    @asynccontextmanager
    async def session(self) -> AsyncGenerator[AsyncSession]:
        async with self.sessions() as session:
            yield session

    async def close(self) -> None:
        await self.engine.dispose()


class ReadOnlyDatabaseError(Exception):
    """The database can't be read by another process (M21)."""


class NoDatabaseError(ReadOnlyDatabaseError):
    pass


class OutdatedDatabaseError(ReadOnlyDatabaseError):
    """Its schema isn't this code's: the app hasn't migrated it yet, or is newer."""


def _set_readonly_pragmas(dbapi_connection: Any, _record: Any) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA query_only=ON")
    cursor.execute("PRAGMA busy_timeout=5000")
    cursor.close()


def schema_head() -> str:
    head = ScriptDirectory(str(MIGRATIONS)).get_current_head()
    if head is None:  # pragma: no cover - the migrations folder always has a head
        raise RuntimeError("No Alembic head revision")
    return head


class ReadOnlyDatabase(Database):
    """For the MCP server (D58): never migrates and refuses every write.

    ``mode=ro`` makes SQLite open the file read-only and ``query_only`` refuses
    writes on the connection, so a bug here can't change a meeting. WAL readers
    see the app's committed writes while it runs.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        url = f"sqlite+aiosqlite:///file:{path}?mode=ro&uri=true"
        self.engine = create_async_engine(url)
        event.listen(self.engine.sync_engine, "connect", _set_readonly_pragmas)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)

    @classmethod
    async def open(cls, data_dir: Path) -> ReadOnlyDatabase:
        path = data_dir / DB_FILENAME
        if not path.is_file():
            raise NoDatabaseError
        db = cls(path)
        try:
            await db.check_schema()
        except BaseException:
            await db.close()
            raise
        return db

    async def check_schema(self) -> None:
        try:
            async with self.session() as session:
                version = await session.scalar(text("SELECT version_num FROM alembic_version"))
        except DBAPIError as exc:
            raise OutdatedDatabaseError from exc
        if version != schema_head():
            raise OutdatedDatabaseError
