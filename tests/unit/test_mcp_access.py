"""M21: who may read what over MCP, the client config, and transcript times."""

from __future__ import annotations

import json
import shlex
from pathlib import Path

import pytest

from stenivo.config import Settings, default_data_dir
from stenivo.domain.enums import MeetingStatus
from stenivo.domain.mcp_access import access_from, client_config, is_finished
from stenivo.domain.user_settings import UserSettings
from stenivo.mcp.config import mcp_client_config
from stenivo.mcp.reader import clock


def test_reading_is_off_by_default() -> None:
    access = access_from(UserSettings())
    assert (access.enabled, access.transcripts) == (False, False)


@pytest.mark.parametrize(
    ("enabled", "transcripts", "expected"),
    [
        (True, False, (True, False)),
        (True, True, (True, True)),
        (False, True, (False, False)),  # transcripts alone open nothing
    ],
)
def test_transcripts_only_with_reading_on(
    enabled: bool, transcripts: bool, expected: tuple[bool, bool]
) -> None:
    access = access_from(UserSettings(mcp_enabled=enabled, mcp_transcripts=transcripts))
    assert (access.enabled, access.transcripts) == expected


@pytest.mark.parametrize(
    ("status", "finished"),
    [
        (MeetingStatus.COMPLETED, True),
        (MeetingStatus.NEEDS_ATTENTION, True),
        (MeetingStatus.INTERRUPTED, True),
        (MeetingStatus.DRAFT, False),
        (MeetingStatus.RECORDING, False),
        (MeetingStatus.PAUSED, False),
        (MeetingStatus.FINALIZING, False),
    ],
)
def test_only_finished_meetings(status: MeetingStatus, finished: bool) -> None:
    assert is_finished(status) is finished
    assert is_finished(status.value) is finished


def test_client_config_for_both_clients() -> None:
    config = client_config("/Users/me/stenivo/.venv/bin/stenivo-mcp")
    assert json.loads(config.claude_desktop) == {
        "mcpServers": {
            "stenivo": {"command": "/Users/me/stenivo/.venv/bin/stenivo-mcp", "args": []}
        }
    }
    assert shlex.split(config.claude_code) == [
        "claude",
        "mcp",
        "add",
        "--scope",
        "user",
        "stenivo",
        "--",
        "/Users/me/stenivo/.venv/bin/stenivo-mcp",
    ]


def test_client_config_quotes_paths_and_passes_env() -> None:
    config = client_config(
        "/Users/me/My Code/python", ["-m", "stenivo.mcp.server"], {"STENIVO_PORT": "9000"}
    )
    server = json.loads(config.claude_desktop)["mcpServers"]["stenivo"]
    assert server == {
        "command": "/Users/me/My Code/python",
        "args": ["-m", "stenivo.mcp.server"],
        "env": {"STENIVO_PORT": "9000"},
    }
    # The name comes before the variadic --env, then -- and the command.
    assert shlex.split(config.claude_code)[5:] == [
        "stenivo",
        "--env",
        "STENIVO_PORT=9000",
        "--",
        "/Users/me/My Code/python",
        "-m",
        "stenivo.mcp.server",
    ]


def _env(**kw: object) -> Settings:
    return Settings(_env_file=None, secret_store="memory", **kw)  # pyright: ignore[reportCallIssue]


def test_command_is_the_script_next_to_python(tmp_path: Path) -> None:
    (tmp_path / "python").touch()
    (tmp_path / "stenivo-mcp").touch()
    config = mcp_client_config(_env(), python=str(tmp_path / "python"))
    assert (config.command, config.args, config.env) == (str(tmp_path / "stenivo-mcp"), [], {})


def test_command_falls_back_to_the_module(tmp_path: Path) -> None:
    config = mcp_client_config(_env(), python=str(tmp_path / "python"))
    assert (config.command, config.args) == (str(tmp_path / "python"), ["-m", "stenivo.mcp.server"])


def test_moved_data_folder_and_port_are_passed_on(tmp_path: Path) -> None:
    config = mcp_client_config(
        _env(data_dir=tmp_path / "data", port=9100), python=str(tmp_path / "python")
    )
    assert config.env == {
        "STENIVO_DATA_DIR": str((tmp_path / "data").resolve()),
        "STENIVO_PORT": "9100",
    }
    assert mcp_client_config(_env(data_dir=default_data_dir())).env == {}


@pytest.mark.parametrize(
    ("ms", "shown"),
    [(0, "0:00"), (65_000, "1:05"), (3_599_999, "59:59"), (3_725_000, "1:02:05"), (-5, "0:00")],
)
def test_clock(ms: int, shown: str) -> None:
    assert clock(ms) == shown
