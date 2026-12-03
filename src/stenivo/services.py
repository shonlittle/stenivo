"""Composition root: builds the app's long-lived services (dependency injection)."""

from __future__ import annotations

from dataclasses import dataclass

from stenivo.audio.backend import AudioBackend, SoundDeviceBackend
from stenivo.config import Settings
from stenivo.secrets import Credentials, KeychainSecretStore, MemorySecretStore, SecretStore
from stenivo.storage.db import Database
from stenivo.storage.meetings import MeetingRepository
from stenivo.storage.retention import RetentionService
from stenivo.storage.settings_store import SettingsStore
from stenivo.storage.templates import TemplateRepository
from stenivo.storage.transcripts import TranscriptRepository
from stenivo.transcription.whisper import WhisperModelManager


@dataclass(frozen=True)
class Services:
    db: Database
    meetings: MeetingRepository
    templates: TemplateRepository
    settings: SettingsStore
    credentials: Credentials
    retention: RetentionService
    audio_backend: AudioBackend
    transcripts: TranscriptRepository
    whisper: WhisperModelManager

    @classmethod
    async def start(
        cls,
        env: Settings,
        secret_store: SecretStore | None = None,
        audio_backend: AudioBackend | None = None,
    ) -> Services:
        db = await Database.open(env.data_dir)
        templates = TemplateRepository(db)
        await templates.sync_builtins()
        meetings = MeetingRepository(db, env.data_dir)
        settings = SettingsStore(db, env)
        if secret_store is None:
            use_memory = env.secret_store == "memory"  # noqa: S105 - store name, not a secret
            secret_store = MemorySecretStore() if use_memory else KeychainSecretStore()
        return cls(
            db=db,
            meetings=meetings,
            templates=templates,
            settings=settings,
            credentials=Credentials(secret_store, env),
            retention=RetentionService(db, env.data_dir, settings, meetings),
            audio_backend=audio_backend or SoundDeviceBackend(),
            transcripts=TranscriptRepository(db),
            whisper=WhisperModelManager(env.data_dir / "models", env.whisper_model),
        )

    async def stop(self) -> None:
        await self.db.close()
