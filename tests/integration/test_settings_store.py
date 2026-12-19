from __future__ import annotations

from pathlib import Path

import pytest

from stenivo.config import Settings
from stenivo.domain.user_settings import UserSettings
from stenivo.secrets import MemorySecretStore
from stenivo.services import Services
from stenivo.storage import models as m
from stenivo.storage.errors import InvalidReferenceError
from stenivo.storage.settings_store import SettingsLockedError


def test_shared_defaults_agree_with_env_settings() -> None:
    """UserSettings and config.Settings must not drift apart."""
    env = Settings(_env_file=None)  # pyright: ignore[reportCallIssue]
    user = UserSettings()
    shared = set(UserSettings.model_fields) & set(Settings.model_fields)
    assert shared  # guards against renames silently emptying this test
    for field in shared:
        assert getattr(user, field) == getattr(env, field), field


async def test_defaults_and_only_the_test_lock(services: Services) -> None:
    view = await services.settings.get()
    # The shared test settings lock topics off (conftest); everything else is the default.
    assert view.values == UserSettings(find_topics=False)
    assert view.locked == ["find_topics"]


async def test_update_persists_and_null_resets(services: Services) -> None:
    view = await services.settings.update({"theme": "dark", "notes_interval_seconds": 60})
    assert view.values.theme == "dark"
    assert view.values.notes_interval_seconds == 60
    assert (await services.settings.get()).values.theme == "dark"

    view = await services.settings.update({"theme": None})
    assert view.values.theme == "system"
    assert view.values.notes_interval_seconds == 60


async def test_rejects_unknown_and_invalid(services: Services) -> None:
    with pytest.raises(InvalidReferenceError):
        await services.settings.update({"api_key": "x"})
    with pytest.raises(ValueError, match="notes_interval_seconds"):
        await services.settings.update({"notes_interval_seconds": 1})
    with pytest.raises(ValueError, match="incremental_model"):
        await services.settings.update({"incremental_model": "Bad Model!"})
    assert (await services.settings.get()).values == UserSettings(find_topics=False)


async def test_environment_locks_fields(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STENIVO_INCREMENTAL_MODEL", "claude-haiku-5-5")
    env = Settings(_env_file=None, data_dir=tmp_path / "d")  # pyright: ignore[reportCallIssue]
    services = await Services.start(env, MemorySecretStore())
    try:
        view = await services.settings.get()
        assert view.values.incremental_model == "claude-haiku-5-5"
        assert view.locked == ["incremental_model"]
        with pytest.raises(SettingsLockedError):
            await services.settings.update({"incremental_model": "claude-sonnet-5-5"})
        # Other fields stay editable.
        await services.settings.update({"theme": "light"})
    finally:
        await services.stop()


async def test_corrupt_stored_value_falls_back_to_default(services: Services) -> None:
    async with services.db.session() as session, session.begin():
        session.add(m.Setting(key="theme", value_json="neon"))
        session.add(m.Setting(key="notes_min_new_words", value_json=42))
    values = (await services.settings.get()).values
    assert values.theme == "system"
    assert values.notes_min_new_words == 42


async def test_builtin_templates_upgrade_in_place(services: Services) -> None:
    async with services.db.session() as session, session.begin():
        row = await session.get(m.Template, "general")
        assert row is not None
        row.version = 0
        row.name = "Stale name"
    await services.templates.sync_builtins()
    template = await services.templates.get("general")
    assert template.name == "General meeting"
    assert template.version >= 1
