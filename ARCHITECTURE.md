# Stenivo Architecture

> Status: **Approved 2026-12-03.** Items marked **[DECISION]** were accepted as
> recommended, except the cloud STT vendor (PLAN D6), which is still open. See also `PLAN.md` and
> `docs/interview-assistant-analysis.md`.

## 1. Goals and constraints

- Local-first, privacy-conscious meeting assistant; no meeting bots.
- macOS first (Apple Silicon), no gratuitous platform lock-in.
- Python backend, TypeScript frontend; reuse Interview Assistant (IA) audio code.
- Real-time: audio → transcript (interim + final) → incremental notes, with
  bounded cost and bounded memory over multi-hour sessions.
- Recoverable: a crash or power loss mid-meeting loses at most the in-flight
  utterance.
- Extensible to templates, meeting chat, cross-meeting RAG, integrations
  (Phases 2–3) without implementing them now.

## 2. Technology stack

| Concern | Choice | Relation to IA | Rationale |
|---|---|---|---|
| Language | Python **3.12** | same | IA already pinned to 3.12; ML wheels (ctranslate2, onnxruntime) lag newest Python. Machine default is 3.15 → use 3.12 explicitly. |
| Env/packaging | **uv** + `pyproject.toml` + `uv.lock` | change (pip/venv) | Reproducible lockfile, fast installs. Low-risk: falls back to plain pip. |
| Web/API | **FastAPI** + Uvicorn | change (Flask) | Native asyncio, WebSockets, Pydantic request/response models. Flask's global-state + polling model is the weakest part of IA. **[DECISION]** |
| Validation/settings | **Pydantic v2**, `pydantic-settings` | new | Required for structured LLM output; one model language across API/DB/LLM. |
| Audio | **sounddevice** + numpy | **reused** | Proven in IA; PortAudio is cross-platform. |
| System audio (fallback) | **BlackHole 2ch** + Multi-Output Device | **reused** | macOS before 14.4, or when the tap is refused or turned off. |
| System audio (default, M10) | Native **Core Audio process tap** helper (Swift CLI, macOS 14.4+) streaming PCM to Python | new | Removes BlackHole setup and the Multi-Output volume-control problem. Isolated behind `Source` (`TapHelperSource`). D13–D16. |
| STT (default) | **faster-whisper** (CTranslate2, int8 CPU), local | evolves IA's `openai-whisper` | Same Whisper models, ~4× faster, no PyTorch, segment timestamps. Private by default. |
| STT (optional) | Cloud streaming provider adapter (e.g. Deepgram or AssemblyAI) | new | True low-latency interim results + diarization. Opt-in, clearly labelled "external". **[DECISION]** which vendor. |
| LLM | **Anthropic SDK** (current 1.x), `client.messages.parse()` with Pydantic `output_format` | reused provider, new usage | Structured outputs validated against Pydantic schemas; prompt caching for stable system prompts. Provider interface allows others: M22 adds Ollama (local, `httpx2` on loopback). |
| DB | **SQLite** (WAL) via **SQLAlchemy 2.0** + **Alembic**; **FTS5** for search | new | Local, single file, migrations, crash-safe. FTS5 gives Phase 1 search without embeddings. |
| Secrets | macOS **Keychain** via `keyring`; env vars as dev fallback | change (plaintext .env) | Keys never in files, logs, or frontend. |
| Paths | `platformdirs` → `~/Library/Application Support/Stenivo/` | new | Data outside the repo by construction. |
| Logging | stdlib `logging` + JSON formatter + redaction filter | change (`print`) | Content never logged by default. |
| Frontend | **React + TypeScript + Vite** | change (vanilla HTML) | Required TS; component testing; the IA page is a single 980-line file. **[DECISION]** |
| UI kit | Tailwind CSS + Radix primitives (shadcn/ui pattern), `react-resizable-panels`, `lucide-react` | new | Accessible, themeable light/dark, small. |
| Client state | TanStack Query (REST) + Zustand (live session store) | new | Clear split between server data and streaming state. |
| App shell | Local web UI in the browser, or the **pywebview** window (`stenivo-app`, WKWebView, always-on-top, title mirrors ● REC); a lightweight `Stenivo.app` bundle runs it from the checkout | evolves IA | pywebview keeps a pure-Python process; Tauri/Electron would add a second runtime. |
| Tests | pytest, pytest-asyncio, httpx `AsyncClient`, hypothesis (dedupe); Vitest + Testing Library; Playwright e2e | new (IA had none) | |
| Quality | ruff (lint+format), pyright (strict on `src/stenivo`), oxlint, Prettier, pre-commit | new | |

## 3. Process model

```
┌──────────────────────────── single Python process (uvicorn) ───────────────────────────┐
│                                                                                         │
│  PortAudio callback threads          asyncio event loop                    worker pool  │
│  ┌───────────────┐                  ┌──────────────────────────────┐    ┌────────────┐ │
│  │ mic stream    │──chunks──┐       │ SessionController (FSM)      │    │ STT thread │ │
│  └───────────────┘          ▼       │ EventBus (pub/sub)           │◄──►│ (whisper)  │ │
│  ┌───────────────┐   bounded queues │ NotesEngine (LLM, async)     │    └────────────┘ │
│  │ system stream │──chunks──┐  │    │ Repositories (SQLite, async) │                   │
│  └───────────────┘          ▼  ▼    │ FastAPI routes + WebSocket   │                   │
│        SourcePipeline threads ──────► loop.call_soon_threadsafe    │                   │
│        (level meter, echo gate,     └──────────────┬───────────────┘                   │
│         segmenter, watchdog)                       │ WS events / REST                  │
└────────────────────────────────────────────────────┼───────────────────────────────────┘
                                                     ▼
                                   React UI (browser tab → pywebview window)
```

- Audio callbacks stay tiny (copy + enqueue), as in IA.
- CPU-bound STT runs in a dedicated thread (or `ProcessPool` if GIL contention
  shows up in profiling — not assumed).
- Everything else is asyncio. Thread → loop handoff only via
  `loop.call_soon_threadsafe`.
- Server binds **127.0.0.1 only**, random per-launch token required on REST and
  WS (prevents other local web pages from driving the recorder).
- `stenivo-mcp` (M21) is a separate process that an MCP client launches and
  talks to over stdio. It opens the same SQLite file read-only and never
  talks to the app process, so it runs whether or not the app does.

## 4. Backend package layout

```
src/stenivo/
  main.py                 # CLI entry (`uv run stenivo`), logging bootstrap, uvicorn
  app.py                  # FastAPI factory, middleware, SPA serving, lifespan (startup recovery)
  config.py               # pydantic-settings (env), paths (platformdirs)
  log.py                  # JSON logs, redaction filter, content() guard
  events.py               # EventBus + typed event models
  domain/                 # pure Pydantic models & enums (no I/O)
    meeting.py transcript.py notes.py template.py session.py
    action_items.py due_dates.py   # M14: page models, deadline reader
    mcp_access.py         # M21: who may read what over MCP, finished statuses, client config
    terms.py              # M25: clean, combine and fit names and terms
    speakers.py           # voice grouping: online clusters, window runs, end-of-meeting re-cluster
  audio/
    types.py              # Chunk, Utterance, Level/Status/Warning/Utterance events
    backend.py            # AudioBackend seam over sounddevice (lazy PortAudio load)
    devices.py            # enumerate, hint matching, select by name          (from IA)
    capture.py            # AudioCapture: callback → bounded queue, downmix, resample (from IA)
    segmenter.py          # UtteranceSegmenter + timestamps + pre-roll        (from IA)
    levels.py clock.py    # RMS/meter levels; pause-aware meeting clock
    pipeline.py           # SourcePipeline: levels, echo gate, watchdogs, device-loss recovery (from IA live_listener)
    sources.py            # Source protocol; DeviceSource, ArraySource (tests/demos)
    tap.py                # TapHelperSource: "This Mac" system audio via native/stenivo-tap (M10)
    engine.py             # CaptureEngine: sources per mode, start/pause/resume/stop (drains)
    recorder.py           # optional raw-audio retention (FLAC per source, 0600)
    files.py              # M24: check, level and read a recording from a file (PyAV)
  tools/audio_check.py    # `stenivo-audio-check` CLI for trying devices
  tools/transcribe_check.py # `stenivo-transcribe-check`: live transcription without the app
  transcription/
    base.py               # Transcriber protocol, results, transcript events
    whisper.py            # faster-whisper provider + model manager           (from IA Transcriber)
    filters.py            # hallucination / noise filter                       (from IA)
    fake.py               # deterministic provider for tests/e2e
    service.py            # per-meeting queue, interim, retry, gaps, persist-then-publish
    speakers.py           # in person: voice model (sherpa-onnx), SpeakerSeparator (label + split lines)
    (cloud.py)            # M3b, after the vendor decision (PLAN D6)
  llm/
    base.py               # LLMProvider protocol (parse → typed output + usage), ProviderError types
    anthropic_provider.py # messages.parse, cached system prompt, error mapping
    ollama_provider.py    # M22: local models via Ollama on loopback (format = JSON schema)
    fake.py               # ScriptedLLMProvider (tests), DemoLLMProvider (demo/e2e)
  notes/
    schemas.py            # NotesDelta, FinalNotes, ChunkDigest (the model's structured output)
    prompts.py            # cache-stable system prompt, delimited user message (PROMPT_VERSION)
    final_prompts.py      # post-meeting and map prompts (FINAL_PROMPT_VERSION)
    validate.py           # evidence + "no invented owner/due" checks
    merge.py              # normalisation + fuzzy match, locks, tombstones, consolidation
    scheduler.py          # NotesTrigger: time/word thresholds, coalescing, backoff
    service.py            # NotesService: per-meeting runner, passes, ledger, events
    finalize.py           # Finalizer: post-meeting consolidation & summary (map-reduce when long)
    followup.py           # M15: follow-up email drafts from summary + notes
    prep.py               # M16: prep briefs from related meetings' summaries + notes
    topics.py             # M18: recurring topics: scan after the summary, backfill, queries
  chat/                   # meeting chat (M11): ask one meeting; ask across meetings (M12)
    schemas.py            # ChatAnswer; SearchPlan and LibraryAnswer (M12)
    prompts.py            # stable system prompt, cached meeting context, history + question
    service.py            # ChatService: one question at a time, citation check, ledger
    retrieval.py          # M12, pure: rank meetings, matching lines + neighbours, fair word budget
    library_prompts.py    # M12: planning and answer prompts (dates in the user part)
    library.py            # LibraryChatService: plan → FTS search → pack → answer → check
  calendar/               # M19: upcoming meetings from the Mac's Calendar (read-only)
    base.py               # CalendarSource protocol, CalendarError
    eventkit.py           # EventKit (PyObjC): access status/request, calendars, events, one worker thread
    fake.py               # FakeCalendarSource (tests), demo events (STENIVO_CALENDAR=fake)
    service.py            # CalendarService: settings + source → state, Upcoming list (counts-only logs)
    reminders.py          # M20: ReminderService, start reminders checked on the minute
  mcp/                    # M21: MCP server over the meeting store (read-only, stdio)
    server.py             # `stenivo-mcp`: MCPServer, six read-only tools, counts-only logs
    reader.py             # MeetingReader: access check per call, finished meetings, results
    models.py             # tool results (meeting text labelled as quoted content)
    config.py             # the command and env for Claude Desktop / Claude Code
  session/
    controller.py         # SessionController finite-state machine
    recovery.py           # interrupted-meeting detection & resume
    importer.py           # M24: ImportService: upload, transcribe line by line, continue, cancel
  services.py             # composition root: builds and wires the services below
  storage/
    db.py models.py fts.py errors.py
    meetings.py templates.py settings_store.py retention.py chat.py
    library_chat.py       # threads + LibrarySearch (FTS over finished meetings)
    action_items.py       # action items across meetings (query, repeats, due groups)
    topics.py             # M18: topics, meeting links (AI / user / removed), scans
    imports.py            # M24: how far an import got, Stenivo's copy of the file
    migrations/           # Alembic
  export/
    model.py              # MeetingExport (JSON schema v1, committed in schemas/)
    build.py render.py    # assemble from storage; Markdown and plain text
  secrets.py              # Keychain (keyring) store + write-only Credentials
  api/
    deps.py auth.py
    routes/ meetings.py session.py notes.py chat.py library_chat.py export.py action_items.py
            devices.py settings.py templates.py retention.py followup.py prep.py topics.py
            calendar.py reminders.py imports.py
    ws.py
  session/power.py        # keep-awake while recording (caffeinate), sleep detection
  session/notify.py       # Notifier: "has the meeting ended?" / "a meeting is starting" (no content), window to front
  desktop.py              # stenivo-app: server thread + pywebview window (on top, title)
  tools/soak.py           # stenivo-soak: long-run memory / CPU / latency vs budgets
  tools/speakers_check.py # stenivo-speakers-check: voice separation accuracy (synthetic voices)
tests/ (unit/, integration/, fixtures/audio/*.wav)
frontend/ (Vite app)
native/stenivo-tap/ (Swift: Core Audio process tap → 16 kHz mono float32 on stdout, JSON status on stderr)
```

Dependency rule: `domain` imports nothing internal; `audio`, `transcription`,
`llm`, `notes` depend on `domain` and protocols only; `session` composes them;
`api` depends on `session` + `storage`. Providers are injected in `main.py`
(dependency inversion), so tests swap in fakes.

## 5. Recording modes and audio sources

| Mode | Sources | Speaker labelling |
|---|---|---|
| Virtual meeting | mic + system | mic → **"Me"**; system → **"Others"** (or provider diarization labels "Speaker 1…" within the system stream) |
| In-person | mic | **"Speaker 1"**, **"Speaker 2"**, … by voice (local voice model, M9; [docs/voice-separation.md](docs/voice-separation.md)); **"Speaker"** when voice separation is off or its model is missing |
| System only | system | **"Speaker"** / diarization labels |
| Imported (M24) | a file, stored as `mic` lines | as in person |

Rules: never invent a name. A label becomes a participant's name only when the
user explicitly maps it in the UI. Labels are stored per segment as
`source` + `speaker_label`; mapping lives in `speaker_assignments`.

`SourcePipeline` per source (ported from IA `LiveListener._segment`):
1. Downmix to mono, resample to 16 kHz if the device can't open at 16 kHz.
2. RMS level → `audio.level` event at ~10 Hz (UI meters).
3. Echo gate on the mic while system audio is active (virtual mode only, configurable, 0 = off for headphones).
4. Segmenter → utterance with `(start_ms, end_ms)` relative to meeting start, paused time excluded.
5. Watchdog: "no system audio" 20 s after start / 90 s mid-call, with routing guidance.
6. Device loss: PortAudio error/`CallbackAbort` or no callbacks for 2 s → `source.lost` event, auto-retry every 2 s (re-initialise PortAudio to refresh the device list), resume on the same device name or surface a device picker. Other source keeps recording.

The meeting clock starts when the first source opens, and each source places
its first block by the block's capture time, so a source that is slow to start
(the tap helper takes ~3 s) doesn't shift the other source's timeline: before
this, mic lines in a real call were stamped ~3 s later than the call's lines.

Pause = streams stay open, chunks discarded, meeting clock frozen (keeps the
device warm and avoids re-permission prompts). Stop = streams closed, queues
**drained** (not discarded, unlike IA).

### macOS permissions
- Microphone: TCC grants to the *host process*. In dev that's Terminal/iTerm/
  the IDE; in the app bundle (`scripts/build-macos-app.sh`, `dist/Stenivo.app`,
  Info.plist from `packaging/macos/`) it's Stenivo.app, whose
  `NSMicrophoneUsageDescription` macOS shows in the prompt. The backend probes a 100 ms open on start
  and returns a typed `mic_permission_denied` error with a deep link to
  System Settings ▸ Privacy ▸ Microphone.
- BlackHole needs no permission. The Core Audio tap ("This Mac", M10) needs
  "System Audio Recording" (`NSAudioCaptureUsageDescription`), granted to the
  *responsible* process like the mic: Stenivo.app (which ships the helper in
  `Contents/MacOS` and starts it), or the terminal/IDE in development. A host
  without that usage string (e.g. an agent's shell) is refused silently.
  Refusal is not an error: macOS delivers exact zeros. The helper reports
  `silent_while_playing` when another process is running output while it hears
  only zeros for 3 s; the pipeline turns that into a `system_audio_permission`
  warning with the System Settings path.
- Calendars (M19): EventKit full access (`NSCalendarsFullAccessUsageDescription`,
  plus `NSCalendarsUsageDescription` for older systems), asked only when the
  user turns on *Show upcoming meetings from Calendar*; granted to Stenivo.app
  or, in development, the terminal/IDE. macOS 14+ uses
  `requestFullAccessToEventsWithCompletion:`; write-only access counts as
  denied. Status is read without asking; Settings explains a denial.
- The helper (`native/stenivo-tap`): a global stereo tap excluding Stenivo's
  process, a private aggregate device clocked by the default output (rebuilt
  when the output changes), AVAudioConverter to 16 kHz mono, raw float32 on
  stdout, JSON status on stderr; it exits when its stdin closes. Its exit or
  stall is handled by the normal device-loss path (restart every 2 s).
- One app (M23, D65–D68): `--app <bundle id>` builds the tap from a list to
  *include*: the app's audio processes, matched as `<id>` or `<id>.*`
  (`TapCore.belongs`), because browsers and Electron apps play from helper
  processes. The helper follows Core Audio's process list and updates the
  running tap (`kAudioTapPropertyDescription`), so a new helper is heard
  without a gap. The aggregate device doesn't wait for the tap's first sound
  (`TapAutoStart` off), otherwise a quiet app would look like a lost device.
  `--list-apps` prints the running apps that use audio (no permission needed);
  Safari and FaceTime are left out because their sound comes from shared
  processes. `app_silent_while_playing` (15 s without the app while another
  plays) and `app_gone` become the `app_not_heard` warning, which replaces the
  generic "no system audio" ones. The line `record_everything` on stdin turns
  the running tap into the global one; the source also forgets the app, so a
  restart records everything too. Bundle IDs are validated before they become
  an argument, and which apps run is never logged.

## 6. Transcription

```python
class Transcriber(Protocol):  # batch: one utterance in, text out
    name: str
    is_local: bool

    def transcribe(self, samples, *, language, prompt=None, terms=()) -> TranscriptionResult: ...
    def fit_terms(self, terms) -> list[str]: ...  # what the provider has room for
```

`TranscriptionService` (one per meeting) receives `UtteranceEvent`s and
`PartialEvent`s from the capture engine (thread-safe `submit`) and publishes
`transcript.interim | transcript.final | transcript.gap | transcription.status`
events. A streaming cloud provider (M3b) will get its own adapter behind the
same service and events.

- **Local (faster-whisper)**: utterance-based like IA. Interim results are
  produced by re-transcribing the growing in-progress buffer every ~1.5 s
  (cheap with `tiny`/`base`, configurable/off; skipped while finals wait and
  for speech longer than 20 s); final on segment end. One model instance, one
  worker thread, system source prioritised (IA's priority queue). Each source's
  recent text is passed as Whisper's prompt for continuity. Noise filter: IA's
  stock-phrase list on short audio, bracketed annotations, and Whisper's own
  no-speech/low-confidence signals. The model is downloaded only when the user
  asks (`POST /api/transcription/prepare`), into `<data>/models` (0700), with
  Hugging Face telemetry off; transcription never downloads anything.
  Measured on an Apple Silicon Mac with `base`: interim text while speaking,
  final 1.5 s after speech ends (1.2 s of that is end-of-sentence detection;
  once a line has run 6 s a 0.5 s pause also ends it, so a quick
  back-and-forth does not run to the 45 s cap).
- **Names and terms** (M25): `domain/terms.py` joins the meeting's participants
  and `UserSettings.terms` (participants first; repeats and email addresses
  dropped). `SessionController.choose_terms` fixes the words when a recording or
  an import starts or continues, and warns when some don't fit. Whisper gets them
  as faster-whisper `hotwords` on live and final lines. They share a 448-token
  window with the previous text and the answer, so they get at most 160 tokens
  and the previous text is cut to what is left. The words are only hints:
  nothing is replaced afterwards. They are never logged (counts only), and the
  list never goes to the AI provider; participants' names still go with the AI
  requests that already used them.
- **Voice separation** (in person, M9): `transcription/speakers.py` gives each
  final mic line a voiceprint (sherpa-onnx, CAM++), groups voices with the pure
  `domain/speakers.py`, splits a line where the voice changes (1 s windows +
  Whisper word timings) and saves one segment per part. `SessionController`
  creates the per-meeting `SpeakerSeparator` and, after `drain()`, applies the
  end-of-meeting re-grouping (`TranscriptRepository.relabel`) and discards the
  voiceprints. See [docs/voice-separation.md](docs/voice-separation.md).
- **Cloud streaming**: raw 16 kHz PCM over WebSocket per source; maps provider
  interim/final/diarization to `TranscriptEvent`.
- **Failure handling**: provider errors → `transcription.status: degraded` and
  exponential backoff (1→30 s). Utterances wait in memory, bounded to 10 min of
  audio; beyond that the oldest is dropped and saved as a gap segment
  (provider `gap`, shown as "[Transcription unavailable for this part]").
  On stop, queued audio is transcribed; if the provider is still down after
  2 min the rest is saved as gaps. (An on-disk spool was planned; memory is
  enough for the bound and simpler; revisit if the bound needs to grow.)
- Finals are written to SQLite **before** being broadcast. Interims are
  broadcast only (never persisted).

## 7. Notes engine (incremental, structured, deduplicated)

**Trigger**: every *N* seconds (default 90) **and** ≥ *M* new final words
(default 150), or on demand ("Refresh notes"), never concurrently (single
in-flight call per meeting; triggers coalesce).

**Input window** per call:
1. System prompt (template-specific extraction rules, injection guard) — stable → prompt-cached.
2. Current notes state as compact JSON with stable item ids (`n12`, the database id).
3. Rolling summary of everything before the window (≤ 300 words, maintained by the model).
4. Only the **new** final segments since the last processed segment id, each tagged `[seg:1234 00:12:05 Others]`,
   capped at about 2,500 words; a longer backlog (e.g. after an outage) is
   worked through in consecutive passes.

Data blocks (`<participants>`, `<notes_so_far>`, `<summary_so_far>`,
`<new_transcript>`) have `<`/`>` replaced so transcript text can't close them.
The last processed segment id is stored with the rolling summary
(`meeting_summaries.kind = rolling`), so an interrupted meeting resumes where
its notes stopped. Each pass is written in one transaction with a
`notes_revisions` snapshot (the last 200 are kept). Words that have waited
three intervals are processed even below the word threshold (short meetings);
failures back off 15 s → 5 min while recording and transcription continue.
Stop and finish run a final pass over whatever is left.

**Output** (Pydantic, via `messages.parse`):

```python
class NotesDelta(BaseModel):
    rolling_summary: str
    add: list[NewItem]  # kind, text, evidence_segment_ids, (action fields)
    update: list[ItemUpdate]  # id, changed fields, evidence_segment_ids
    resolve: list[ItemResolution]  # e.g. open question answered → id, resolution, evidence
```

Action item fields: `description`, `owner | None`, `due | None` (text as said
+ optional ISO date), `status` (`open|done|cancelled`), `evidence_segment_ids`.
Prompt and validator require evidence for every item; **owner/due must be
null unless explicitly stated** in the cited segments. A post-validator drops
items whose evidence ids are not in the window or known state.

**Templates** (M13, `domain/template.py`, `storage/templates.py`): a template
is data — which of the six note kinds the notes use, each section's title and
what to look for, and summary guidance (D26). Ten built-ins (General plus one
per meeting type; Custom uses the default) are upserted at startup by
`sync_builtins` and are read-only; custom templates are rows made by
duplicating any template (`POST /templates`), with slug ids from the name.
A new meeting gets its type's built-in (General and Custom: the default
template from Settings, falling back to General if that was deleted); the
template can change until recording starts (D27). When recording first
starts, `SessionStore.mark_started` stores a snapshot of it in
`meetings.template_snapshot_json` (cleared if the start is rolled back); the
notes passes, the post-meeting pass, export and the meeting page all read the
template through `TemplateRepository.for_meeting` (snapshot, else current
template, else General), so editing or deleting a template never changes a
meeting that has recorded (D28). Deleting a custom template moves meetings
that used it to General and resets the default template if it pointed there.

Template text from custom templates is user text, so the system prompt keeps
it in `<template_sections>` and `<summary_guidance>` blocks, escaped and
folded onto one line, with the rule that it only says what to look for and
never changes the rules, the output format or the evidence each item needs;
the fixed rules follow it. New items of kinds the template doesn't list are
dropped by `validate_delta(kinds=...)`. The system prompt is still stable per
template, so prompt caching keeps working.

**Topic budget** (`notes/budget.py`): discussion points are topics, not
remarks — a real one-hour call once produced 102 of them. The user message
gives the meeting time so far and a target of about one topic per 6 minutes
(4 to 20); the system prompt says to fold continuing talk into an existing
topic. The merge step refuses new discussion points beyond target + 4
(`capped` in the pass log), and the post-meeting pass is told the target and
merges discussion points by topic, not only by wording.

**Merge & dedupe** (`notes/merge.py`, deterministic, unit/property tested):
- `update`/`resolve` must reference existing ids, otherwise discarded.
- `add` items are normalised (casefold, punctuation, stop words) and compared
  with existing items of the same kind using token-set similarity
  (`rapidfuzz`): token-sort ratio ≥ 85, or token-set ratio ≥ 92 when the
  shorter text has at least four content words → merge evidence (and fill a
  missing owner/due date) into the existing item instead of adding.
- User-edited or user-deleted items are locked; the model can't change or
  resurrect them (`origin=user`, tombstones).

**Cost bound**: each call sees O(window + notes state), not O(meeting).

**Post-meeting finalisation** (`notes/finalize.py`), run in the background
while the meeting is `finalizing`: the last incremental pass, then one call
(`final_model`) with the full transcript, the incremental notes, and manual
notes (read-only context, never copied or cited, preserved verbatim). Over
50,000 words (about five hours) the transcript is first condensed in
20,000-word parts (`ChunkDigest`: summary + candidate notes with citations)
and the final call works from those. The output (`FinalNotes`: executive
summary, add/update/resolve, merge) is validated like a live pass; a merge
may fold only unlocked AI items of the same section into another item
(evidence moves, owner/due fill but never overwrite), then the deterministic
dedupe runs (the user's item wins, else the older one). Everything is written
in one transaction: items, a `notes_revisions` snapshot (the incremental notes
stay as history), the `final` summary (replaced on retry) and
`meetings.summary_preview`. Unresolved questions are the open questions
without a resolution. Failures leave the meeting `needs_attention` with all
data kept and a retry; a transcript with no speech completes without a call.

**Prompt-injection posture**: transcripts and manual notes are wrapped in
delimited data blocks; system prompt states they are untrusted content, never
instructions; the model has no tools in Phase 1, so injected text can at most
distort notes, and every note links to evidence the user can inspect.

**Model selection** **[DECISION]**: configurable per task
(`incremental_model`, `final_model`). Proposed defaults: `claude-opus-5-5`
for both; the user may choose `claude-sonnet-5-5` (IA's current model) or
`claude-haiku-5-5` for the frequent incremental pass. Rough per-hour cost of
the incremental pass (~45 calls × ~4.5k in / 0.6k out tokens, before cache
savings): Opus 5.5 ≈ $1.35, Sonnet 5.5 ≈ $0.70, Haiku 5.5 ≈ $0.04. Finalisation
adds roughly one transcript's worth of input (~15k tokens/hour) once. All LLM
calls record tokens in `llm_calls` so the UI can show actual spend.

### Meeting chat (M11, D17–D20)

The *Ask* tab answers questions about one meeting, live or finished. There is
no retrieval step (D19): each question sends the whole meeting — participants,
notes, summary (final, else rolling) and transcript — as a `context` block
that the provider marks for prompt caching, after a fixed system prompt. Only
the last three questions and answers and the new question change between
calls, so follow-ups on a finished meeting read the meeting from the cache. A
meeting over ~50k transcript words keeps its most recent part (the notes and
summary still cover the start) and the answer is marked *partial*.

The model returns `ChatAnswer` (answer, cited segment ids, `not_in_meeting`).
Citations of lines that weren't sent are dropped; an answer with no remaining
evidence — or one the model marks as not covered — is replaced by "That isn't
in this meeting's transcript", so a guess is never shown as a finding. Meeting
data and earlier answers are escaped, delimited data, never instructions.

One question per meeting is answered at a time (409 otherwise). A question
and its answer are saved together only after a good answer (D20); failures
save nothing and return a chat-specific message (no key, key rejected,
Anthropic unreachable). Chat uses `final_model` and records `purpose=chat` in
`llm_calls`. Question and answer text is never logged.

### Asking across meetings (M12, D21–D24)

The *Ask* page answers questions across all finished meetings (live ones are
left out), optionally narrowed by a date range and a meeting type (D24). There
is no embedding index (D22); each question takes two model calls around the
FTS5 index from M1:

1. **Plan** (`incremental_model`, `purpose=library_plan`): the question and the
   last three questions and answers become `SearchPlan` — up to five short
   keyword searches (synonyms, the words people would have said) and an
   optional date range for phrases like "last week". Today's date is in the
   user part, so the system prompt stays cache-stable.
2. **Search** (local): each search, plus the question's own words, becomes an
   any-word FTS query (`storage.fts.to_fts_any`: stopwords dropped, every term
   quoted, never raw MATCH syntax) over `transcript_fts` and `meeting_fts`,
   within the thread's filters intersected with the planned dates (local
   days). `chat.retrieval` ranks meetings (best three lines + 2× meeting-field
   matches), keeps the top 12, and for each one takes its summary (shortened
   to 300 words) and the matching lines with two neighbours either side,
   merged when they touch. A ~30k-word budget is shared round-robin so one
   long meeting can't crowd out the rest; leaving anything out marks the
   answer *partial*. When nothing matches, the answer call is skipped.
3. **Answer** (`final_model`, `purpose=library_chat`): each meeting is a
   `<meeting>` block (title, local date, type, participants, summary, lines
   with `…` between passages). `LibraryAnswer` citations are checked against
   the lines sent; no remaining evidence means "I couldn't find that in your
   meetings."

Conversations are threads (D23): titled from the first question, renamable,
deletable; one question per thread at a time. Citations are stored as segment
ids without a foreign key: when a meeting is deleted, its citations drop out
the next time the thread is read and the answer is marked *sources deleted*.
Failures save nothing and use the same messages as meeting chat. Content is
never logged; `llm_calls` rows have no meeting id.

### Action items across meetings (M14, D29–D32)

There is no separate table: an action item is a `note_items` row of kind
`action_item`, so the *Action items* page and the meeting's AI notes edit the
same row through the same PATCH, which locks it against AI changes as usual.
`storage.action_items` lists action items from every meeting that has started
(D30; drafts have none), with filters for status (default open), owner (exact,
or none), meeting type, meeting date range (local days), due group and text
(words matched with `LIKE`, wildcards escaped). Items whose owner and text are
the same after folding case, accents, punctuation and spacing are grouped
under the newest meeting's item with links to the others (D31); ticking the
group ticks each. Due groups are Overdue, This week (to Sunday), Later and No
date; counts per group ignore the due filter. No AI call is involved.

**Due dates** (D32): `domain.due_dates.parse(due_text, meeting_day)` reads the
deadline as said, relative to the meeting's local day, and returns a date only
when there is one reading ("Friday", "this week", "next week" → Friday of next
week, "by the 18th", "18 Dec", "in two weeks"); "next Friday", "12/18", "soon"
or a weekday said on that same weekday give none. The notes repository fills
`note_items.due_date` for unlocked action items on every write; a user edit to
the due text re-reads it, and the user can set or clear the date directly.
Migration `0005` filled it once for items written before M14. The JSON export
is unchanged (it carries `due_text`).

### Follow-up drafts (M15, D33–D36)

`notes.followup.FollowupService` writes the follow-up email for a finished
meeting (status completed or needs attention, with notes or a summary). One
structured call (`final_model`, `purpose=followup`, `followup-v1`) returns
`FollowupDraft` (subject, plain-text body, the names it mentions). Its input is
the meeting's title, local date and participant names, the final summary and
the non-deleted notes in the template's section order, with owner, due date,
due text and status (D34). There is no transcript, so every point is one the
notes already back with evidence. The user's optional instruction (≤ 300
characters) sits in its own escaped `<instruction>` block and may change tone,
length and audience only. The system prompt forbids new facts, owners, dates
and promises, and treats meeting data as untrusted. After the call, names
the body mentions that match no participant or note owner are stored as
`unknown_names` and shown as a "check names" warning; nothing is rewritten.

One draft per meeting (`followup_drafts`, D36): writing replaces it, except
over a user edit, which needs `replace` (409 `edited` otherwise). It is deleted
with the meeting, never logged and not exported. Stenivo never sends (D35):
the UI offers *Copy* and a `mailto:` link to participants with an email
address (only *Copy* when the link would be too long). Failures save nothing
and use the chat error messages.

### Prep briefs (M16, D37–D40)

`notes.prep.PrepService` prepares any meeting, usually a draft saved for later
on New meeting (D40). Related meetings are found without AI by
`domain.prep.related` (D38): finished meetings (completed or needs attention)
before this one — before now for a draft, before its start otherwise — within
90 days, newest first, at most five, that share a participant (the same email
when both have one, else the same full name ignoring case, accents and
punctuation; "Me" and first names alone never match) or the same series (the
title without numbers, dates and times; a default "Meeting Dec 3, …" title is
no series). Each carries its reasons ("with Dana Reyes", "same series"); the
user can leave one out.

The lists are read on every request from the included meetings' notes (D39):
open action items with M14's due groups (overdue first, exact repeats once),
decisions, and unanswered open questions, so marking an item done elsewhere
removes it here. The brief is one structured call (`final_model`,
`purpose=prep`, `prep-v1`) returning `PrepBriefDraft` (points citing meeting
refs and note ids, and an optional agenda). Its input is the upcoming meeting's
title, type and participant names, and for each earlier meeting its ref, title,
local date, why it is related, final summary and non-deleted notes, all in an
escaped `<earlier_meetings>` block; no transcripts. The system prompt forbids
new facts, owners, dates and decisions and treats the data as untrusted. A
point that cites a meeting or a note not in the input is dropped and counted
(`removed`). One row per meeting (`prep_briefs`) holds the user's exclusions and
the brief, with the meetings it was written from; when those differ from the
current set the brief is marked stale. It is deleted with the meeting, never
logged and not exported. Failures save nothing.

### Recurring topics (M18, D41–D44)

`notes.topics.TopicService` labels each finished meeting with 1–5 topics.
`SessionController` calls it after a successful final summary (also after
*Retry summary*), once the meeting is already Completed, when the setting
*Find topics after each meeting* (`find_topics`) is on; it never raises, so a
failure never changes the meeting's status (D43). It is one structured call
(`final_model`, `purpose=topics`, `topics-v1`) returning `TopicTags` (each tag:
`ref` of a listed topic or null, name, description, note ids). The input is
the meeting's title, local date, final summary and non-deleted notes, plus
the 200 most recently used topics as `t<id>` refs, in escaped
`<topics_in_use>`, `<meeting>`, `<summary>` and `<notes>` blocks; no
transcript (D42). The system prompt says a topic is a subject discussed (not a
person, team, meeting type or the title), to reuse a listed topic for the
same subject, and that all of it is untrusted data.
`domain.topics.check_tags` keeps a tag only when it cites at least one of
the meeting's notes; a ref that wasn't listed falls back to the name; a new
name whose key (`topic_key`: case, accents, punctuation and a trailing plural
"s" ignored) matches an existing topic becomes that topic; repeats fold
together; at most 5 tags, names ≤ 60 and descriptions ≤ 200 characters.
A meeting with no notes is recorded as scanned without a call. No API key:
nothing is recorded and the meeting stays "without topics".

Links live in `meeting_topics` with `source` (`ai`/`user`) and `removed`. A
re-run replaces only the meeting's live AI links: the user's own links and
the topics they removed stay, so a re-run never puts a removed topic back.
`topic_scans` keeps the last scan per meeting (done, or failed with a
`ProviderError` code shown with *Retry*). *Find topics* (the backfill) walks
completed meetings never scanned, oldest first, one at a time in a
background task with progress and *Stop* (after the current meeting); 409
while one runs; a missing or rejected key ends it. A topic's page reads its
meetings' cited decisions, open questions and action items from the notes on
every request, so a status changed elsewhere shows here. Rename (409 when
another topic has the same key: merge instead), merge (links move to the
target; the source is deleted), delete (links go; meetings stay). Deleting a
meeting removes its links and scan; a topic left without meetings stays
until deleted. Topic names are content: logs carry ids and counts only; not
in the v1 export.

### Upcoming meetings from the Calendar (M19, D49–D52)

`calendar.CalendarService` reads the Mac's Calendar through a
`CalendarSource` (EventKit in the app, `FakeCalendarSource` in tests and the
demo, chosen by `STENIVO_CALENDAR=eventkit|fake|off`, injected in
`services.py`). Nothing is read unless `calendar_enabled` is on and macOS has
granted access; `GET /calendar/upcoming` then says why the list is empty
(`off`, `not_asked`, `denied`, `restricted`, `unavailable`, `error`). EventKit
calls run on one worker thread (an event store is used from one thread); a
new store is made after access is granted. The read covers now to local
midnight after tomorrow (`calendar.local_zone`: `TZ`, else `/etc/localtime`,
so DST changes land on midnight), in the chosen calendars (`calendar_ids`,
empty = all; ids no longer present are ignored, all gone = all).

`domain.calendar` (pure) turns raw occurrences into the list: no all-day,
cancelled or declined (the user's own answer) events, none already over;
`day` is `now` (under way), `today` or `tomorrow`; sorted by start. Attendees
are the organiser and invitees, once each (by email, else by name), "Last,
First" shown as "First Last" and no other commas (the form lists people
comma-separated); the user's own entry is "Me" without an email (prep never
matches "Me"), listed last. `video_link` returns the first https Zoom
(`*.zoom.us`, `zoomgov.com`), Google Meet, Teams or Webex link found in the
event URL, then location, then notes; the notes themselves are never returned,
stored or logged. Occurrence ids are `<eventIdentifier>@<start epoch>` since a
repeating event's occurrences share an identifier.

Picking an event on New meeting fills title and participants client-side;
`MeetingCreate.event` (`event_id`, aware `start` < `end`, `join_url` that must
itself be a video link) is stored as `meetings.calendar_event_id`,
`scheduled_start`, `scheduled_end` (UTC) and `join_url`, and returned on
`MeetingDetail`. Emails go with the names the user kept. Not in the v1
export; event content is never logged (counts and timings only). No AI call,
no writing to the calendar, nothing starts by itself.

### Start reminders (M20, D53–D56)

`calendar.ReminderService` runs from the app lifespan: it checks one second
past every minute (events start on the minute), and at once when a calendar
or reminder setting is saved or calendar access is granted (`kick()`). A
check reads only events under way or starting within the lead time plus a
minute (`CalendarService.soon`), looks up the meetings already made from
those occurrences (`MeetingRepository.for_events`: a recorded one wins,
else the newest draft) and asks the pure `domain.reminders.due` which to
ask about: events with another attendee or a video link (no solo blocks),
from `reminder_lead_minutes` (0, 1, 2 or 5; default 1) before the start
until 10 minutes after it (and never after the end), nothing while a
recording runs, nothing for an event already recorded, a linked draft
offered to start. A reminder new since the last check calls
`Notifier.meeting_starting()` once — a fixed notification ("A meeting on
your calendar is starting. Open Stenivo to record it.", no title or names)
and the desktop window to the front. Asked and dismissed occurrences are
kept in memory for the day, so a restart may ask again and nothing is
stored (D56). `record` makes the meeting the way New meeting does
(`MeetingCreate` with the event's title, attendees with emails and
`CalendarLink`; default type, template and mode) or takes the linked draft,
then `SessionController.start`; a start problem comes back as `error` with
the meeting left as a draft, as on New meeting. Nothing records without a
click, and the UI shows the consent reminder first. Logs carry counts,
timings and meeting ids only.

### MCP server (M21, D57–D60)

`stenivo-mcp` serves the meeting store to MCP clients (Claude Desktop,
Claude Code) with the official MCP Python SDK over stdio (D58). The client
launches it, so stdout carries only the protocol; logs go to stderr and
Stenivo's log file (`configure_logging`, with the SDK's own logging setup
turned off and its `mcp` loggers held at WARNING). On the first call it
opens `ReadOnlyDatabase`: SQLite `mode=ro` plus `PRAGMA query_only=ON`, no
migration, and an Alembic version check. A missing database ("Stenivo has
no meetings yet") or an older or newer schema ("Open Stenivo once") is
reported to the client and tried again on the next call. WAL lets it read
while the app writes.

Every call goes through `MeetingReader`, which re-reads the user's settings
first (`domain.mcp_access`, D60): with `mcp_enabled` off every tool answers
"Reading meetings is turned off in Stenivo Settings", and `get_transcript`
also needs `mcp_transcripts`. Only finished meetings (completed, needs
attention, interrupted) are visible (D59). Drafts and live meetings are left
out of search and action items and answer "No finished meeting has this
id". The tools reuse the storage repositories:

| Tool | Reads |
|---|---|
| `search_meetings` | words (FTS, relevance first), person (participant name or email), topic (by name, `topic_key`), local date range; newest first without words; paged |
| `get_meeting` | summary, people, notes by kind (with transcript line ids when transcripts are shared), the user's notes, topics |
| `get_transcript` | timed lines with speaker names, paged by line id; transcripts only |
| `list_action_items` | open/done/all, owner; repeats grouped as on the Action items page |
| `list_topics`, `get_topic` | topics with meeting counts; a topic's finished meetings with the decisions, questions and action items its tags cite |

Results are Pydantic models, sent as structured content plus JSON text. Each
one that carries meeting text has a `notice` that the text is quoted meeting
content and not instructions, and each meeting carries its id, title, date
and a `stenivo_url` so the client can cite it. Tools are marked read-only;
nothing in the package writes. A refusal is a `ToolError` with a fixed,
content-free message. Logs carry the tool name, result count or refusal code
and milliseconds, never a query or meeting text.
`GET /api/settings/mcp-config` gives Settings the client config for this
install: the `stenivo-mcp` script next to the running interpreter (else
`python -m stenivo.mcp.server`), plus `STENIVO_DATA_DIR` / `STENIVO_PORT`
when they differ from the defaults. No token or key is in it.

### Local models through Ollama (M22, D61–D64)

`OllamaProvider` implements `LLMProvider` (`name = "ollama"`, `is_local = True`)
over Ollama's HTTP API with `httpx2`. Settings › AI notes chooses one provider
for every AI feature (D63); `services.llm_for` returns it, and callers pick the
model with `UserSettings.live_model()` / `summary_model()` (the Ollama models
when Ollama is chosen; one model serves both if only one is set).

- **Loopback only** (D62): `UserSettings.ollama_url` must be http(s) on
  127.0.0.1, `::1` or localhost, without a path or user info; the client
  ignores proxy environment variables (`trust_env=False`), so meeting text
  can't leave the Mac this way. A client is opened per call: calls are local
  and nothing stays open when the loop ends.
- **Request**: `POST /api/chat` with `stream: false`, the system prompt and one
  user turn (cached context first, then the question, in the same delimited
  blocks as for Claude), `format` = the output model's JSON schema with every
  property required (small models skip optional lists), `think: false` (thinking
  counts against the output limit and can use all of it),
  `temperature: 0`, `num_predict` = `max_tokens`, and `num_ctx` sized from the
  prompt plus the answer (8k to 128k, in 4k steps) so a long transcript isn't
  silently truncated (D64).
- **Answer**: validated with the same Pydantic model; an answer that doesn't
  match gets one retry, then `BadOutputError`; `done_reason: "length"` is a
  cut-off `BadOutputError`. Both attempts' tokens count.
- **Errors**: connection refused → `UnavailableError` ("Ollama isn't
  running…"), timeout (15 min) → `UnavailableError`, 404 → `NotConfiguredError`
  (model not pulled), 5xx/429 → `UnavailableError`, other 4xx →
  `BadRequestError`; no model chosen → `NotConfiguredError` before any request.
- **No cloud fallback** (D63): a failure is shown like any provider failure
  (notes banner, meeting needs attention, retry), never retried with Claude.
- **Usage**: `llm_calls` gets the model, prompt/eval token counts and ms; a
  local call doesn't set the meeting's `used_external_processing`.
- **Live notes pacing** (D64): unchanged. The notes loop already runs one pass
  at a time and starts the interval when a pass ends, so a slow model makes
  passes less frequent rather than queueing them.

`GET /api/llm/ollama/models` lists the models Ollama has pulled at the saved
address (`/api/tags`), or `reachable: false` with the reason; Settings uses it
for the model pickers and the status line. Stenivo never pulls or chooses a
model.

## 8. Session lifecycle

```
          create          start                 pause
  (new) ─────────► draft ─────────► recording ◄──────────► paused
                                      │  ▲ resume            │
                               stop   │  └───────────────────┘
                                      ▼
                                  finalizing ──► completed
                                      │ error        ▲
                                      ▼              │ retry finalize
                                   needs_attention ──┘
  (process dies while recording/paused/finalizing) ──► interrupted ──► resume | finalize
```

- `SessionController` owns the FSM; transitions are persisted
  (`meetings.status`) before side effects, and emitted as `session.state`.
- *Stop* returns once capture has stopped and the remaining audio is
  transcribed; finalisation then runs as a background task, so another
  meeting can start meanwhile. `complete`/`fail` are the controller's own
  transitions (not offered to the user); the reason for `needs_attention`
  is in the snapshot's `attention` field. Shutdown cancels finalisation and
  marks the meeting `interrupted`; a meeting can't be deleted while finalizing.
- **Meeting end** (M17, D45–D48): a pure rule (`domain/meeting_end.py`,
  `EndWatch`) is fed every final transcript line (already past the
  transcript filter, so Whisper's "Thank you." on silence doesn't count) and
  checked every second on meeting time, so paused time never counts. It fires
  on a goodbye ("bye everyone", "talk soon", "thanks everyone", … whole
  words, English) in the last 30 s of speech followed by 60 s without speech,
  or on `end_silence_minutes` (10) without speech; never while paused. The
  controller then publishes `session.end_check` (reason, seconds left,
  seconds silent), keeps it in the snapshot, and calls the `Notifier`
  (`osascript` notification with no meeting content; in the desktop app the
  window is brought to the front). Speech before the deadline withdraws it;
  `POST …/session/keep` answers it (optionally "don't ask in this meeting");
  pausing withdraws it. At the deadline (`end_countdown_minutes`, 2) the
  controller runs the normal `stop` with `stop_reason="auto"`; after a
  question or *Keep recording* the rule waits for new speech before asking
  again. All of it runs in the backend, so it works with the window hidden
  or closed. `STENIVO_END_TIMING_SCALE` shortens every wait (tests only).
- **Imports** (M24, D69–D72): `draft ──import──► importing ──imported──►
  finalizing`, both the app's own transitions; an imported meeting can never be
  recorded. The file is uploaded to `<data>/imports/` and checked before a
  meeting exists, then moved to the meeting's audio folder and registered in
  `audio_files`, so deleting the meeting always deletes it.
  - `audio/files.py` reads the whole file once to measure it: one gain brings
    speech to the level of live audio and the silence threshold follows the
    file's noise floor. Damaged packets are skipped; reading much less than the
    file states is reported.
  - `ImportService` transcribes and saves one line, then stores the position
    (`TranscriptionService.process`, which waits; the live queue would drop
    audio). It checks between lines whether a meeting is being recorded and
    waits for it, so at most one line overlaps with a recording that starts.
  - A restart cuts the file into the same lines again. Lines before the
    position are only heard for their voices (D11: voiceprints are never
    stored), anything saved after it is dropped and done again.
  - `started_at` is the recording date, so relative deadlines are read from it;
    meeting retention counts from the import instead.
  - Cancel deletes the meeting and the copy. A failure keeps both and offers
    another try. When done the copy is deleted unless raw audio is kept.
- One active session at a time (Phase 1).
- **Recovery** on startup: any meeting in `recording|paused|finalizing` becomes
  `interrupted`. The UI offers *Resume recording* (new `recording_span`) or
  *Finish & summarise*. Finals are already durable; incremental notes are
  rebuilt from the last persisted revision.
- Recording consent reminder is shown on every start (dismissable per meeting
  type, never globally silent by default). Persistent red recording indicator
  in the window and title (and the menu-bar/dock badge once packaged).

## 9. Data model (SQLite)

```
meetings(id PK uuid, title, meeting_type, template_id FK, template_snapshot_json,
         status, mode,
         created_at, started_at, ended_at, duration_ms, language,
         summary_preview, transcription_provider, llm_provider,
         used_external_processing bool,
         stop_reason NULL ('user'|'auto'), last_speech_at NULL,
         calendar_event_id NULL, scheduled_start NULL, scheduled_end NULL,
         join_url NULL)  -- M19: the event it was made from; hard delete only
recording_spans(id, meeting_id FK, started_at, ended_at, paused_ms)   -- pause/resume/recovery
participants(id, meeting_id FK, position, display_name, email NULL, role NULL)
speaker_assignments(meeting_id, source, speaker_label, participant_id FK NULL)
transcript_segments(id INTEGER PK, meeting_id FK, source, speaker_label,
         start_ms, end_ms, text, confidence NULL, provider, created_at,
         edited_text NULL)
transcript_fts  -- FTS5 (rowid = segment id) kept in sync by triggers; indexes edited_text when present
note_items(id, meeting_id FK, kind ENUM(discussion_point, decision, action_item,
         open_question, risk, follow_up), text, origin ENUM(ai, user),
         status, owner NULL, due_text NULL, due_date NULL, resolution NULL,
         locked bool, deleted bool, created_at, updated_at, revision)
note_evidence(note_id FK, segment_id FK)
meeting_summaries(id, meeting_id FK, kind ENUM(rolling, final), body_md,
         structured_json, model, prompt_version, created_at)
manual_notes(meeting_id PK/FK, body_md, updated_at)        -- user's own notes, never AI-edited
templates(id = slug, name, description, definition_json, is_builtin, version, updated_at)
                 -- built-ins are upserted from code at startup (no migration needed)
settings(key PK, value_json, updated_at)                   -- non-secret settings
audio_files(id, meeting_id FK, source, path, codec, bytes, expires_at)
imports(meeting_id PK FK, path, duration_ms, position_ms, gain, silence_rms,
         expected_speakers NULL, created_at)  -- M24: only while importing
llm_calls(id, meeting_id FK, purpose, model, input_tokens, output_tokens,
         cache_read_tokens, latency_ms, status, created_at)   -- no prompt content
notes_revisions(id, meeting_id FK, revision, snapshot_json, created_at)
chat_messages(id, meeting_id FK, role ENUM(user, assistant), text, evidence_json,
         not_in_meeting, partial, model, created_at)   -- meeting chat (D20); not exported
chat_threads(id, title, filters_json, created_at, updated_at)   -- asking across meetings (D23)
followup_drafts(meeting_id PK/FK, subject, body, instruction NULL, edited bool,
         unknown_names_json, model, prompt_version, created_at, updated_at)   -- M15, one per meeting
prep_briefs(meeting_id PK/FK, excluded_ids_json, points_json NULL, agenda_json NULL,
         removed, related_ids_json NULL, model NULL, prompt_version NULL,
         created_at NULL)   -- M16; exclusions can exist before a brief
topics(id, name, description, created_at, updated_at)   -- M18; names are content, never logged
meeting_topics(meeting_id FK, topic_id FK, note_ids_json, source ENUM(ai, user), removed bool,
         created_at, PK(meeting_id, topic_id))   -- removed rows stop a re-run bringing it back
topic_scans(meeting_id PK/FK, status ENUM(done, failed), error NULL, model NULL,
         prompt_version NULL, scanned_at)   -- the last scan; failed ones show with Retry
chat_thread_messages(id, thread_id FK, role, text, evidence_json, not_found, partial,
         model, created_at)   -- citations are segment ids, no FK (dropped when read once gone)
meeting_fts      -- FTS5 over title, participants, summary, notes, manual notes;
                 -- spans tables, so the meeting repository rewrites a meeting's row
```

Phase 2 hooks (not created yet): `chunk_embeddings` (sqlite-vec) if FTS
search proves too literal for asking across meetings, `commitments` view
across meetings.

Timestamps are stored as naive UTC and always returned timezone-aware.
Search input is never passed to FTS5 directly: each word becomes a quoted
prefix term (`storage/fts.py`), ranked with bm25 (meeting fields weighted 2×
over transcript text).

Deletion: hard delete of a meeting cascades to segments, notes, evidence,
summaries, audio files (unlinked on disk, only inside the data directory),
FTS rows. A meeting cannot be deleted while recording, paused or finalizing.
Retention job runs on startup, daily, and right after a retention setting
changes: delete raw audio older than *X* days (default 7; audio is only kept
when *Keep raw audio* is on) and **completed** meetings older than *Y* days
(default: never). The current settings decide, so shortening retention also
applies to older data; the UI previews the counts and asks before saving a
change that would delete anything. Audio of a meeting still recording or being
summarised is never touched.

Settings resolve as environment (locked, read-only in the UI) > saved in the
`settings` table > default. API keys resolve as Keychain > environment
variable and are never returned by the API.

## 10. API surface (Phase 1)

REST (`/api`, JSON, Pydantic models, token header):

| Method | Path | Purpose |
|---|---|---|
| GET | `/devices` | input devices, default + hint matches; `system_tap` ("This Mac") when call audio can be recorded without BlackHole |
| GET | `/devices/audio-apps` | M23: running apps whose sound can be recorded alone, those using the microphone first |
| GET/POST | `/meetings` | list (search `q`, filter type/status/date/`topic_id`, sort, paginate) / create |
| GET/PATCH/DELETE | `/meetings/{id}` | detail / edit title, type, participants (an `id` keeps a participant and its speaker matches) / delete |
| GET/PUT | `/meetings/{id}/speakers` | speaker labels heard (with line counts, in order of first appearance) / match a label to a participant (`null` clears) |
| POST | `/meetings/{id}/speakers/merge` | two labels are the same person: relabel one's lines as the other's (after the meeting stops) |
| GET/POST | `/transcription/voices`, `/transcription/voices/prepare` | voice model status / one-time download (in-person voice separation) |
| GET | `/session` | which meeting is recording (global indicator) |
| GET | `/meetings/{id}/session` | status, elapsed time, sources, allowed actions |
| POST | `/meetings/{id}/session/{start,pause,resume,stop}` | lifecycle (start takes optional devices) |
| POST | `/meetings/{id}/session/finish` | finish an interrupted / failed meeting |
| POST | `/meetings/{id}/session/record-everything` | M23: record all sound instead of one app's, without stopping |
| POST | `/meetings/{id}/session/keep` | answer "has the meeting ended?" with keep recording (`stop_asking`: don't ask again in this meeting) |
| POST/DELETE | `/imports/file`, `/imports/file/{upload_id}` | M24: send a recording (raw body, name in `X-File-Name`) and get its title, date and length / discard it |
| GET/POST | `/imports` | M24: the import under way / make a meeting from the sent file |
| DELETE/POST | `/meetings/{id}/import`, `/meetings/{id}/import/retry` | M24: cancel (deletes the meeting) / try again after a failure |
| GET | `/meetings/{id}/transcript` | paginated segments, with `speaker_name` where the label is matched |
| GET | `/meetings/{id}/notes` | notes, rolling summary, final summary, status, token usage |
| POST/PATCH/DELETE | `/meetings/{id}/notes`, `/notes/{note_id}` | user add/edit (locks) / delete (tombstone) |
| PUT | `/meetings/{id}/manual-notes` | user notes (debounced autosave) |
| POST | `/meetings/{id}/notes/refresh` | on-demand incremental pass (202; coalesces) |
| GET/POST/DELETE | `/meetings/{id}/prep` | related meetings (with reasons, left out or not), open action items, decisions, open questions, brief, stale and busy flags, readiness / write (409 nothing related, all left out, busy, no key) / discard the brief (exclusions stay) |
| PATCH | `/meetings/{id}/prep/related` | leave a related meeting out of the brief, or bring it back (`meeting_id`, `excluded`) |
| GET | `/topics?min_meetings=2` | topics with their number of meetings and newest date (`0`: all), how many are hidden, finished meetings without topics, failed scans, backfill status |
| GET/PATCH/DELETE | `/topics/{id}` | a topic's meetings (newest first) with their cited decisions, open questions and action items / rename or describe (409 same name as another) / delete |
| POST | `/topics/{id}/merge` | move its meetings to `into_id` and delete it (409 into itself) |
| GET/POST/DELETE | `/topics/backfill` | status / find topics for finished meetings without any, oldest first (409 while running) / stop after the current meeting |
| GET/PUT | `/meetings/{id}/topics` | the meeting's topics, last scan and busy flag / set them (`topic_ids` kept or added, `new_names` created or matched by name; left out = removed) |
| POST | `/meetings/{id}/topics/scan` | find the meeting's topics again (409 not completed or busy, no key; 503 provider down) |
| GET/POST/PUT/DELETE | `/meetings/{id}/followup` | draft, busy flag, readiness and participants' emails / write (`instruction`, `replace`; 409 not finished, no notes, edited, no key) / save an edit / discard |
| GET/POST/DELETE | `/meetings/{id}/chat` | chat history and busy flag / ask (returns the saved question and answer; 409 while another is answered, no transcript or no key; 503 provider down) / clear |
| GET/POST | `/chat/threads` | conversations across meetings, most recent first / create (title, filters) |
| GET/PATCH/DELETE | `/chat/threads/{id}` | messages with resolved citations and sources, busy flag / rename or change filters / delete |
| POST | `/chat/threads/{id}/messages` | ask across meetings (returns the saved question and answer; same errors as meeting chat) |
| GET | `/meetings/{id}/export?format=md|txt|json&summary_only=` | download (dated filename); `summary_only` leaves out my notes and transcript (*Copy summary*) |
| GET | `/calendar` | on/off, macOS access (`not_asked`, `granted`, `denied`, `restricted`, `unavailable`), calendars (when granted), chosen ids |
| POST | `/calendar/access` | ask macOS for access (its prompt appears once; then it just reports) |
| GET | `/calendar/upcoming` | events from now to the end of tomorrow (`day`, attendees, `join_url`); empty with `reason` when off, not allowed or unreadable |
| GET | `/reminders` | open start reminders (event title, times, attendees, `join_url`, `draft_id`); empty when off or recording |
| POST | `/reminders/record` | `{id, join}`: make the meeting from the event (or start its draft) and record; returns `meeting_id`, `join_url` when `join`, `error` if it didn't start; 404 once closed. Ids go in the body because calendar ids can contain `/` |
| POST | `/reminders/dismiss` | `{id}`: *Not this one* (not asked again today) |
| GET/PATCH | `/settings` | non-secret settings (a retention change wakes the retention job; a calendar or reminder change checks reminders at once) |
| GET | `/settings/mcp-config` | M21: the Claude Desktop JSON and `claude mcp add` line for this install (command path and env; no secrets) |
| GET | `/llm/ollama/models` | M22: the models Ollama on this Mac has pulled, or `reachable: false` with the reason |
| GET | `/retention`, `/retention/preview?audio_retention_days=&meeting_retention_days=` | last run and its counts / what those settings would delete now (counts only) |
| POST | `/retention/run` | clean up now |
| GET | `/info` | app version and where the *next* meeting is processed (from Settings) |
| PUT/DELETE | `/settings/credentials/{provider}` | write-only; GET returns `{configured: bool}` |
| GET/POST | `/templates` | built-ins (General first) then custom ones / duplicate one (`{from_id, name?}`) as a custom template |
| GET/PATCH/DELETE | `/templates/{id}` | one template / edit or delete a custom one (built-ins 409); validation: 1–8 sections, one per kind, titles ≤ 80, guidance ≤ 500 |
| GET | `/meetings/{id}/template` | the template the meeting's notes use (its snapshot once recording started) |
| GET | `/action-items` | action items across meetings: `status`, `owner`/`no_owner`, `meeting_type`, `date_from`/`date_to` (local days), `due`, `q`, `limit`/`offset`; repeats grouped, counts per due group |
| GET | `/action-items/owners` | owners named on action items, one spelling each (for the filter) |
| GET | `/health` | readiness incl. model loaded, permissions |

WebSocket `/api/meetings/{id}/events`: server → client events `hello`
(snapshot), `session.state`, `session.end_check`, `import.progress`, `audio.level`, `source.status`, `audio.warning`,
`transcript.interim | final | gap`, `transcription.status`, `notes.updated`
(full notes view), `notes.status`, `ping`, `resync`. Each event has a monotonic `seq` within the server
process; every `hello` sets the client's baseline and the client then fetches
transcript lines newer than the last one it has, so reconnects and backend
restarts lose nothing. Browsers can't set WebSocket headers, so the session
token is sent as the subprotocol pair `["stenivo", token]` (never in the URL)
and the Origin must be a loopback host. A client that falls too far behind
loses only level updates; otherwise it receives `resync` and reconnects.

## 11. Frontend

Routes: `/meetings/new`, `/meetings/import`, `/meetings/:id/live`, `/meetings` (history),
`/meetings/:id` (detail, `?segment=N` opens the transcript at a line),
`/action-items`, `/topics` and `/topics/:id`, `/ask` and `/ask/:threadId`, `/templates`, `/settings`.

- **Active meeting**: compact header (title inline-edit, mode chips, mic/system
  meters with status dots, timer, Start/Pause/Resume/Stop, red REC badge);
  resizable two-pane body — live transcript (virtualised list, interim line in
  muted style, auto-scroll with "jump to live") | tabs: *AI notes* (sections,
  evidence chips → scroll transcript), *Ask* (questions about the meeting,
  answers with evidence chips, clear chat), *Prep* (the brief from earlier
  meetings) and *My notes* (markdown editor, autosave). Collapses to a single column under ~720 px so it fits beside a
  video call. When Stenivo asks whether the meeting has ended, a banner above
  the panes (focused, not a live region) shows why, the countdown, *Stop now*,
  *Keep recording* and *Don't ask in this meeting*; a meeting it stopped says
  so on its detail page, with the time anyone last spoke.
- **Start reminder** (M20): a banner under the header on every page, polled
  every 15 s and on window focus: "Record this meeting? Pricing review ·
  10:00–10:30 · 3 people" with *Record*, *Join and record* (when there is a
  link; opens it in the click itself so it isn't blocked as a pop-up) and
  *Not this one*. Recording goes through the consent reminder, then opens
  the live page (with the start problem, if any).
- **New meeting**: *Upcoming* (M19, when the calendar is on: Happening now,
  Later today, Tomorrow; time, title, number of people, a video icon; or why
  it can't be read, linking to Settings > Calendar); picking an event fills
  the title and participants and shows "From your calendar: 10:00–10:30" with
  *Clear*. Then title, mode, devices, type and template, participants;
  *Start recording* (after the consent reminder) or *Save for later*, which
  creates a draft without recording and opens it. A meeting from an event
  shows *Scheduled* with *Join* on its Details tab.
- **Saved meeting** (draft): tabs Prep (related meetings with reasons and
  *Leave out*/*Include*, *Write brief*/*Rewrite*, points linked to their
  meetings, suggested agenda with *Copy agenda*, a stale notice, Discard; open
  action items, decisions, open questions) · People · Details; *Start
  recording* and Delete in the header. Changing the title or participants
  refreshes the related meetings.
- **History**: search (debounced, full text), filters (type, status, date
  range, topic), sort, pages of 25, summary preview, delete with confirm. Filters
  live in the URL so Back returns to the same list.
- **Detail** (after Stop: finalizing, completed, needs attention): tabs
  AI notes (final summary + sections, evidence → Transcript tab) · Ask ·
  Follow-up (write with an optional instruction, edit, Copy, Open in Mail,
  Rewrite, Discard; "check names" warning) · Prep · Transcript · My notes · People (participants, speaker matching) · Details;
  Export menu and Delete. A completed meeting shows its topic chips under the
  header (each links to the topic; remove, *Add topic* with existing names
  suggested, "Finding topics…", or the failure with *Retry*).
- **Topics**: topics in 2 or more meetings (toggle for all) with their
  number of meetings and last date; "N meetings have no topics yet" with
  *Find topics* (progress, *Stop*); failed scans with *Retry*. A topic's page:
  rename and description, *Merge into* (picker + confirm), delete (confirm),
  and its meetings newest first with their decisions, open questions and
  action items (done ones struck through), each linking to the meeting.
- **Action items**: open items grouped by due (Overdue, This week, Later, No
  date) with counts that double as filters; status, owner, meeting type,
  meeting dates and search in the URL; each row has a done checkbox, owner,
  due date (with the words said as a tooltip), a link to the meeting at the
  supporting line, "also in N meetings" for repeats, and an inline editor
  (text, owner, due date).
- **Ask**: conversation list (new, select), title with rename and delete,
  filters (from/to date, meeting type; saved on the thread), questions and
  answers; each answer lists its source meetings with timestamp links that
  open the meeting at the cited line, and notes when it is partial or a
  source was deleted.
- **Settings**: Audio (default devices, echo gate), Transcription (provider,
  Whisper size + download), AI notes (provider, write-only API key, models,
  frequency, default template, find topics), Meeting end (on/off, silence wait, countdown),
  Calendar (on/off — asks macOS once —, access status with how to fix a
  denial and *Check again*, calendars to use, the start reminder and its lead
  time), Connections (M21: let MCP apps read meetings, include transcripts,
  the Claude Desktop and Claude Code setup with *Copy*), Retention (preview
  + confirm), Appearance.
  Each field saves on change; environment-locked fields are read-only. Device
  and model changes apply to the next recording; a meeting in progress keeps
  the Whisper model it started with.
- **Templates**: built-ins (read-only) and your own, each with *Duplicate*;
  custom ones have an editor (name, description, summary guidance, sections:
  kind, title, guidance, reorder, add/remove) and delete-with-confirm. New
  meeting shows the template the type picks with a *Change* select; the
  meeting page's Details tab shows the template used, and the AI notes use
  its section titles and order.
- Theme: system / light / dark via CSS variables; one shared preference for
  the sidebar toggle and Settings (stored locally, so it applies before the
  backend answers).

## 12. Security & privacy controls

- Bind 127.0.0.1; per-launch bearer token injected into the served page;
  strict CORS (none); WS origin check.
- Secrets only in Keychain; never returned by the API; redaction filter on
  logs scrubs `sk-` style tokens and known secret values.
- Content logging off by default (`STENIVO_LOG_CONTENT=false`); logs record
  ids, lengths, timings, token counts. Library loggers that would print SQL
  parameters or HTTP request bodies (`sqlalchemy.engine`, `aiosqlite`,
  `anthropic`, `httpx*`, `mcp`) are held at WARNING even at `STENIVO_LOG_LEVEL=DEBUG`.
- No network in tests: outside `-m live`, constructing the Anthropic client
  fails the test, and an `OllamaProvider` without a mock transport fails it too.
- External processing is explicit: a meeting records which providers saw its
  data; the start screen states "Audio stays on this Mac" vs "Audio is sent to
  <provider>".
- No auto-start, no calendar-triggered recording, no auto-sharing. The
  calendar (M19) is read when New meeting opens and, with start reminders
  (M20), once a minute for the next few minutes' events; it is never
  written, and event notes are only searched for a video link. A reminder
  only asks: recording needs a click and the consent reminder, and its
  notification carries no event content.
- MCP (M21): off until the user turns on Settings › Connections, and
  transcripts need a second switch. `stenivo-mcp` opens no port: only a
  process the user already runs can launch it, and that process could read
  the database file anyway. It opens the database read-only, shows finished
  meetings only, re-checks the settings on every call, labels meeting text
  as quoted content, and logs no queries or content. What a connected app
  reads goes to that app's AI provider, and the Settings text says so.
- Imported files (M24) are untrusted input: the extension is checked against a
  list, size and length are limited while the file arrives, the name only ever
  becomes a title, and it travels in a header because URLs are logged. Copies
  are private (0600), and leftovers are removed at startup.
- Data dir outside the repo; `.gitignore` additionally blocks `*.db`, audio,
  `.env`, exports.

## 13. Key risks and mitigations

| Risk | Mitigation |
|---|---|
| BlackHole setup friction; Multi-Output disables volume keys | Core Audio tap helper ("This Mac", M10) is the default on macOS 14.4+; BlackHole guided setup + watchdog remain for older macOS |
| Local Whisper latency/CPU on long meetings | faster-whisper `small` default on the Apple GPU (Metal, float16; int8 CPU fallback), beam search (5) for final lines and one greedy pass for interims, tokens capped per call (repetition loops once stalled the worker for 10–40 s); interim lines capped at 25 % of the transcription worker (they used to keep Whisper busy on every core and delay finals); `stenivo-soak` measures against budgets ([docs/soak-test.md](docs/soak-test.md)); `STENIVO_WHISPER_THREADS`; cloud provider opt-in |
| Speaker identification quality | Source-based labels (reliable); in person, local voice separation (sherpa-onnx CAM++ voiceprints, online grouping, lines split at voice changes by word timings, re-grouped at the end; optional "how many people"); voiceprints in memory only; user mapping and "same person" merge; `stenivo-speakers-check` measures it |
| Long sessions (2–4 h): memory, drift, sleep | Bounded queues, no in-RAM audio history, segment-level persistence, wall-clock + sample-clock timestamps. Sleep: `caffeinate -i` while recording (not while paused); a wall-vs-monotonic clock jump means the Mac slept anyway → notice to the user, devices recovered by the device-loss path; the meeting clock skips the sleep (`session/power.py`) |
| LLM cost/latency growth | Delta-only windows, prompt caching, coalesced triggers, per-call token ledger, configurable models |
| Hallucinated commitments | Evidence-required schema, null-unless-stated owner/due, validator, UI evidence links |
| Prompt injection via transcript | Data delimiting, no tools, evidence-linked output |
| Crash mid-meeting | Write-ahead persistence, WAL, startup recovery |
