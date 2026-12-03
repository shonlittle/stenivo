from __future__ import annotations

import sqlite3
import stat
from pathlib import Path

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext

from stenivo.storage import db as dbmod
from stenivo.storage.models import Base, include_object

FTS_OBJECTS = {"transcript_fts", "meeting_fts"}
TRIGGERS = {"transcript_fts_ai", "transcript_fts_ad", "transcript_fts_au"}


def objects(path: Path, kind: str) -> set[str]:
    with sqlite3.connect(path) as conn:
        rows = conn.execute("SELECT name FROM sqlite_master WHERE type = ?", (kind,)).fetchall()
    return {name for (name,) in rows}


def test_upgrade_creates_schema_and_private_file(tmp_path: Path) -> None:
    path = tmp_path / "stenivo.db"
    dbmod.upgrade(path)

    tables = objects(path, "table")
    assert set(Base.metadata.tables) <= tables
    assert tables >= FTS_OBJECTS
    assert objects(path, "trigger") == TRIGGERS
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    with sqlite3.connect(path) as conn:
        assert conn.execute("PRAGMA journal_mode").fetchone() == ("wal",)


def test_models_match_migrations(tmp_path: Path) -> None:
    """Fails when a model changes without a migration."""
    path = tmp_path / "stenivo.db"
    dbmod.upgrade(path)
    engine = dbmod.sync_engine(path)
    try:
        with engine.connect() as conn:
            context = MigrationContext.configure(conn, opts={"include_object": include_object})
            diff = compare_metadata(context, Base.metadata)
    finally:
        engine.dispose()
    assert diff == []


def test_downgrade_to_base_and_back(tmp_path: Path) -> None:
    path = tmp_path / "stenivo.db"
    dbmod.upgrade(path)
    dbmod.downgrade(path, "base")
    assert objects(path, "table") <= {"alembic_version"}
    assert objects(path, "trigger") == set()
    dbmod.upgrade(path)
    assert objects(path, "table") >= FTS_OBJECTS


def test_upgrade_is_idempotent_and_keeps_data(tmp_path: Path) -> None:
    path = tmp_path / "stenivo.db"
    dbmod.upgrade(path)
    with sqlite3.connect(path) as conn:
        conn.execute(
            "INSERT INTO settings(key, value_json, updated_at) "
            "VALUES ('theme', '\"dark\"', '2026-01-01')"
        )
    dbmod.upgrade(path)
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT value_json FROM settings").fetchone() == ('"dark"',)
