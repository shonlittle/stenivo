"""User settings: environment (locked) > saved in SQLite > default.

Secrets never live here; see stenivo.secrets.
"""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError
from sqlalchemy import delete, select

from stenivo.config import Settings
from stenivo.domain.user_settings import SettingsView, UserSettings
from stenivo.storage import models as m
from stenivo.storage.db import Database
from stenivo.storage.errors import ConflictError, InvalidReferenceError

FIELDS = frozenset(UserSettings.model_fields)


class SettingsLockedError(ConflictError):
    def __init__(self, fields: list[str]) -> None:
        super().__init__(f"Set by the environment and read-only here: {', '.join(fields)}")
        self.fields = fields


class SettingsStore:
    def __init__(self, db: Database, env: Settings) -> None:
        self._db = db
        self._env = env
        # Fields explicitly provided by environment variables or .env.
        self._locked = sorted(FIELDS & env.model_fields_set & set(Settings.model_fields))

    @property
    def locked(self) -> list[str]:
        return list(self._locked)

    async def get(self) -> SettingsView:
        async with self._db.session() as session:
            rows = await session.execute(
                select(m.Setting.key, m.Setting.value_json).where(m.Setting.key.in_(FIELDS))
            )
            saved: dict[str, Any] = {key: value for key, value in rows}
        return SettingsView(values=self._resolve(saved), locked=self.locked)

    async def update(self, values: dict[str, Any]) -> SettingsView:
        unknown = sorted(set(values) - FIELDS)
        if unknown:
            raise InvalidReferenceError(f"Unknown settings: {', '.join(unknown)}")
        locked = sorted(set(values) & set(self._locked))
        if locked:
            raise SettingsLockedError(locked)

        current = (await self.get()).values.model_dump()
        defaults = self._defaults()
        merged = {**current, **{k: (defaults[k] if v is None else v) for k, v in values.items()}}
        try:
            validated = UserSettings.model_validate(merged)
        except ValidationError as exc:
            raise ValueError(_first_error(exc)) from exc

        stored = validated.model_dump(mode="json")
        async with self._db.session() as session, session.begin():
            for key in values:
                await session.execute(delete(m.Setting).where(m.Setting.key == key))
                if values[key] is not None:
                    session.add(m.Setting(key=key, value_json=stored[key]))
        return await self.get()

    def _defaults(self) -> dict[str, Any]:
        defaults = UserSettings().model_dump()
        for field in FIELDS & set(Settings.model_fields):
            defaults[field] = getattr(self._env, field)
        return defaults

    def _resolve(self, saved: dict[str, Any]) -> UserSettings:
        values = self._defaults()
        for key, value in saved.items():
            if key not in self._locked:
                values[key] = value
        try:
            return UserSettings.model_validate(values)
        except ValidationError:
            # A stored value no longer validates (e.g. after an upgrade):
            # fall back to defaults for invalid fields rather than failing.
            clean = self._defaults()
            for key, value in values.items():
                try:
                    UserSettings.model_validate({**clean, key: value})
                    clean[key] = value
                except ValidationError:
                    continue
            return UserSettings.model_validate(clean)


def _first_error(exc: ValidationError) -> str:
    error = exc.errors()[0]
    location = ".".join(str(part) for part in error["loc"])
    return f"{location}: {error['msg']}"
