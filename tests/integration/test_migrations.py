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


def test_stop_reason_downgrade_keeps_meetings_and_their_transcripts(tmp_path: Path) -> None:
    """0008 drops its columns in place: rebuilding ``meetings`` would cascade-delete."""
    path = tmp_path / "stenivo.db"
    dbmod.upgrade(path)
    with sqlite3.connect(path) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute(
            "INSERT INTO meetings(id, title, meeting_type, mode, status, language, created_at, "
            "updated_at, duration_ms, used_external_processing, stop_reason) VALUES "
            "('m1', 'Sync', 'general', 'virtual', 'completed', 'en', '2026-12-16', "
            "'2026-12-16', 0, 0, 'auto')"
        )
        conn.execute(
            "INSERT INTO transcript_segments(meeting_id, source, speaker_label, start_ms, "
            "end_ms, text, provider, created_at) VALUES "
            "('m1', 'mic', 'Me', 0, 1000, 'hello', 'fake', '2026-12-16')"
        )
    dbmod.downgrade(path, "0007")
    with sqlite3.connect(path) as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(meetings)")}
        assert "stop_reason" not in columns
        assert "last_speech_at" not in columns
        assert conn.execute("SELECT COUNT(*) FROM transcript_segments").fetchone() == (1,)
    dbmod.upgrade(path)


def test_topics_downgrade_drops_only_its_tables(tmp_path: Path) -> None:
    path = tmp_path / "stenivo.db"
    dbmod.upgrade(path)
    assert {"topics", "meeting_topics", "topic_scans"} <= objects(path, "table")
    with sqlite3.connect(path) as conn:
        conn.execute(
            "INSERT INTO meetings(id, title, meeting_type, mode, status, language, created_at, "
            "updated_at, duration_ms, used_external_processing) VALUES "
            "('m1', 'Sync', 'general', 'virtual', 'completed', 'en', '2026-12-17', "
            "'2026-12-17', 0, 0)"
        )
    dbmod.downgrade(path, "0008")
    assert not {"topics", "meeting_topics", "topic_scans"} & objects(path, "table")
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM meetings").fetchone() == (1,)
    dbmod.upgrade(path)


def test_calendar_downgrade_keeps_meetings(tmp_path: Path) -> None:
    """0010 drops its columns in place: rebuilding ``meetings`` would cascade-delete."""
    path = tmp_path / "stenivo.db"
    dbmod.upgrade(path)
    with sqlite3.connect(path) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute(
            "INSERT INTO meetings(id, title, meeting_type, mode, status, language, created_at, "
            "updated_at, duration_ms, used_external_processing, calendar_event_id, "
            "scheduled_start, scheduled_end, join_url) VALUES "
            "('m1', 'Sync', 'general', 'virtual', 'draft', 'en', '2026-12-19', '2026-12-19', "
            "0, 0, 'ev@1', '2026-12-19 10:00', '2026-12-19 10:30', 'https://zoom.us/j/1')"
        )
        conn.execute(
            "INSERT INTO transcript_segments(meeting_id, source, speaker_label, start_ms, "
            "end_ms, text, provider, created_at) VALUES "
            "('m1', 'mic', 'Me', 0, 1000, 'hello', 'fake', '2026-12-19')"
        )
    dbmod.downgrade(path, "0009")
    with sqlite3.connect(path) as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(meetings)")}
        assert not {"calendar_event_id", "scheduled_start", "scheduled_end", "join_url"} & columns
        assert conn.execute("SELECT COUNT(*) FROM transcript_segments").fetchone() == (1,)
    dbmod.upgrade(path)


def test_imports_downgrade_leaves_meetings_an_older_version_can_read(tmp_path: Path) -> None:
    path = tmp_path / "stenivo.db"
    dbmod.upgrade(path)
    with sqlite3.connect(path) as conn:
        for meeting_id, status in (("a", "importing"), ("b", "completed")):
            conn.execute(
                "INSERT INTO meetings(id, title, meeting_type, mode, status, language, created_at, "
                "updated_at, duration_ms, used_external_processing) VALUES "
                "(?, 't', 'general', 'imported', ?, 'en', '2026-01-01', '2026-01-01', 0, 0)",
                (meeting_id, status),
            )
    dbmod.downgrade(path, "0010")
    assert "imports" not in objects(path, "table")
    with sqlite3.connect(path) as conn:
        rows = conn.execute("SELECT mode, status FROM meetings ORDER BY id").fetchall()
    assert rows == [("in_person", "interrupted"), ("in_person", "completed")]
    dbmod.upgrade(path)
    assert "imports" in objects(path, "table")
