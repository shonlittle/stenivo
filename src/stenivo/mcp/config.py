"""The command an MCP client should launch for this install (D60).

The app and ``stenivo-mcp`` share one Python environment, so the command is
the ``stenivo-mcp`` script next to the running interpreter. A moved data
folder or port is passed on as environment variables so both see the same
database and links.
"""

from __future__ import annotations

import sys
from pathlib import Path

from stenivo.config import Settings, default_data_dir
from stenivo.domain.mcp_access import McpClientConfig, client_config


def mcp_client_config(env: Settings, *, python: str | None = None) -> McpClientConfig:
    interpreter = Path(python or sys.executable)
    script = interpreter.parent / "stenivo-mcp"
    if script.is_file():
        command, args = str(script), []
    else:  # not installed as a script (e.g. a bare interpreter): run the module
        command, args = str(interpreter), ["-m", "stenivo.mcp.server"]
    variables: dict[str, str] = {}
    if env.data_dir.resolve() != default_data_dir().resolve():
        variables["STENIVO_DATA_DIR"] = str(env.data_dir.resolve())
    if env.port != Settings.model_fields["port"].default:
        variables["STENIVO_PORT"] = str(env.port)
    return client_config(command, args, variables)
