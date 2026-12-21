"""Settings the user can change in the app.

Each value resolves as: environment (locked) > saved in SQLite > default.
A value set in the environment cannot be changed from the UI, which shows it
as locked, so a developer's ``.env`` always wins.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

ModelId = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9.\-]{1,99}$")]
Theme = Literal["system", "light", "dark"]
CalendarId = Annotated[str, StringConstraints(min_length=1, max_length=300)]


class UserSettings(BaseModel):
    """Editable settings. Field names match ``stenivo.config.Settings`` where shared."""

    model_config = ConfigDict(extra="forbid")

    # Audio
    mic_device_name: str | None = None
    system_device_name: str | None = None
    system_device_hint: str = "blackhole"
    echo_gate_seconds: float = Field(default=0.5, ge=0, le=5)
    # Transcription
    stt_provider: Literal["local", "cloud", "fake"] = "local"
    whisper_model: Literal["tiny", "base", "small", "medium", "large-v3"] = "small"
    voice_separation: bool = True  # in-person meetings: Speaker 1, Speaker 2, …
    # AI notes
    llm_provider: Literal["anthropic", "fake"] = "anthropic"
    incremental_model: ModelId = "claude-opus-5-5"
    final_model: ModelId = "claude-opus-5-5"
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
