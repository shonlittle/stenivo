"""Recording session state machine (ARCHITECTURE §8) and session API models."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from stenivo.domain.enums import MeetingStatus as S
from stenivo.domain.enums import RecordingMode
from stenivo.domain.imports import ImportView
from stenivo.domain.user_settings import BundleId

Action = Literal[
    "start",
    "pause",
    "resume",
    "stop",
    "finish",
    "complete",
    "fail",
    "import",
    "imported",
    "discard",
]

#: (current status, action) -> next status. Anything else is refused.
TRANSITIONS: dict[tuple[S, Action], S] = {
    (S.DRAFT, "start"): S.RECORDING,
    (S.INTERRUPTED, "start"): S.RECORDING,  # resume recording after a crash
    (S.RECORDING, "pause"): S.PAUSED,
    (S.PAUSED, "resume"): S.RECORDING,
    (S.RECORDING, "stop"): S.FINALIZING,
    (S.PAUSED, "stop"): S.FINALIZING,
    (S.INTERRUPTED, "finish"): S.FINALIZING,  # finish without recording more
    (S.NEEDS_ATTENTION, "finish"): S.FINALIZING,  # retry finalization
    (S.FINALIZING, "complete"): S.COMPLETED,
    (S.FINALIZING, "fail"): S.NEEDS_ATTENTION,
    (S.DRAFT, "import"): S.IMPORTING,
    (S.IMPORTING, "imported"): S.FINALIZING,
    (S.IMPORTING, "discard"): S.DRAFT,  # cancelled: deleted right after
}

ACTION_LABELS: dict[Action, str] = {
    "start": "start recording",
    "pause": "pause",
    "resume": "resume",
    "stop": "stop",
    "finish": "finish",
    "complete": "complete",
    "fail": "fail",
    "import": "import",
    "imported": "finish importing",
    "discard": "cancel importing",
}


class InvalidTransitionError(Exception):
    def __init__(self, status: S, action: Action) -> None:
        super().__init__(f"Cannot {ACTION_LABELS[action]} a meeting that is {status.value}")
        self.status = status
        self.action = action


def next_status(status: S, action: Action) -> S:
    try:
        return TRANSITIONS[(status, action)]
    except KeyError:
        raise InvalidTransitionError(status, action) from None


#: Transitions the app makes itself: post-meeting processing and imports.
INTERNAL_ACTIONS: frozenset[Action] = frozenset(
    {"complete", "fail", "import", "imported", "discard"}
)


def allowed_actions(status: S, mode: str | None = None) -> list[Action]:
    """What the user can do next (internal transitions are left out)."""
    never = {"start"} if mode == RecordingMode.IMPORTED else set[Action]()
    return [
        action
        for (current, action) in TRANSITIONS
        if current is status and action not in INTERNAL_ACTIONS and action not in never
    ]


# ------------------------------------------------------------------ API models


class StartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mic_device: str | None = Field(default=None, max_length=200)
    system_device: str | None = Field(default=None, max_length=200)
    # "This Mac" only (M23): a bundle ID records that app, "" everything; None
    # uses the app chosen last time if it is using audio.
    system_app: BundleId | Literal[""] | None = None
    echo_gate_seconds: float | None = Field(default=None, ge=0, le=5)
    # In person: how many people will talk, if the user says (helps voice separation).
    expected_speakers: int | None = Field(default=None, ge=1, le=10)


class SourceWarning(BaseModel):
    code: str
    message: str


class SourceView(BaseModel):
    source: str
    state: str
    device_name: str | None
    app: str | None = Field(default=None, description="The only app recorded, by name (M23)")
    warnings: list[SourceWarning] = []


class TranscriptionView(BaseModel):
    provider: str | None
    is_local: bool
    state: Literal["ok", "degraded", "idle"]
    message: str | None = None


class EndCheckView(BaseModel):
    """Stenivo asked whether the meeting has ended (M17, D47)."""

    reason: Literal["silence", "farewell"]
    seconds_left: float = Field(description="Until the recording stops by itself")
    silent_seconds: float = Field(description="Since anyone last spoke")


class KeepRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # "Don't ask in this meeting": no more questions until it stops.
    stop_asking: bool = False


class SessionSnapshot(BaseModel):
    meeting_id: str
    status: S
    mode: str
    live: bool = Field(description="Audio is being captured by this app right now")
    elapsed_ms: int
    allowed_actions: list[Action]
    sources: list[SourceView] = []
    transcription: TranscriptionView | None = None
    attention: str | None = Field(
        default=None, description="Why the meeting needs attention (status needs_attention)"
    )
    end_check: EndCheckView | None = None
    end_detection: bool = Field(
        default=False, description="This recording asks when the meeting seems over"
    )
    importing: ImportView | None = Field(
        default=None, description="How far the import is (status importing, M24)"
    )
    seq: int = 0
