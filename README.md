# Stenivo

**Be present. I'll take notes.**

Stenivo is a local-first AI meeting assistant for macOS. It listens to virtual
and in-person meetings, transcribes them in real time, and builds organised
notes — decisions, action items, open questions, risks — while you focus on
the conversation. No bot joins your call.

> **Project status:** Phase 1 feature-complete, pre-release. Runs from a source
> checkout as a desktop window or in the browser. See [PLAN.md](PLAN.md) and
> [ARCHITECTURE.md](ARCHITECTURE.md).

## Features (Phase 1 scope)

- Three recording modes: **virtual meeting** (mic + system audio),
  **in-person** (mic), **system audio only** (webinars, lectures).
- **Import a recording**: make a meeting from a file you already have, such as
  a phone memo (`m4a`, `mp3`, `wav`, `aiff`, `flac`, `ogg`, `opus`, or the
  sound of an `mp4` or `mov`; up to 6 hours and 2 GB). It is transcribed in
  the background on this Mac with voices told apart, then gets the same notes
  and summary. Quiet and noisy files are levelled first. A live recording
  always comes first, and an import that was interrupted continues when you
  open Stenivo again. See *Import a recording* on New meeting.
- Device selection, live level meters, start / pause / resume / stop,
  recording timer and a persistent recording indicator.
- Real-time transcription with interim and final text, timestamps, and
  source-based speaker labels ("Me" / "Others"); in person, each voice gets
  its own label (Speaker 1, Speaker 2, …) from a small voice model on this
  Mac ([docs/voice-separation.md](docs/voice-separation.md)). Stenivo never
  guesses names: you match labels to people.
- **Names and terms**: list the people, products and companies the transcript
  should spell right (Settings > Transcription, up to 40). A meeting's
  participants are added for you. The words are hints for the speech model on
  this Mac; the list isn't sent to the AI provider.
- Incremental AI notes: executive summary, discussion points, decisions,
  action items (owner/due only when explicitly stated), open questions, risks,
  follow-ups — each linked to the transcript lines that support it.
- **Meeting templates**: each meeting type has its own notes — a job
  interview collects strengths shown, concerns and questions to follow up; a
  stand-up collects progress and blockers. The New meeting form shows the
  template the type picks and lets you choose another. Make your own on the
  Templates page by duplicating one and editing its sections; a meeting keeps
  the template it started with, so editing a template never changes old notes.
- **Action items** across all your meetings on one page: filter by owner,
  meeting type, dates and due date; tick one done here or on its meeting. A
  deadline said in the meeting ("by Friday", "18 Dec") becomes a date when it
  is unambiguous; a task repeated word for word in several meetings is listed
  once.
- **Follow-up drafts**: after a meeting, one click writes the follow-up email
  (decisions, action items with owners and dates) from its summary and notes.
  Add an instruction like "for the client, more formal", edit it, then copy
  it or open it in your mail app. Stenivo never sends anything itself.
- **Prep briefs**: *Save for later* on New meeting keeps a meeting ready
  without recording. Its *Prep* tab gathers what is still open from earlier
  meetings with the same people or in the same series ("Weekly sync #12" and
  "#13"): open action items (overdue first), decisions and open questions,
  plus an AI-written "pick up from last time" with a suggested agenda, each
  point linked to the meetings it comes from. Leave out a meeting that isn't
  relevant; press *Start recording* when the meeting begins.
- **Recurring topics**: after each meeting Stenivo labels it with its main
  topics (a migration, a hire, a client renewal), reusing the topics it
  already knows. The *Topics* page lists the subjects that came up in two or
  more meetings; a topic's page shows every meeting about it with what was
  decided, asked and assigned (action items with their current status).
  Rename, merge or delete topics, add or remove one on a meeting (a removed
  topic stays removed), and filter Meeting History by topic. *Find topics*
  labels meetings recorded before this feature, one at a time.
- **Upcoming meetings from your calendar**: turn on *Show upcoming meetings
  from Calendar* (Settings > Calendar) and New meeting lists today's and
  tomorrow's events from the Mac's Calendar app — whatever accounts you added
  there (iCloud, Google, Exchange), with no sign-in. Pick one to fill the
  title and the invited people with their emails, so the Prep tab and
  follow-up drafts know who's coming; the meeting's Details tab shows the
  scheduled time and *Join* opens the Zoom, Meet, Teams or Webex link.
  Read-only: Stenivo never changes your calendar; besides the title and people
  you save, it keeps only the event's times and video link, never the event
  notes, and nothing starts by itself.
- **Reminds you to record**: with the calendar on, a minute before a meeting
  with other people (or a video link) starts, Stenivo asks "Record this
  meeting?" — a notification that doesn't show the title or names, the
  window to the front in the desktop app, and a banner on every page with
  *Record*, *Join and record* (also opens the video link) and *Not this one*.
  It never records on its own, the consent reminder still comes first, and a
  meeting you saved for later from that event is the one that starts. Turn it
  off or change the lead time in Settings > Calendar.
- **Stops a meeting you forgot to stop**: after goodbyes and a minute of
  quiet, or 10 minutes with nobody speaking, Stenivo asks "Has the meeting
  ended?" (in the desktop app the window comes to the front and a
  notification shows). Answer *Keep recording* or *Stop now*; if nobody
  answers within 2 minutes it stops the recording and writes the summary as
  usual. Change the waits, or turn it off, in Settings > Meeting end, or for
  one meeting with *Don't ask in this meeting*.
- Your own notes alongside the AI notes, never overwritten.
- **Ask** a meeting, live or afterwards ("What did we decide about pricing?"):
  answers come only from its transcript and link to the lines they rest on;
  when the meeting didn't cover something, Stenivo says so instead of guessing.
- **Ask your meetings** ("What did we decide about pricing last month?"):
  Stenivo searches all your finished meetings, reads the best matches and
  answers with links that open each meeting at the line it cites. Narrow it by
  date or meeting type; conversations are kept so you can come back to them.
- **Use your meetings in Claude**: turn on Settings > Connections and Claude
  Desktop, Claude Code or another MCP app can search your finished meetings
  and read their summaries, notes, action items and topics (and transcripts,
  if you allow them), citing each meeting by title and date. Read-only, off
  until you turn it on, and it works whether or not Stenivo is open.
- **Keep the AI on your Mac**: choose *On this Mac (Ollama)* under Settings >
  AI notes and every summary, note, answer, draft, brief and topic is written
  by a local model through [Ollama](https://ollama.com). With local
  transcription, nothing about the meeting leaves the Mac. Slower and less
  accurate than Claude; it never falls back to the cloud.
- Post-meeting summary, consolidation and deduplication.
- Searchable meeting history; export to Markdown, plain text, JSON, or clipboard.
- Light and dark themes.

## Privacy

- Recording only starts when you press **Start**, with a consent reminder.
- Meetings are stored locally in `~/Library/Application Support/Stenivo/`.
- Raw audio is not kept unless you enable it.
- An imported file is copied into Stenivo's folder while it is transcribed. The
  copy is deleted afterwards, unless you keep raw audio, or when you cancel.
  Your own file is only read.
- Local transcription is the default; any external provider is labelled
  **External** in the UI and recorded on each meeting.
- API keys live in the macOS Keychain, never in files or logs.
- Conversation content is not written to logs.
- With **On this Mac (Ollama)** chosen for AI notes, notes, summaries, chat,
  drafts, briefs and topics are written by Ollama on this Mac. Stenivo only
  talks to an Ollama address on this Mac (127.0.0.1 or localhost), and if
  Ollama isn't running the feature waits: nothing is sent to Anthropic
  instead. The Anthropic items below apply only when Claude is chosen.
- Questions you **Ask** about a meeting are sent to Anthropic together with
  that meeting's transcript and notes. The questions and answers are kept with
  the meeting until you clear the chat or delete the meeting; they are not
  included in exports.
- Questions on the **Ask** page are sent to Anthropic twice: once to plan the
  search (the question and the recent conversation), then with the matching
  parts of up to 12 meetings (titles, dates, participants, summaries and the
  matching transcript lines). The search itself runs on your Mac. Conversations
  are kept until you delete them and are never logged.
- With **Connections** turned on, an MCP app you connected (Claude Desktop,
  Claude Code) can read your finished meetings, and what it reads goes on to
  that app's AI provider. Transcripts are shared only if you also turn on
  *Include transcripts*. Drafts and meetings still recording are never shown,
  nothing can be changed, and turning it off stops access at once.
- Delete any meeting and all its data at any time.

Recording laws differ by jurisdiction. Tell participants when you record.

## Requirements

- macOS 14+ on Apple Silicon (Intel likely works; untested)
- Python 3.12 and [uv](https://docs.astral.sh/uv/) (`brew install uv`)
- Node.js 20+
- For call audio: macOS 14.4+ with Xcode or the Command Line Tools (Swift
  builds the small capture helper), **or** [BlackHole 2ch](https://existential.audio/blackhole/)
  (`brew install blackhole-2ch`) on older macOS
- For AI notes, an Anthropic API key, **or** [Ollama](https://ollama.com) with
  a model you pulled, to keep notes on the Mac (transcription works offline)

## Installation

```bash
git clone <repo-url> stenivo && cd stenivo
```

```bash
./scripts/setup.sh
```

### Running Stenivo

As a desktop window (recommended):

```bash
uv run stenivo-app
```

Or build a double-clickable **Stenivo.app** for this checkout (in `dist/`;
drag it to the Dock or Applications). Rebuild it after pulling changes:

```bash
./scripts/build-macos-app.sh
```

In a browser tab instead, on <http://127.0.0.1:8765>:

```bash
./scripts/start.sh
```

For development, `dev.sh` runs the backend with auto-reload and the Vite dev
server on <http://127.0.0.1:5173>:

```bash
./scripts/dev.sh
```

The desktop window can stay **on top** of other windows (pin button at the
bottom of the sidebar), which helps beside a video call; in a narrow window
the sidebar folds into icons. Closing the window while recording asks first;
the meeting is kept and can be resumed or finished.

Enter your Anthropic API key under **Settings ▸ AI notes**. It is stored in
the macOS Keychain and never shown again. `ANTHROPIC_API_KEY` in a local
`.env` (see `.env.example`) also works and takes precedence.

### Local AI notes with Ollama

1. Install [Ollama](https://ollama.com) and start it.
2. Pull a model in a terminal, for example `ollama pull <model>`. Stenivo
   doesn't download or choose models; bigger models write better notes but
   need more memory and time.
3. In **Settings ▸ AI notes**, choose **On this Mac (Ollama)**, check that it
   says Ollama is running, and pick the model for live notes and (optionally)
   another for the summary, chat and drafts.

Stenivo talks to Ollama at `http://127.0.0.1:11434` by default; another
address must also be on this Mac. Each meeting records which provider wrote
its notes. To go back, choose **Anthropic Claude** again.

### System audio (call audio)

On macOS 14.4 or later Stenivo records what your Mac plays directly: choose
**This Mac** under *System audio* (it is the default). `scripts/setup.sh`
builds the helper that does this (`native/stenivo-tap`, needs Swift); nothing
else to install, and your volume keys keep working. Stenivo's own sounds are
left out.

The first recording asks for **System Audio Recording** permission. With
**Stenivo.app** the request names Stenivo; with `start.sh`, `dev.sh` or
`uv run stenivo-app` it belongs to your terminal or IDE. If you said no, or
Stenivo hears only silence while another app plays sound, it shows a banner:
allow it in **System Settings ▸ Privacy & Security ▸ Screen & System Audio
Recording** (*System Audio Recording Only*), then stop and start the recording.

**Only the call app.** With **This Mac**, *Record sound from* in New meeting can
leave out music, videos and other apps: pick the app your call is in (apps
using the microphone are listed first) instead of *Everything on this Mac*.
Stenivo remembers the choice and uses it next time if that app is using audio.

- In a browser every tab is recorded; macOS can't separate them.
- Safari and FaceTime play through shared system processes, so they aren't
  listed: keep *Everything on this Mac* for those calls.
- If the app is silent for 15 seconds while another one plays, or quits,
  Stenivo warns you. **Record everything** on the recording screen switches
  without stopping; Stenivo never switches by itself.

#### BlackHole (macOS before 14.4, or as a fallback)

1. Open **Audio MIDI Setup** (`/Applications/Utilities`).
2. Click **+** ▸ **Create Multi-Output Device**; tick your speakers/headphones
   **and** BlackHole 2ch.
3. Right-click it ▸ **Use This Device For Sound Output**.
4. In your meeting app set the speaker to *Same as System*.
5. In Stenivo choose **BlackHole 2ch** as the system-audio device (auto-selected
   when **This Mac** isn't available).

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
anywhere by this check. Add `--terms "Quorvia, Aoife Byrne"` to see how a list
of names and terms changes the spelling.

### Trying the UI without microphones

```bash
STENIVO_AUDIO_BACKEND=synthetic STENIVO_STT_PROVIDER=fake STENIVO_LLM_PROVIDER=fake ./scripts/dev.sh
```

Generated audio, a stand-in transcriber and placeholder AI notes and summary, so you can
click through a whole meeting without speaking, downloading a model or an API
key. Leave out `STENIVO_LLM_PROVIDER=fake` to get real AI notes from Claude
(needs `ANTHROPIC_API_KEY`).

### Calendar permission

*Show upcoming meetings from Calendar* asks macOS once for **full access to
Calendars**. In `Stenivo.app` the permission is Stenivo's; with `start.sh` or
`dev.sh` it belongs to your terminal or IDE. If you said no, allow it in
**System Settings ▸ Privacy & Security ▸ Calendars**, then press *Check
again* in Settings. `STENIVO_CALENDAR=fake` shows demo events instead, one
of them starting a minute after launch so the start reminder shows (the demo
and the end-to-end tests); `STENIVO_CALENDAR=off` hides the list.

### Connecting Claude Desktop or Claude Code

Turn on **Settings ▸ Connections ▸ Let Claude and other MCP apps read my
meetings**. The section then shows the setup for this install, each with a
*Copy* button:

- **Claude Desktop**: paste the JSON into `claude_desktop_config.json`
  (Claude Desktop ▸ Settings ▸ Developer ▸ Edit Config) and restart Claude
  Desktop.
- **Claude Code**: run the `claude mcp add …` line once in a terminal.

Then ask, for example, "What did we decide about pricing last month?" or
"Draft a status update from this week's meetings". The app starts
`stenivo-mcp` itself and talks to it over stdin/stdout; it opens Stenivo's
database read-only and needs no network port, so Stenivo doesn't have to be
running. Its tools: `search_meetings`, `get_meeting`, `list_action_items`,
`list_topics`, `get_topic` and, with *Include transcripts* on,
`get_transcript`. Turn Connections off and the next request is refused.

### Microphone permission

macOS asks for microphone access the first time you record. With
**Stenivo.app** the request names Stenivo; with `uv run stenivo-app`,
`start.sh` or `dev.sh` the permission belongs to your terminal or IDE. If
recording fails with a permission error, enable it in **System Settings ▸
Privacy & Security ▸ Microphone**.

### Sleep

While a meeting records, Stenivo keeps your Mac from going to sleep on its
own (closing the lid still sleeps it). If the Mac sleeps anyway, nothing is
recorded meanwhile; when it wakes, recording continues, devices that stopped
are reopened, and a notice says how long it was asleep. Paused meetings don't
keep the Mac awake.

## Configuration

Most settings are in the app (**Settings**). Environment variables for
development are documented in [.env.example](.env.example).

| Setting | Default |
|---|---|
| Transcription | Local Whisper (`small`) |
| AI notes model | `claude-opus-5-5` (configurable) |
| AI notes on this Mac | off; choose *On this Mac (Ollama)* and a model you pulled (Settings > AI notes) |
| Notes refresh | every 90 s with ≥ 150 new words |
| Raw audio | not kept (when kept: deleted after 7 days) |
| Meeting retention | keep forever |
| Names and terms | none; up to 40, one per line (Settings > Transcription). Applies from the next recording or import |
| Whisper runs on | Apple GPU on Apple silicon, else the CPU (`STENIVO_WHISPER_DEVICE=cpu` to force the CPU; on Intel Macs choose the Base model in Settings) |
| Whisper beam size | 5 for final lines (`STENIVO_WHISPER_BEAM_SIZE=1` is faster, less accurate) |
| Whisper CPU threads | automatic (`STENIVO_WHISPER_THREADS=2` is gentler on older Macs, a little slower) |
| Record sound from | everything on this Mac; or one app, chosen in New meeting and remembered |
| Call audio | **This Mac** on macOS 14.4+ (`STENIVO_SYSTEM_AUDIO_TAP=false` to use BlackHole only) |
| Tell voices apart in person | on (Settings > Transcription; needs the 30 MB voice model, downloaded once) |
| Stop when a meeting seems over | on: asks after goodbyes + 1 min of quiet or 10 min of silence, stops 2 min later if nobody answers (Settings > Meeting end) |
| Find topics after each meeting | on: one small AI call per meeting, from its summary and notes (Settings > AI notes) |
| Upcoming meetings from Calendar | off; turning it on asks macOS for calendar access once (Settings > Calendar) |
| Remind me to record when a calendar meeting starts | on once the calendar is on, 1 minute before; asks, never records by itself (Settings > Calendar) |
| Let Claude and other MCP apps read my meetings | off; transcripts need a second switch (Settings > Connections) |

Past meetings are under **Meeting History**: search them, open one to read the
summary, transcript and notes, match speaker labels to participants (or mark
two labels as the same person), export or delete it.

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

A long-run check of memory, CPU and transcript latency (see
[docs/soak-test.md](docs/soak-test.md)):

```bash
uv run stenivo-soak --hours 3 --stt local --report soak.md
```

## Acknowledgements

Audio capture, segmentation and dual-source speaker attribution are adapted
from the author's earlier Interview Assistant project.

## License

See [LICENSE](LICENSE).
