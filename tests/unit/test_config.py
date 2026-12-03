from __future__ import annotations

import stat
from pathlib import Path

import pytest
from pydantic import ValidationError

from stenivo.config import Settings, default_data_dir, ensure_data_dirs


def make(**kwargs: object) -> Settings:
    return Settings(_env_file=None, **kwargs)  # pyright: ignore[reportCallIssue, reportArgumentType]


def test_defaults_are_private_and_local() -> None:
    s = make()
    assert s.host == "127.0.0.1"
    assert s.log_content is False
    assert s.keep_raw_audio is False
    assert s.stt_provider == "local"
    assert s.incremental_model == "claude-opus-5-5"
    assert s.anthropic_api_key is None


def test_default_data_dir_is_application_support() -> None:
    assert default_data_dir().name == "Stenivo"


def test_session_token_is_random_per_instance() -> None:
    a, b = make(), make()
    assert a.session_token.get_secret_value() != b.session_token.get_secret_value()
    assert len(a.session_token.get_secret_value()) >= 32


def test_environment_overrides_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STENIVO_PORT", "9999")
    monkeypatch.setenv("STENIVO_LOG_CONTENT", "true")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-from-env")
    s = make()
    assert s.port == 9999
    assert s.log_content is True
    assert s.anthropic_api_key is not None
    assert s.anthropic_api_key.get_secret_value() == "sk-ant-from-env"


def test_environment_beats_dotenv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("STENIVO_PORT=7000  # inline comment\nSTENIVO_WHISPER_MODEL=small\n")
    monkeypatch.setenv("STENIVO_PORT", "7001")
    s = Settings(_env_file=env_file)  # pyright: ignore[reportCallIssue]
    assert s.port == 7001
    assert s.whisper_model == "small"


def test_secret_not_in_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-very-secret-value")
    s = make()
    assert "sk-ant-very-secret-value" not in repr(s)
    assert "sk-ant-very-secret-value" in s.secret_values


@pytest.mark.parametrize("host", ["0.0.0.0", "192.168.1.10", "example.com", "::"])  # noqa: S104
def test_non_loopback_host_rejected(host: str) -> None:
    with pytest.raises(ValidationError):
        make(host=host)


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "::1"])
def test_loopback_hosts_allowed(host: str) -> None:
    assert make(host=host).host == host


def test_invalid_values_rejected() -> None:
    with pytest.raises(ValidationError):
        make(port=0)
    with pytest.raises(ValidationError):
        make(stt_provider="carrier-pigeon")


def test_ensure_data_dirs_creates_private_dirs(tmp_path: Path) -> None:
    s = make(data_dir=tmp_path / "Stenivo")
    ensure_data_dirs(s)
    for path in (s.data_dir, s.logs_dir):
        assert path.is_dir()
        assert stat.S_IMODE(path.stat().st_mode) == 0o700
    ensure_data_dirs(s)  # idempotent
