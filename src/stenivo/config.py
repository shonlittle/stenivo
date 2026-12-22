"""Application settings.

Precedence (highest first): process environment, ``.env`` file, defaults.
User-editable settings stored in SQLite are layered on top of these in M1.

Audio defaults come from the Interview Assistant, where they were tuned on
real calls (see docs/interview-assistant-analysis.md §5).
"""

from __future__ import annotations

import ipaddress
import os
import secrets
from pathlib import Path
from typing import Literal

from platformdirs import user_data_dir
from pydantic import AliasChoices, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

APP_NAME = "Stenivo"

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR"]


def default_data_dir() -> Path:
    """``~/Library/Application Support/Stenivo`` on macOS."""
    return Path(user_data_dir(APP_NAME, appauthor=False))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="STENIVO_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
    )

    # --- Server -------------------------------------------------------------
    host: str = "127.0.0.1"
    port: int = Field(default=8765, ge=1, le=65535)
    # Per-launch bearer token. Generated when not supplied; the dev script
    # supplies one so the Vite dev server can share it.
    session_token: SecretStr = Field(default_factory=lambda: SecretStr(secrets.token_urlsafe(32)))
    # Built frontend served by the backend in non-dev runs.
    frontend_dist: Path = Path(__file__).resolve().parents[2] / "frontend" / "dist"

    # --- Storage ------------------------------------------------------------
    data_dir: Path = Field(default_factory=default_data_dir)

    # --- Privacy / logging --------------------------------------------------
    log_level: LogLevel = "INFO"
    log_content: bool = False

    # --- Credentials --------------------------------------------------------
    # "memory" keeps keys only for this run (tests, throwaway dev sessions).
    secret_store: Literal["keychain", "memory"] = "keychain"  # noqa: S105
    # Dev fallback; a key saved in Settings (Keychain) takes precedence.
    anthropic_api_key: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices("ANTHROPIC_API_KEY", "STENIVO_ANTHROPIC_API_KEY"),
    )

    # --- Transcription ------------------------------------------------------
    stt_provider: Literal["local", "cloud", "fake"] = "local"
    whisper_model: str = "small"
    # Threads per Whisper call (0 = CTranslate2's default, one per core up to 4).
    whisper_threads: int = Field(default=0, ge=0, le=16)
    # Candidate wordings compared for final lines (1 = greedy); interims stay greedy.
    whisper_beam_size: int = Field(default=5, ge=1, le=10)
    # auto: Apple GPU on Apple silicon (falls back to the CPU), else CPU.
    whisper_device: Literal["auto", "cpu", "mps"] = "auto"
    interim_interval_seconds: float = Field(default=1.5, ge=0)
    # In-person meetings: tell voices apart (Speaker 1, Speaker 2, …).
    voice_separation: bool = True
    # local: the downloaded voice model; fake: pitch-based, for demos and tests.
    speaker_embedder: Literal["local", "fake"] = "local"
    # Voiceprint similarity above which two stretches count as one voice.
    speaker_threshold: float = Field(default=0.3, ge=0.0, le=1.0)

    # --- LLM ----------------------------------------------------------------
    llm_provider: Literal["anthropic", "ollama", "fake"] = "anthropic"
    incremental_model: str = "claude-opus-5-5"
    final_model: str = "claude-opus-5-5"
    # Local models (M22): checked as loopback-only by UserSettings.
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_incremental_model: str = ""
    ollama_final_model: str = ""
    notes_interval_seconds: float = Field(default=90, gt=0)
    notes_min_new_words: int = Field(default=150, ge=0)

    # --- Audio --------------------------------------------------------------
    # "synthetic" replaces devices with generated speech-like audio (demos, e2e tests).
    audio_backend: Literal["device", "synthetic"] = "device"
    # With the synthetic backend: loop <dir>/mic.wav and <dir>/system.wav
    # instead of generated tones (the soak test uses recorded speech).
    synthetic_audio_dir: Path | None = None
    # With the synthetic backend: talk for this long, then go quiet (end-detection tests).
    synthetic_talk_seconds: float | None = Field(default=None, gt=0)
    system_device_hint: str = "blackhole"
    # System audio without BlackHole (M10): the stenivo-tap helper on macOS 14.4+.
    system_audio_tap: bool = True
    tap_helper: Path = (
        Path(__file__).resolve().parents[2] / "native/stenivo-tap/.build/release/stenivo-tap"
    )
    sample_rate: int = 16000
    silence_rms: float = Field(default=0.01, gt=0)
    silence_seconds: float = Field(default=1.2, gt=0)
    min_utterance_seconds: float = Field(default=0.8, ge=0)
    max_utterance_seconds: float = Field(default=45, gt=0)
    # After this much speech, a pause of soft_silence_seconds also ends a line.
    soft_max_utterance_seconds: float = Field(default=6, gt=0)
    soft_silence_seconds: float = Field(default=0.5, gt=0)
    echo_gate_seconds: float = Field(default=0.5, ge=0)
    no_audio_warning_seconds: float = Field(default=20, gt=0)
    audio_lost_warning_seconds: float = Field(default=90, gt=0)
    keep_raw_audio: bool = False
    # Ask macOS not to idle-sleep while recording (``caffeinate -i``).
    prevent_sleep: bool = True

    # --- Meeting end (M17) --------------------------------------------------
    # A macOS notification when Stenivo asks whether the meeting has ended.
    notify_meeting_end: bool = True
    # Shortens every end-detection wait (silence, countdown); tests only.
    end_timing_scale: float = Field(default=1.0, gt=0, le=1)

    # --- Recurring topics (M18) ---------------------------------------------
    # Label each meeting with its topics after the summary (also a user setting).
    find_topics: bool = True

    # --- Upcoming meetings (M19) ---------------------------------------------
    # eventkit: the Mac's Calendar; fake: two demo events (demo, e2e tests); off: none.
    calendar: Literal["eventkit", "fake", "off"] = "eventkit"
    # Show the Upcoming list (also a user setting, off until the user turns it on).
    calendar_enabled: bool = False

    @field_validator("host")
    @classmethod
    def _loopback_only(cls, value: str) -> str:
        """Meeting data must never be served beyond this machine."""
        if value == "localhost":
            return value
        try:
            is_loopback = ipaddress.ip_address(value).is_loopback
        except ValueError as exc:
            raise ValueError(f"host must be a loopback address, got {value!r}") from exc
        if not is_loopback:
            raise ValueError(f"host must be a loopback address, got {value!r}")
        return value

    @field_validator("data_dir", "frontend_dist", "synthetic_audio_dir", "tap_helper")
    @classmethod
    def _expand(cls, value: Path | None) -> Path | None:
        return value.expanduser() if value is not None else None

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def secret_values(self) -> list[str]:
        """Every configured secret, for the log redaction filter."""
        values = [self.session_token.get_secret_value()]
        if self.anthropic_api_key is not None:
            values.append(self.anthropic_api_key.get_secret_value())
        return [v for v in values if v]


def ensure_data_dirs(settings: Settings) -> None:
    """Create private (0700) data directories if missing."""
    for path in (settings.data_dir, settings.logs_dir):
        path.mkdir(parents=True, exist_ok=True)
        os.chmod(path, 0o700)
