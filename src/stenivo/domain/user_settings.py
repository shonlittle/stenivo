"""Settings the user can change in the app.

Each value resolves as: environment (locked) > saved in SQLite > default.
A value set in the environment cannot be changed from the UI, which shows it
as locked, so a developer's ``.env`` always wins.
"""

from __future__ import annotations

import ipaddress
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

from stenivo.domain.terms import checked_terms

ModelId = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9.\-]{1,99}$")]
# Ollama names look like "llama3.2", "qwen3:8b" or "hf.co/org/repo:Q4_K_M"; empty = not chosen.
LocalModelId = Annotated[
    str, StringConstraints(pattern=r"^$|^[A-Za-z0-9][A-Za-z0-9._:/\-]{0,199}$")
]
DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
Theme = Literal["system", "light", "dark"]
# A macOS bundle ID; it becomes an argument of the tap helper, so no leading dash.
BundleId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9._\-]{0,199}$")]


def loopback_url(value: str) -> str:
    """An http(s) address on this Mac only, normalised without a trailing slash.

    The local model must stay local (D62): a remote Ollama would receive the
    whole transcript, so any host that isn't loopback is refused.
    """
    value = value.strip()
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError as exc:
        raise ValueError("Enter an address like http://127.0.0.1:11434") from exc
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("Enter an address like http://127.0.0.1:11434")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError("The address can't contain a user name, query or fragment")
    if parts.path not in ("", "/"):
        raise ValueError("Enter only the server address, without a path")
    host = parts.hostname
    if host != "localhost":
        try:
            loopback = ipaddress.ip_address(host).is_loopback
        except ValueError:
            loopback = False
        if not loopback:
            raise ValueError("The local model must run on this Mac (127.0.0.1 or localhost)")
    netloc = f"[{host}]" if ":" in host else host
    if port is not None:
        netloc = f"{netloc}:{port}"
    return f"{parts.scheme}://{netloc}"


LoopbackUrl = Annotated[str, AfterValidator(loopback_url)]
CalendarId = Annotated[str, StringConstraints(min_length=1, max_length=300)]


class AudioApp(BaseModel):
    """An app whose sound can be recorded on its own (M23)."""

    bundle_id: BundleId
    name: str = Field(min_length=1, max_length=200)


class UserSettings(BaseModel):
    """Editable settings. Field names match ``stenivo.config.Settings`` where shared."""

    model_config = ConfigDict(extra="forbid")

    # Audio
    mic_device_name: str | None = None
    system_device_name: str | None = None
    system_device_hint: str = "blackhole"
    # "This Mac" (M23): the app chosen last time; None = everything
    audio_app: AudioApp | None = None
    echo_gate_seconds: float = Field(default=0.5, ge=0, le=5)
    # Transcription
    stt_provider: Literal["local", "cloud", "fake"] = "local"
    whisper_model: Literal["tiny", "base", "small", "medium", "large-v3"] = "small"
    voice_separation: bool = True  # in-person meetings: Speaker 1, Speaker 2, …
    # Names and terms (M25): spelling hints for the local speech model only
    terms: Annotated[list[str], AfterValidator(checked_terms)] = []
    # AI notes
    llm_provider: Literal["anthropic", "ollama", "fake"] = "anthropic"
    incremental_model: ModelId = "claude-opus-5-5"
    final_model: ModelId = "claude-opus-5-5"
    # Local models through Ollama (M22): loopback only, never a cloud fallback
    ollama_url: LoopbackUrl = DEFAULT_OLLAMA_URL
    ollama_incremental_model: LocalModelId = ""
    ollama_final_model: LocalModelId = ""
    notes_interval_seconds: float = Field(default=90, ge=15, le=3600)
    notes_min_new_words: int = Field(default=150, ge=0, le=10_000)
    default_template_id: str = "general"
    # Retention (None = keep forever)
    keep_raw_audio: bool = False
    audio_retention_days: int | None = Field(default=7, ge=1, le=3650)
    meeting_retention_days: int | None = Field(default=None, ge=1, le=36500)
    # Meeting end (M17): ask when a meeting seems over, stop if nobody answers
    end_detection: bool = True
    end_silence_minutes: Literal[5, 10, 15, 30] = 10
    end_countdown_minutes: Literal[1, 2, 5] = 2
    # Recurring topics (M18): label each meeting with its topics after the summary
    find_topics: bool = True
    # Upcoming meetings (M19): read the Mac's Calendar; no ids = every calendar
    calendar_enabled: bool = False
    calendar_ids: list[CalendarId] = Field(default=[], max_length=500)
    # Start reminders (M20): ask to record when a calendar meeting starts
    start_reminders: bool = True
    reminder_lead_minutes: Literal[0, 1, 2, 5] = 1
    # Connections (M21): let MCP apps (Claude Desktop, Claude Code) read finished meetings
    mcp_enabled: bool = False
    mcp_transcripts: bool = False
    # Appearance
    theme: Theme = "system"

    def live_model(self) -> str:
        """The model for live notes and quick calls, for the chosen provider."""
        if self.llm_provider == "ollama":
            return self.ollama_incremental_model or self.ollama_final_model
        return self.incremental_model

    def summary_model(self) -> str:
        """The model for the summary, chat, drafts, briefs and topics."""
        if self.llm_provider == "ollama":
            return self.ollama_final_model or self.ollama_incremental_model
        return self.final_model


class SettingsView(BaseModel):
    values: UserSettings
    locked: list[str] = Field(description="Fields set by the environment; read-only in the UI")


class CredentialStatus(BaseModel):
    provider: str
    configured: bool
    source: Literal["keychain", "environment", "none"]


class CredentialIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    api_key: Annotated[str, StringConstraints(strip_whitespace=True, min_length=8, max_length=512)]
