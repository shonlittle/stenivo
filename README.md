# Stenivo

**Be present. I'll take notes.**

Stenivo is a local-first AI meeting assistant for macOS. It listens to virtual
and in-person meetings, transcribes them in real time, and builds organised
notes — decisions, action items, open questions, risks — while you focus on
the conversation. No bot joins your call.

> **Project status:** early development. Recording, live local transcription,
> the live meeting screen, incremental AI notes, the post-meeting summary and
> exports work; the meeting history and settings screens are next. See
> [PLAN.md](PLAN.md) and [ARCHITECTURE.md](ARCHITECTURE.md).

## Features (Phase 1 scope)

- Three recording modes: **virtual meeting** (mic + system audio),
  **in-person** (mic), **system audio only** (webinars, lectures).
- Device selection, live level meters, start / pause / resume / stop,
  recording timer and a persistent recording indicator.
- Real-time transcription with interim and final text, timestamps, and
  source-based speaker labels ("Me" / "Others"); generic labels when identity
  is unknown — Stenivo never guesses names.
- Incremental AI notes: executive summary, discussion points, decisions,
  action items (owner/due only when explicitly stated), open questions, risks,
  follow-ups — each linked to the transcript lines that support it.
- Your own notes alongside the AI notes, never overwritten.
- Post-meeting summary, consolidation and deduplication.
- Searchable meeting history; export to Markdown, plain text, JSON, or clipboard.
- Light and dark themes.

## Privacy

- Recording only starts when you press **Start**, with a consent reminder.
- Meetings are stored locally in `~/Library/Application Support/Stenivo/`.
- Raw audio is not kept unless you enable it.
- Local transcription is the default; any external provider is labelled
  **External** in the UI and recorded on each meeting.
- API keys live in the macOS Keychain, never in files or logs.
- Conversation content is not written to logs.
- Delete any meeting and all its data at any time.

Recording laws differ by jurisdiction. Tell participants when you record.

## Requirements

- macOS 14+ on Apple Silicon (Intel likely works; untested)
- Python 3.12 and [uv](https://docs.astral.sh/uv/) (`brew install uv`)
- Node.js 20+
- [BlackHole 2ch](https://existential.audio/blackhole/) for system-audio capture
  (`brew install blackhole-2ch`) — a native capture helper that removes this
  requirement is planned (Phase 1.5)
- An Anthropic API key for AI notes (transcription works offline)

## Installation

```bash
git clone <repo-url> stenivo && cd stenivo
```

```bash
./scripts/setup.sh
```

```bash
./scripts/dev.sh
```

`dev.sh` runs the backend with auto-reload and the Vite dev server; open
<http://127.0.0.1:5173>. To run it the way a user would (UI built once and
served by the backend on <http://127.0.0.1:8765>):

```bash
./scripts/start.sh
```

Enter your Anthropic API key under **Settings ▸ AI notes**. It is stored in
the macOS Keychain and never shown again. `ANTHROPIC_API_KEY` in a local
`.env` (see `.env.example`) also works and takes precedence.

### System audio setup (BlackHole)

1. Open **Audio MIDI Setup** (`/Applications/Utilities`).
2. Click **+** ▸ **Create Multi-Output Device**; tick your speakers/headphones
   **and** BlackHole 2ch.
3. Right-click it ▸ **Use This Device For Sound Output**.
4. In your meeting app set the speaker to *Same as System*.
5. In Stenivo choose **BlackHole 2ch** as the system-audio device (auto-selected
   when present).

If Stenivo hears no system audio for 20 seconds after you start, it shows a
banner explaining what to check.

### Checking your audio setup

```bash
uv run stenivo-audio-check --mode virtual --seconds 15
```

This lists input devices, records for 15 seconds and shows live levels and
detected speech for each source. Nothing is transcribed or sent anywhere; add
`--save DIR` to keep the audio as FLAC files.

### Speech model (local transcription)

Transcription runs on your Mac with Whisper. The model (about 140 MB for
`base`) is downloaded once, only when you ask: from **Settings ▸
Transcription** (where you can also pick a smaller or more accurate size) or
with

```bash
uv run stenivo-transcribe-check --prepare --mode virtual --seconds 30
```

which then transcribes live speech in the terminal. Nothing is saved or sent
anywhere by this check.

### Trying the UI without microphones

```bash
STENIVO_AUDIO_BACKEND=synthetic STENIVO_STT_PROVIDER=fake STENIVO_LLM_PROVIDER=fake ./scripts/dev.sh
```

Generated audio, a stand-in transcriber and placeholder AI notes and summary, so you can
click through a whole meeting without speaking, downloading a model or an API
key. Leave out `STENIVO_LLM_PROVIDER=fake` to get real AI notes from Claude
(needs `ANTHROPIC_API_KEY`).

### Microphone permission

macOS asks for microphone access the first time you record. While running
from source, the permission belongs to your terminal or IDE. If recording
fails with a permission error, enable it in **System Settings ▸ Privacy &
Security ▸ Microphone**.

## Configuration

Most settings are in the app (**Settings**). Environment variables for
development are documented in [.env.example](.env.example).

| Setting | Default |
|---|---|
| Transcription | Local Whisper (`base`) |
| AI notes model | `claude-opus-5-5` (configurable) |
| Notes refresh | every 90 s with ≥ 150 new words |
| Raw audio | not kept (when kept: deleted after 7 days) |
| Meeting retention | keep forever |

Past meetings are under **Meeting History**: search them, open one to read the
summary, transcript and notes, match speaker labels to participants, export
or delete it.

## Development

See [CLAUDE.md](CLAUDE.md) for conventions and [ARCHITECTURE.md](ARCHITECTURE.md)
for the design. Common commands:

```bash
uv run pytest
```

```bash
uv run ruff check . && uv run pyright
```

```bash
cd frontend && npm run lint && npm run typecheck && npm test
```

## Acknowledgements

Audio capture, segmentation and dual-source speaker attribution are adapted
from the author's earlier Interview Assistant project.

## License

See [LICENSE](LICENSE).
