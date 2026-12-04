from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from pathlib import Path

import pytest

from stenivo import log
from stenivo.log import CONTENT_BEARING_LOGGERS, REDACTED, configure_logging, content, redact

SECRET = "my-registered-secret-value"


@pytest.fixture
def log_file(tmp_path: Path) -> Iterator[Path]:
    configure_logging(level="DEBUG", log_content=False, secrets=[SECRET], log_dir=tmp_path)
    yield tmp_path / "stenivo.log"
    root = logging.getLogger()
    for handler in list(root.handlers):
        if getattr(handler, "_stenivo", False):
            root.removeHandler(handler)
            handler.close()
    log._log_content = False  # pyright: ignore[reportPrivateUsage]


def records(path: Path) -> list[dict[str, object]]:
    for handler in logging.getLogger().handlers:
        handler.flush()
    return [json.loads(line) for line in path.read_text().splitlines()]


@pytest.mark.parametrize(
    ("raw", "leaked"),
    [
        ("key=sk-ant-api03-abcdefghijklmnop", "sk-ant-api03-abcdefghijklmnop"),
        ("openai sk-proj1234567890abcdefXYZ", "sk-proj1234567890abcdefXYZ"),
        ("Authorization: Bearer abc.def.ghi-123456", "abc.def.ghi-123456"),
        ('{"x-api-key": "abcdef123456"}', "abcdef123456"),
    ],
)
def test_redact_secret_shapes(raw: str, leaked: str) -> None:
    out = redact(raw)
    assert leaked not in out
    assert REDACTED in out


def test_redact_keeps_bearer_prefix() -> None:
    assert redact("Bearer abcdefghijkl") == f"Bearer {REDACTED}"


def test_redact_registered_secrets() -> None:
    assert redact(f"token {SECRET} end", [SECRET]) == f"token {REDACTED} end"


def test_redact_leaves_ordinary_text() -> None:
    text = "Meeting 42 finalized in 1.3s"
    assert redact(text, [SECRET]) == text


def test_content_hidden_by_default() -> None:
    assert content("we decided to ship") == "<18 chars hidden>"
    assert content(None) == "<none>"


def test_records_are_json_and_redacted(log_file: Path) -> None:
    logger = logging.getLogger("stenivo.test")
    logger.info("sending %s", SECRET, extra={"header": f"Bearer {SECRET}", "segments": 3})
    try:
        raise RuntimeError(f"failed with sk-ant-api03-{'x' * 20}")
    except RuntimeError:
        logger.exception("provider error")

    rows = records(log_file)
    raw = log_file.read_text()
    assert SECRET not in raw
    assert "sk-ant-api03-" + "x" * 20 not in raw
    assert rows[0]["msg"] == f"sending {REDACTED}"
    assert rows[0]["segments"] == 3
    assert rows[0]["level"] == "INFO"
    assert "RuntimeError" in str(rows[1]["exc"])


def test_transcript_text_not_logged_by_default(log_file: Path) -> None:
    logging.getLogger("stenivo.test").info("final segment: %s", content("the launch slips"))
    assert "the launch slips" not in log_file.read_text()


def test_content_logging_opt_in(tmp_path: Path) -> None:
    try:
        configure_logging(level="INFO", log_content=True, secrets=[], log_dir=tmp_path)
        logging.getLogger("stenivo.test").info("final: %s", content("the launch slips"))
        rows = records(tmp_path / "stenivo.log")
        assert any("Content logging is ON" in str(r["msg"]) for r in rows)
        assert any(r["msg"] == "final: the launch slips" for r in rows)
    finally:
        configure_logging(level="INFO", log_content=False, secrets=[], log_dir=None)


def test_configure_logging_is_idempotent(tmp_path: Path) -> None:
    configure_logging(level="INFO", log_content=False, secrets=[], log_dir=tmp_path)
    configure_logging(level="INFO", log_content=False, secrets=[], log_dir=tmp_path)
    ours = [h for h in logging.getLogger().handlers if getattr(h, "_stenivo", False)]
    assert len(ours) == 2  # one stream + one file
    configure_logging(level="INFO", log_content=False, secrets=[], log_dir=None)


def test_libraries_that_log_content_stay_quiet_at_debug(log_file: Path) -> None:
    # log_file configured DEBUG without content logging.
    for name in CONTENT_BEARING_LOGGERS:
        assert not logging.getLogger(name).isEnabledFor(logging.INFO), name
    configure_logging(level="DEBUG", log_content=True, secrets=[], log_dir=log_file.parent)
    assert logging.getLogger("anthropic").isEnabledFor(logging.DEBUG)
    for name in CONTENT_BEARING_LOGGERS:
        logging.getLogger(name).setLevel(logging.NOTSET)
