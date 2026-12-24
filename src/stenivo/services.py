"""Composition root: builds the app's long-lived services (dependency injection)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import httpx2

from stenivo.audio.backend import AudioBackend, SoundDeviceBackend
from stenivo.calendar.base import CalendarSource
from stenivo.calendar.eventkit import EventKitCalendarSource
from stenivo.calendar.fake import FakeCalendarSource, demo_source
from stenivo.calendar.reminders import ReminderService
from stenivo.calendar.service import CalendarService
from stenivo.chat.library import LibraryChatService
from stenivo.chat.service import ChatService
from stenivo.config import Settings
from stenivo.domain.user_settings import UserSettings
from stenivo.llm.anthropic_provider import AnthropicProvider
from stenivo.llm.base import LLMProvider
from stenivo.llm.fake import DemoLLMProvider
from stenivo.llm.ollama_provider import OllamaProvider
from stenivo.notes.finalize import Finalizer
from stenivo.notes.followup import FollowupService
from stenivo.notes.prep import PrepService
from stenivo.notes.service import NotesService
from stenivo.notes.topics import TopicService
from stenivo.secrets import Credentials, KeychainSecretStore, MemorySecretStore, SecretStore
from stenivo.session.controller import SessionController, SourceFactory
from stenivo.session.hub import EventHub
from stenivo.session.importer import ImportService
from stenivo.session.notify import MacNotifier, Notifier
from stenivo.session.power import KeepAwake, NoKeepAwake, default_keep_awake
from stenivo.storage.action_items import ActionItemRepository
from stenivo.storage.chat import ChatRepository
from stenivo.storage.db import Database
from stenivo.storage.followup import FollowupRepository
from stenivo.storage.imports import ImportStore
from stenivo.storage.library_chat import LibrarySearch, ThreadRepository
from stenivo.storage.meetings import MeetingRepository
from stenivo.storage.notes import LlmCallRepository, NotesRepository
from stenivo.storage.prep import PrepRepository
from stenivo.storage.retention import RetentionService
from stenivo.storage.sessions import SessionStore
from stenivo.storage.settings_store import SettingsStore
from stenivo.storage.templates import TemplateRepository
from stenivo.storage.topics import TopicRepository
from stenivo.storage.transcripts import TranscriptRepository
from stenivo.transcription.base import Transcriber
from stenivo.transcription.service import TranscriptionConfig
from stenivo.transcription.speakers import SpeakerModelManager
from stenivo.transcription.whisper import WhisperModelManager


@dataclass(frozen=True)
class Overrides:
    """Test and demo seams; production leaves everything ``None``."""

    secret_store: SecretStore | None = None
    audio_backend: AudioBackend | None = None
    source_factory: SourceFactory | None = None
    transcriber_factory: Callable[[UserSettings], Transcriber] | None = None
    transcription_config: TranscriptionConfig | None = None
    llm_factory: Callable[[UserSettings], LLMProvider] | None = None
    notes_poll_seconds: float | None = None
    keep_awake: KeepAwake | None = None
    notifier: Notifier | None = None
    calendar_source: CalendarSource | None = None
    # Answers in place of a running Ollama (tests); production talks to loopback.
    ollama_transport: httpx2.AsyncBaseTransport | None = None


@dataclass(frozen=True)
class Services:
    env: Settings
    db: Database
    meetings: MeetingRepository
    templates: TemplateRepository
    settings: SettingsStore
    credentials: Credentials
    retention: RetentionService
    audio_backend: AudioBackend
    transcripts: TranscriptRepository
    whisper: WhisperModelManager
    voices: SpeakerModelManager
    hub: EventHub
    session_store: SessionStore
    notes_repo: NotesRepository
    notes: NotesService
    action_items: ActionItemRepository
    finalizer: Finalizer
    chat: ChatService
    followup: FollowupService
    prep: PrepService
    topics: TopicService
    library_chat: LibraryChatService
    calendar: CalendarService
    reminders: ReminderService
    sessions: SessionController
    imports: ImportService
    notifier: Notifier
    local_llm: Callable[[str], OllamaProvider]  # Ollama at a (loopback) address
    recovered: tuple[str, ...]  # meetings found interrupted at startup

    @classmethod
    async def start(
        cls,
        env: Settings,
        secret_store: SecretStore | None = None,
        audio_backend: AudioBackend | None = None,
        overrides: Overrides | None = None,
    ) -> Services:
        o = overrides or Overrides()
        secret_store = secret_store or o.secret_store
        audio_backend = audio_backend or o.audio_backend or SoundDeviceBackend()

        db = await Database.open(env.data_dir)
        templates = TemplateRepository(db)
        await templates.sync_builtins()
        session_store = SessionStore(db)
        recovered = await session_store.recover_interrupted()
        meetings = MeetingRepository(db, env.data_dir)
        settings = SettingsStore(db, env)
        if secret_store is None:
            use_memory = env.secret_store == "memory"  # noqa: S105 - store name, not a secret
            secret_store = MemorySecretStore() if use_memory else KeychainSecretStore()
        transcripts = TranscriptRepository(db)
        whisper = WhisperModelManager(
            env.data_dir / "models",
            env.whisper_model,
            threads=env.whisper_threads,
            device=env.whisper_device,
        )
        voices = SpeakerModelManager(env.data_dir / "models")
        hub = EventHub()
        credentials = Credentials(secret_store, env)
        anthropic = AnthropicProvider(lambda: credentials.api_key("anthropic"))
        demo = DemoLLMProvider()

        def local_llm(url: str) -> OllamaProvider:
            return OllamaProvider(url, transport=o.ollama_transport)

        def llm_for(user: UserSettings) -> LLMProvider:
            # No fallback between providers (D63): a local choice never reaches the cloud.
            if user.llm_provider == "fake":
                return demo
            if user.llm_provider == "ollama":
                return local_llm(user.ollama_url)
            return anthropic

        notes_repo = NotesRepository(db)
        ledger = LlmCallRepository(db)
        provider_factory = o.llm_factory or llm_for
        notes = NotesService(
            repo=notes_repo,
            ledger=ledger,
            settings=settings,
            templates=templates,
            hub=hub,
            provider_factory=provider_factory,
            poll_seconds=o.notes_poll_seconds or 1.0,
        )
        finalizer = Finalizer(
            repo=notes_repo,
            ledger=ledger,
            settings=settings,
            templates=templates,
            provider_factory=provider_factory,
        )
        chat = ChatService(
            repo=ChatRepository(db),
            notes=notes_repo,
            ledger=ledger,
            settings=settings,
            provider_factory=provider_factory,
        )
        followup = FollowupService(
            repo=FollowupRepository(db),
            meetings=meetings,
            notes=notes_repo,
            templates=templates,
            ledger=ledger,
            settings=settings,
            provider_factory=provider_factory,
        )
        prep = PrepService(
            repo=PrepRepository(db),
            meetings=meetings,
            notes=notes_repo,
            ledger=ledger,
            settings=settings,
            provider_factory=provider_factory,
        )
        topics = TopicService(
            repo=TopicRepository(db),
            meetings=meetings,
            notes=notes_repo,
            ledger=ledger,
            settings=settings,
            provider_factory=provider_factory,
        )
        library_chat = LibraryChatService(
            threads=ThreadRepository(db),
            search=LibrarySearch(db),
            ledger=ledger,
            settings=settings,
            provider_factory=provider_factory,
        )
        notifier = o.notifier or MacNotifier(notify=env.notify_meeting_end)
        sessions = SessionController(
            env=env,
            store=session_store,
            settings=settings,
            transcripts=transcripts,
            whisper=whisper,
            voices=voices,
            audio_backend=audio_backend,
            hub=hub,
            data_dir=env.data_dir,
            source_factory=o.source_factory,
            transcriber_factory=o.transcriber_factory,
            transcription_config=o.transcription_config,
            notes=notes,
            finalizer=finalizer,
            keep_awake=o.keep_awake
            or (default_keep_awake() if env.prevent_sleep else NoKeepAwake()),
            notifier=notifier,
            topics=topics,
        )
        imports = ImportService(
            store=ImportStore(db, env.data_dir),
            sessions=sessions,
            meetings=meetings,
            transcripts=transcripts,
            settings=settings,
            hub=hub,
            data_dir=env.data_dir,
            # Its own hold: a recording that ends must not let the Mac sleep mid-import.
            keep_awake=default_keep_awake() if env.prevent_sleep else NoKeepAwake(),
        )
        calendar = CalendarService(o.calendar_source or _calendar_source(env), settings)
        reminders = ReminderService(
            calendar=calendar,
            settings=settings,
            meetings=meetings,
            sessions=sessions,
            notifier=notifier,
        )
        await imports.resume_pending()
        return cls(
            env=env,
            db=db,
            meetings=meetings,
            templates=templates,
            settings=settings,
            credentials=credentials,
            retention=RetentionService(db, env.data_dir, settings, meetings),
            audio_backend=audio_backend,
            transcripts=transcripts,
            whisper=whisper,
            voices=voices,
            hub=hub,
            session_store=session_store,
            notes_repo=notes_repo,
            notes=notes,
            action_items=ActionItemRepository(db),
            finalizer=finalizer,
            chat=chat,
            followup=followup,
            prep=prep,
            topics=topics,
            library_chat=library_chat,
            calendar=calendar,
            reminders=reminders,
            sessions=sessions,
            imports=imports,
            notifier=notifier,
            local_llm=local_llm,
            recovered=tuple(recovered),
        )

    async def stop(self) -> None:
        await self.imports.shutdown()
        await self.sessions.shutdown()
        await self.topics.shutdown()
        await self.notes.shutdown()
        await self.db.close()


def _calendar_source(env: Settings) -> CalendarSource:
    if env.calendar == "fake":
        return demo_source()
    if env.calendar == "off":
        return FakeCalendarSource(status="unavailable")
    return EventKitCalendarSource()
