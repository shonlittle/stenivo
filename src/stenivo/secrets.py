"""Provider API keys, stored in the macOS Keychain.

Keys are write-only from the API's point of view: the UI can set, replace or
delete a key and see whether one is configured, but can never read it back.
An environment variable is a development fallback; the Keychain wins.
"""

from __future__ import annotations

import logging
from typing import Literal, Protocol

import keyring
import keyring.errors

from stenivo.config import Settings
from stenivo.domain.user_settings import CredentialStatus
from stenivo.log import register_secret

logger = logging.getLogger(__name__)

KEYCHAIN_SERVICE = "Stenivo"
Provider = Literal["anthropic"]
PROVIDERS: tuple[Provider, ...] = ("anthropic",)


_UNLOCK = "Unlock your login keychain and try again."


class SecretStoreError(RuntimeError):
    pass


class SecretStore(Protocol):
    def get(self, name: str) -> str | None: ...
    def set(self, name: str, value: str) -> None: ...
    def delete(self, name: str) -> None: ...


class KeychainSecretStore:
    """macOS Keychain via the ``keyring`` package (generic password items)."""

    def get(self, name: str) -> str | None:
        try:
            return keyring.get_password(KEYCHAIN_SERVICE, name)
        except keyring.errors.KeyringError as exc:
            raise SecretStoreError(
                f"Could not read the key from the macOS Keychain. {_UNLOCK}"
            ) from exc

    def set(self, name: str, value: str) -> None:
        try:
            keyring.set_password(KEYCHAIN_SERVICE, name, value)
        except keyring.errors.KeyringError as exc:
            raise SecretStoreError(
                f"Could not save the key to the macOS Keychain. {_UNLOCK}"
            ) from exc

    def delete(self, name: str) -> None:
        try:
            keyring.delete_password(KEYCHAIN_SERVICE, name)
        except keyring.errors.PasswordDeleteError:
            return  # already absent
        except keyring.errors.KeyringError as exc:
            raise SecretStoreError(
                f"Could not remove the key from the macOS Keychain. {_UNLOCK}"
            ) from exc


class MemorySecretStore:
    """For tests and ``STENIVO_SECRET_STORE=memory``; forgotten on exit."""

    def __init__(self) -> None:
        self._values: dict[str, str] = {}

    def get(self, name: str) -> str | None:
        return self._values.get(name)

    def set(self, name: str, value: str) -> None:
        self._values[name] = value

    def delete(self, name: str) -> None:
        self._values.pop(name, None)


class Credentials:
    def __init__(self, store: SecretStore, env: Settings) -> None:
        self._store = store
        self._env = env

    def _env_value(self, provider: Provider) -> str | None:
        if provider == "anthropic" and self._env.anthropic_api_key is not None:
            return self._env.anthropic_api_key.get_secret_value() or None
        return None

    def api_key(self, provider: Provider) -> str | None:
        """The key to use for a provider call. Never return this to a client."""
        value = self._store.get(provider) or self._env_value(provider)
        if value:
            register_secret(value)
        return value

    def status(self) -> list[CredentialStatus]:
        statuses: list[CredentialStatus] = []
        for provider in PROVIDERS:
            if self._store.get(provider):
                source: Literal["keychain", "environment", "none"] = "keychain"
            elif self._env_value(provider):
                source = "environment"
            else:
                source = "none"
            statuses.append(
                CredentialStatus(provider=provider, configured=source != "none", source=source)
            )
        return statuses

    def set(self, provider: Provider, api_key: str) -> None:
        register_secret(api_key)
        self._store.set(provider, api_key)
        logger.info("Credential saved", extra={"provider": provider})

    def delete(self, provider: Provider) -> None:
        self._store.delete(provider)
        logger.info("Credential deleted", extra={"provider": provider})
