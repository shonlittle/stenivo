"""Command-line entry point: ``uv run stenivo``."""

from __future__ import annotations

import argparse
import logging

import uvicorn
from fastapi import FastAPI

from stenivo.app import create_app
from stenivo.config import Settings, ensure_data_dirs
from stenivo.log import configure_logging

logger = logging.getLogger(__name__)


def _bootstrap() -> Settings:
    settings = Settings()
    ensure_data_dirs(settings)
    configure_logging(
        level=settings.log_level,
        log_content=settings.log_content,
        secrets=settings.secret_values,
        log_dir=settings.logs_dir,
    )
    return settings


def reload_app_factory() -> FastAPI:
    """Used by ``--reload``: the reloader's worker process starts here."""
    return create_app(_bootstrap())


def run(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="stenivo", description="Stenivo meeting assistant")
    parser.add_argument("--reload", action="store_true", help="auto-reload on code changes (dev)")
    args = parser.parse_args(argv)

    settings = _bootstrap()
    logger.info("Listening on http://%s:%d", settings.host, settings.port)

    if args.reload:
        # Reload needs an import string; the child process rebuilds Settings
        # from the same environment (the dev script exports the token).
        uvicorn.run(
            "stenivo.main:reload_app_factory",
            factory=True,
            host=settings.host,
            port=settings.port,
            reload=True,
            reload_dirs=["src"],
            log_config=None,
        )
    else:
        uvicorn.run(create_app(settings), host=settings.host, port=settings.port, log_config=None)


if __name__ == "__main__":  # pragma: no cover
    run()
