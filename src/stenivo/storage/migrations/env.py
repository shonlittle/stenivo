"""Alembic environment.

The app passes an open connection via ``config.attributes["connection"]``.
From the CLI (``uv run alembic ...``) the database in the configured data
directory is used.
"""

from __future__ import annotations

from alembic import context
from sqlalchemy import Connection

from stenivo.storage.models import Base, include_object

config = context.config
target_metadata = Base.metadata


def _run(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        render_as_batch=True,  # SQLite cannot ALTER most things in place
        compare_type=True,
        include_object=include_object,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connection = config.attributes.get("connection")
    if connection is not None:
        _run(connection)
        return

    from stenivo.config import Settings, ensure_data_dirs
    from stenivo.storage.db import DB_FILENAME, sync_engine

    settings = Settings()
    ensure_data_dirs(settings)
    engine = sync_engine(settings.data_dir / DB_FILENAME)
    with engine.begin() as conn:
        _run(conn)
    engine.dispose()


if context.is_offline_mode():
    raise SystemExit("Offline migrations are not supported")
run_migrations_online()
