# Interview Assistant — Reuse Analysis

Source: `../interview-assistant` (read-only reference; analysed at commit `400db0c`).
Nothing from that repository's Git history, credentials, personal data or
transcripts is copied into Stenivo.

## 1. What it is

A single-user macOS tool that listens to a video interview and suggests answers.
~1,900 lines of Python plus a single 980-line HTML/JS page. No tests.

| Layer | Implementation |
|---|---|
| Runtime | Python 3.11/3.12, `venv` + `pip`, `requirements.txt` with exact pins |
| Web server | Flask 3.0, threaded dev server on `127.0.0.1:5001`, module-level globals |
| Frontend | `templates/index.html` — vanilla JS, inline CSS, 1 s polling of `/api/updates` |
| Legacy UI | `src/gui.py` + `src/main.py` — Tkinter always-on-top window (superseded by web UI) |
| Audio | `sounddevice` (PortAudio) `InputStream` callback → `queue.Queue` of float32 chunks |
| System audio | BlackHole 2ch virtual device + user-built Multi-Output Device |
| Segmentation | RMS silence detection (`UtteranceSegmenter`) |
| STT | `openai-whisper` (PyTorch 2.2), local, batch per utterance, `fp16=False`, English only |
| LLM | `anthropic` SDK 0.39, synchronous `messages.create`, model from env |
| Config | `Config` class reading env vars at import time (`python-dotenv`, `override=True`) |
| Logging | `print()` — including full transcript text and `[DEBUG]` lines |
| Persistence | None. Events held in an in-memory list capped at 500 |

## 2. Module inventory and verdicts

| Module | Purpose | Verdict for Stenivo |
|---|---|---|
| `src/audio_capture.py` | `AudioCapture`: device listing, device selection by name hint, `InputStream` callback → queue, last-active timestamp | **Reuse (port + harden).** Keep callback→queue design and `input_channels()`. Add: level metering, device-loss detection/reconnect, bounded queue, thread→asyncio bridge, injectable config, `logging` instead of `print`. |
| `src/segmenter.py` | `UtteranceSegmenter`: drops leading silence, ends utterance after N s silence, caps max length, min-length filter | **Reuse almost verbatim.** Only change: take parameters in the constructor instead of reading global `Config`; track sample offsets so segments get timestamps. |
| `src/live_listener.py` | Dual-source live mode: one segmenter thread per source, priority queue, single transcription worker, echo gate, "no system audio" watchdog, event feed | **Reuse the patterns, rewrite the class.** Keep: per-source threads, source-based speaker labels, echo gate (`LIVE_ECHO_GATE_SECONDS`), silence watchdog with "Multi-Output Device" guidance. Drop: question detection, auto-response, LeetCode mute, in-memory event list (replaced by event bus + WebSocket + SQLite). Change: `stop()` currently **discards** queued utterances — Stenivo must drain them. |
| `src/transcription.py` | `Transcriber`: loads Whisper, `transcribe_sync()`, filler-word filter, model lock | **Reuse as the first local provider**, behind a `TranscriptionProvider` interface. Replace `openai-whisper`+PyTorch with `faster-whisper` (CPU int8, segment timestamps, no torch). Keep the short-utterance/filler filter idea. Drop the legacy queue/`add_audio_chunk` push-to-talk path. |
| `src/ai_responder.py` | Interview answer prompt, sentence trimming, LeetCode solver, résumé document loading, `_describe_error()` | **Mostly discard.** Keep `_describe_error()` (readable API error for the UI). Everything else is interview-specific. Replace with `LLMProvider` + structured (Pydantic) outputs. |
| `src/leetcode.py` | Read a coding problem aloud → solution | **Discard.** Interview-specific. The "transcribe in background while recording, finish on stop" flow is the same idea Stenivo uses for finalization. |
| `app.py` | Flask routes: devices, push-to-talk record, generate response, live start/stop/status, LeetCode, poll updates | **Reuse ideas only.** `/api/devices` shape and the "selected device by hint" behaviour carry over. Global-state routes, `time.sleep` polling, push-to-talk are replaced. |
| `templates/index.html` | Sidebar device pickers, status, audio warning banner, chat cards, minimal markdown renderer | **Reuse UX ideas only** (device pickers with BlackHole auto-select, persistent audio-warning banner, compact layout). Rebuilt in React + TypeScript. Hand-rolled `formatMarkdown` is replaced by a vetted renderer. |
| `src/gui.py`, `src/main.py`, `run.sh` | Tkinter UI | **Discard.** |
| `src/config.py` | Env-driven settings | **Replace** with `pydantic-settings` + SQLite-backed user settings + Keychain secrets. Keep the well-commented tuning knobs and their defaults (silence RMS 0.01, silence 1.2 s, min 0.8 s, max 45 s, echo gate 0.5 s, no-audio 20 s / lost 90 s). |
| `setup.sh`, `start_web.sh` | venv creation, BlackHole install prompt, Multi-Output instructions | **Reuse content** (BlackHole/Multi-Output guidance, "prefer python3.12" logic) in Stenivo's `scripts/setup.sh` and README. |
| `README.md` §Installation | BlackHole + Multi-Output Device walkthrough, troubleshooting | **Reuse text** (adapted) in Stenivo README. |

## 3. Interview-specific functionality that must NOT carry over

- Question detection (`looks_like_question`, `QUESTION_STARTERS`) and auto-response generation.
- Interview answer system prompt, `[1]/[2]/[3]` tagging, sentence-limit trimming.
- LeetCode mode (listener, solver prompt, mic muting).
- Résumé/`documents/` loading into prompts; `documents-templates/`.
- "Interviewer"/"You" naming (Stenivo uses neutral source labels).
- Voice enrollment / voice profiles — Stenivo does no voice enrollment in Phase 1.
- Push-to-talk recording endpoint and Tkinter GUI.
- Any personal documents, local data or credential files.

## 4. Weaknesses to correct rather than copy

1. **Transcript text is logged** (`print(f"[{speaker}]: {text}")`, `[TRANSCRIBED]`, `[DEBUG] Got transcription`). Stenivo must never log conversation content by default.
2. **API key read from a plaintext env file.** Stenivo stores keys in the macOS Keychain.
3. **No persistence** — a crash loses everything. Stenivo persists each finalized segment immediately.
4. **Stop discards pending audio** — acceptable for interview hints, unacceptable for meeting records.
5. **No device-loss handling** — `sounddevice` status flags are only printed; unplugging a headset silently stalls.
6. **Unbounded `queue.Queue`** in `AudioCapture` — a slow transcriber grows memory without limit over a long meeting.
7. **Global mutable state + polling** in Flask; no request validation.
8. **Stale dependencies** (`anthropic 0.39`, `torch 2.2.2`, `numpy 1.26`, `flask 3.0.0`); torch pin blocks Python ≥ 3.13.
9. **No tests**, no linting, no type checking.
10. Single global Whisper lock serializes both sources; acceptable, but must be explicit and measured.

## 5. Proven, non-obvious lessons worth preserving

- sounddevice delivers **float32 in [-1, 1]**; the legacy int16 silence threshold (500) never fires. Use RMS ≈ 0.01.
- BlackHole is stereo; some meeting apps play on one channel. **Capture both channels and downmix.**
- On speakers (no headphones) the mic hears the remote side. An **echo gate** that suppresses mic audio for ~0.5 s after system-audio activity removes most duplicates; set 0 with headphones.
- Most "no audio" bug reports are routing mistakes. A **silence watchdog** (20 s after start, 90 s mid-call) with concrete fix-it text is very effective.
- Transcribe the remote source first (priority queue) so the user's own chatter never delays others' lines.
- Whisper hallucinates short words on near-silence ("you", "uh"); filter one-word outputs from a stop list.
- `load_dotenv(override=True)` avoids an empty exported `ANTHROPIC_API_KEY` shadowing `.env`.
- `pip install --no-build-isolation` was needed for `openai-whisper`; moving to `faster-whisper` removes that.
