from __future__ import annotations

import logging
from collections.abc import Iterator

import keyring
import keyring.backend
import keyring.errors
import pytest

from stenivo import log
from stenivo.config import Settings
from stenivo.secrets import (
    KEYCHAIN_SERVICE,
    Credentials,
    KeychainSecretStore,
    MemorySecretStore,
    SecretStoreError,
)


def make(monkeypatch: pytest.MonkeyPatch, env_key: str | None = None) -> Credentials:
    if env_key:
        monkeypatch.setenv("ANTHROPIC_API_KEY", env_key)
    return Credentials(MemorySecretStore(), Settings(_env_file=None))  # pyright: ignore[reportCallIssue]


def status(creds: Credentials) -> tuple[bool, str]:
    [anthropic] = creds.status()
    return anthropic.configured, anthropic.source


def test_none_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    creds = make(monkeypatch)
    assert status(creds) == (False, "none")
    assert creds.api_key("anthropic") is None


def test_environment_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    creds = make(monkeypatch, "sk-ant-env-key-123")
    assert status(creds) == (True, "environment")
    assert creds.api_key("anthropic") == "sk-ant-env-key-123"


def test_keychain_wins_over_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    creds = make(monkeypatch, "sk-ant-env-key-123")
    creds.set("anthropic", "stored-key-value-456")
    assert status(creds) == (True, "keychain")
    assert creds.api_key("anthropic") == "stored-key-value-456"
    creds.delete("anthropic")
    assert status(creds) == (True, "environment")


def test_status_never_contains_the_key(monkeypatch: pytest.MonkeyPatch) -> None:
    creds = make(monkeypatch)
    creds.set("anthropic", "stored-key-value-456")
    assert "stored-key-value-456" not in repr(creds.status())


def test_saved_key_is_redacted_from_logs(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    creds = make(monkeypatch)
    creds.set("anthropic", "plain-looking-secret-789")
    record = logging.LogRecord(
        "t", logging.INFO, "", 0, "using %s", ("plain-looking-secret-789",), None
    )
    log.RedactionFilter().filter(record)
    assert record.getMessage() == f"using {log.REDACTED}"


def test_delete_missing_is_harmless(monkeypatch: pytest.MonkeyPatch) -> None:
    make(monkeypatch).delete("anthropic")


class _DictKeyring(keyring.backend.KeyringBackend):
    priority = 1  # pyright: ignore[reportAssignmentType]

    def __init__(self, fail: bool = False) -> None:
        super().__init__()
        self.values: dict[tuple[str, str], str] = {}
        self.fail = fail

    def get_password(self, service: str, username: str) -> str | None:
        if self.fail:
            raise keyring.errors.KeyringLocked("locked")
        return self.values.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        if self.fail:
            raise keyring.errors.PasswordSetError("denied")
        self.values[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        if self.fail:
            raise keyring.errors.KeyringLocked("locked")
        if (service, username) not in self.values:
            raise keyring.errors.PasswordDeleteError("missing")
        del self.values[(service, username)]


@pytest.fixture
def fake_keyring() -> Iterator[_DictKeyring]:
    previous = keyring.get_keyring()
    backend = _DictKeyring()
    keyring.set_keyring(backend)
    yield backend
    keyring.set_keyring(previous)


def test_keychain_store_uses_stenivo_service(fake_keyring: _DictKeyring) -> None:
    store = KeychainSecretStore()
    store.set("anthropic", "value-1234")
    assert fake_keyring.values == {(KEYCHAIN_SERVICE, "anthropic"): "value-1234"}
    assert store.get("anthropic") == "value-1234"
    store.delete("anthropic")
    store.delete("anthropic")  # missing is fine
    assert store.get("anthropic") is None


def test_keychain_errors_are_wrapped(fake_keyring: _DictKeyring) -> None:
    fake_keyring.fail = True
    store = KeychainSecretStore()
    for call in (lambda: store.get("a"), lambda: store.set("a", "b"), lambda: store.delete("a")):
        with pytest.raises(SecretStoreError):
            call()
