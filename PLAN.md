# Stenivo Implementation Plan

> Status legend: ☐ not started · ◐ in progress · ☑ done · ⏸ blocked on decision
>
> **Current state:** Architecture approved 2026-12-03 with all recommended
> options (D1–D5, D7–D9). D6 (cloud STT vendor) is still open and only blocks M3b.
> M0–M7 merged (PRs #1–#8). M8 implemented on branch `m8-hardening`; its
> clean-account README walkthrough needs the user. M3b waits for D6.

## 1. Decisions (approved 2026-12-03 unless marked open)

| # | Decision | Recommendation | Alternatives | Blocks |
|---|---|---|---|---|
| D1 | Web framework | FastAPI (async, WebSockets, Pydantic) | Keep Flask + SSE | M0 |
| D2 | Frontend | React + TypeScript + Vite + Tailwind | Vanilla TS; Svelte | M0 |
| D3 | App shell | Browser tab during dev → pywebview window in M8 | Tauri; Electron; browser only | M8 |
| D4 | System audio | BlackHole in Phase 1; Swift Core Audio tap helper in Phase 1.5 | Tap helper in Phase 1; BlackHole only | M2, P1.5 |
| D5 | Default STT | Local faster-whisper (`base`), interim via re-transcription | Cloud streaming default | M3 |
| D6 | Optional cloud STT vendor — **OPEN** | Deepgram *or* AssemblyAI (pick one) | OpenAI realtime transcription; none in Phase 1 | M3b |
| D7 | LLM models | `claude-opus-5-5` for incremental + final; user-selectable | Sonnet 5.5 (IA's model) or Haiku 5.5 for incremental pass | M5 |
| D8 | Python tooling | uv + Python 3.12 | pip + venv | M0 |
| D9 | Raw audio retention default | Off | On, N days | M2 |

## 2. Assumptions (low-risk, reversible — proceeding unless told otherwise)

- Single user, single machine, one active recording at a time.
- English transcription first; language is a stored per-meeting field.
- Apple Silicon Mac, macOS 14+ (this machine: macOS 26, arm64).
- Data in `~/Library/Application Support/Stenivo/`; never in the repo.
- Meeting chat, templates beyond "General", RAG, integrations are designed for
  but not built in Phase 1.
- Code ported from Interview Assistant is rewritten into Stenivo modules (no
  history, no files copied wholesale); origin noted in module docstrings.

## 3. Phase 1 milestones

Dependencies: M0 → M1 → (M2 ∥ M5a) → M3 → M4 → M5 → M6 → M7 → M8.
M5a (LLM provider + schemas with a fake transcript) can proceed in parallel with M2/M3.

### M0 — Repository foundation ☑
Tasks: `pyproject.toml` (uv, Python 3.12), package skeleton per ARCHITECTURE §4,
ruff/pyright/pytest config, pre-commit, Vite React-TS app in `frontend/`,
`scripts/setup.sh` + `scripts/dev.sh` (backend + Vite with proxy), GitHub
Actions CI (lint, type-check, unit tests, frontend build), logging with
redaction filter, settings loader, data-dir bootstrap.
Acceptance: `scripts/setup.sh && scripts/dev.sh` serves a "Stenivo" page from a
fresh clone; CI green; `pytest` runs; no secrets or data paths in repo.
Tests: logging redaction; settings precedence (env > .env > defaults; the DB
layer joins in M1).
Delivered: uv/Python 3.12 project, FastAPI app (`/api/health`, `/api/info`),
loopback-only host validation, per-launch session token, Host-header and
security-header middleware, SPA serving with token injection, JSON logs with
secret redaction and opt-in content logging, private 0700 data dir, React +
TS + Tailwind shell (nav, light/dark/system theme, Local/External processing
badges), `scripts/setup.sh|dev.sh|start.sh`, pre-commit, GitHub Actions CI.
41 backend + 17 frontend tests. Frontend lint is oxlint (Vite's current
default) instead of ESLint.

### M1 — Persistence & meeting domain ☑
Tasks: SQLAlchemy models + Alembic baseline for the ARCHITECTURE §9 schema,
WAL mode, FTS5 tables + triggers, repositories, meeting CRUD + search API,
Keychain-backed credentials API (write-only), retention service skeleton.
Acceptance: create/edit/list/search/delete meetings through the API; delete
removes all child rows and FTS rows; migrations run up/down cleanly on an empty
and a populated DB.
Tests: repository unit tests (tmp DB), migration round-trip, FTS search,
cascade delete, API tests with httpx, credentials never echoed.
Delivered: async SQLAlchemy 2.1 + aiosqlite, Alembic baseline `0001` (all
§9 tables, FTS5 + triggers), migrations run automatically at startup with a
0600 database file; meetings repository (CRUD, participants, manual notes,
transcript paging, bm25 search with safe query building, filters, sort,
pagination, full cascade delete incl. audio files); built-in template sync;
settings store (env-locked > saved > default); Keychain credentials
(write-only API, runtime log redaction); retention service (startup + daily).
API: `/api/meetings` (+ `/{id}`, `/manual-notes`, `/transcript`),
`/api/templates`, `/api/settings`, `/api/settings/credentials/{provider}`.
116 backend tests, 96 % coverage. Status `ready` was dropped: meetings go
`draft → recording` directly.

### M2 — Audio capture engine (ported from IA) ☑
Tasks: `devices.py` (enumeration, BlackHole hint, hot-plug refresh),
`capture.py` (bounded queue, status flags), `segmenter.py` (+timestamps),
`pipeline.py` (level meter, echo gate, watchdog, device-loss detect & retry),
`sources.py` (`SoundDeviceSource`, `FileSource`), pause/resume semantics,
mic-permission probe, optional FLAC retention.
Acceptance: three modes capture correctly on this Mac; meters update ~10 Hz;
unplugging a USB mic mid-recording shows "mic lost", system stream continues,
re-plugging resumes automatically; 2-hour synthetic run keeps RSS flat.
Tests: segmenter (silence, max length, min length, timestamps across pauses),
echo gate, watchdog timing (fake clock), device-loss state machine with a fake
backend, level computation, FileSource-driven pipeline.
Delivered: `stenivo.audio` (backend seam, devices, bounded capture with
downmix and 16 kHz resampling fallback, segmenter with timestamps and
pre-roll, level meter, pause-aware meeting clock, per-source pipeline with
echo gate, system-audio watchdog, mic-permission heuristic, device-loss
detection and automatic re-open, capture engine that drains on stop, FLAC
recorder), `GET /api/devices[?refresh=true]`, `stenivo-audio-check` CLI.
Verified on this Mac: system-only (speech into BlackHole → 2 utterances,
correct timing), in-person (mic opens, live signal, no permission warning) and
virtual (both sources together). Physically unplugging a device was not tried;
the loss/recovery path is covered with a fake backend. Soak: 2 h synthetic
meeting through a pipeline, memory flat (slow test, run in CI). 164 tests.
Backend CI now runs on macOS. Nothing in M2 records yet without the session
controller (M4); raw-audio retention is wired but off by default.

### M3 — Real-time transcription ☑ (M3b open)
Tasks: provider protocol, faster-whisper provider (model download on first
run with progress), interim-by-re-transcription, system-first prioritisation,
hallucination filter, finals persisted before broadcast, retry/backoff and
bounded audio spool, `fake` provider. **M3b** (after D6): cloud streaming
provider with diarization + "External" labelling.
Acceptance: speech appears as interim within ~2 s and final within ~3 s of
pause on `base`; segments carry correct source, label, timestamps; killing the
provider mid-meeting produces a visible gap marker and recovery, no crash.
Tests: event mapping, ordering, persistence-before-broadcast, retry/backoff,
spool bounds, WAV fixture → expected text (local model, marked `slow`).
Delivered: `stenivo.transcription` (Transcriber protocol, faster-whisper
provider with explicit model download, noise filter, fake provider,
per-meeting service), partial-speech events from the audio pipeline,
`TranscriptRepository` (segments, gap segments, provider/external marking),
`GET /api/transcription`, `POST /api/transcription/prepare`,
`stenivo-transcribe-check` CLI. Verified live on this Mac (speech into
BlackHole → interim lines while speaking, finals 1.5 s after each sentence,
correct timestamps). The backlog is kept in memory (bounded) instead of an
on-disk spool. 197 tests incl. real-Whisper (slow; skipped when the model is
not downloaded, e.g. in CI). M3b (cloud provider) still waits for D6.

### M4 — Session lifecycle & live screen ☑
Tasks: `SessionController` FSM, recording spans, WebSocket channel with `seq`
+ resync, startup recovery of interrupted meetings, consent reminder, app
layout/nav, New Meeting flow (mode, devices, title, type), Active Meeting screen
(controls, timer, meters, status, live transcript, manual notes autosave,
resizable panes, narrow layout), light/dark themes.
Acceptance: start → pause → resume → stop works from the UI; timer excludes
paused time; killing the backend mid-recording and restarting shows the meeting
as interrupted with transcript intact and offers resume/finalise.
Tests: FSM transition table (incl. illegal transitions), recovery,
WS reconnect/resync, Vitest for controls & transcript list, Playwright happy path
with fake audio + fake STT.
Delivered: `domain/session.py` (transition table), `SessionStore`
(compare-and-set status changes, spans, durations, crash recovery),
`SessionController` (one live session; persist-then-act; device/model checks;
5 s duration heartbeat; shutdown leaves the meeting resumable), `EventHub`
(seq-numbered fan-out; slow clients lose only level updates, else resync),
session REST + WebSocket (token as subprotocol, Origin check),
`STENIVO_AUDIO_BACKEND=synthetic` for demos/e2e. UI: New Meeting (mode,
devices, type, participants, speech-model download, consent reminder), live
meeting screen (editable title, REC badge, timer, meters, controls,
interrupted/degraded/device banners, transcript with interim lines and
jump-to-live, autosaved notes, resizable panes, tabs under 720 px), global
REC indicator + window title. Verified in the browser, including a real
backend restart mid-recording (meeting became interrupted, then resumed with
the timeline continuing). Two bugs found that way and fixed: source status
lost at start, and events ignored after a backend restart (seq baseline now
resets on every `hello`). Tests: 237 backend (+2 slow), 39 frontend, 1 Playwright e2e
(runs in CI on macOS with the installed Chrome). Meeting detail reuses the
live screen until M7; "finish" completes directly until M6 adds post-meeting
processing.

### M5 — Incremental AI notes ☑
Tasks: `LLMProvider` + Anthropic implementation (`messages.parse`, Pydantic
`output_format`, prompt caching, typed error mapping, retries), `NotesDelta`
schemas & validators, General template definition, scheduler (time + word
thresholds, coalescing, single-flight), merge + dedupe, user-edit locking,
notes revisions, `llm_calls` ledger, AI notes panel with evidence links and
inline edit.
Acceptance: during a 30-minute scripted meeting notes appear and update without
duplicates; every item links to evidence; no owner/due unless stated in the
transcript; LLM outage shows a non-blocking banner and recovers; token use per
call is bounded and visible.
Tests: schema validation, merge/dedupe (unit + hypothesis property tests),
"no invented owner/due" validator, scheduler coalescing (fake clock), provider
failure/retry with a fake, golden-transcript tests with recorded fake outputs.
Optional `live` marked eval suite against the real API (manual run only).
Delivered: `llm/` (`LLMProvider` Protocol, typed `ProviderError`s,
`AnthropicProvider` with `messages.parse` + Pydantic output, cached system
prompt, SDK retries, refusal/truncation handling; `ScriptedLLMProvider` for
tests, `DemoLLMProvider` for `STENIVO_LLM_PROVIDER=fake`), `notes/` (delta
schema, cache-stable prompts with delimited and escaped data blocks, a
validator that drops unsupported items and strips owners/due dates not said in
the cited speech, deterministic merge/dedupe with rapidfuzz, locks and
tombstones, fake-clock scheduler with coalescing, single flight, a 3× max
wait for short meetings and exponential backoff), `NotesService` (window of
≤ 2,500 new words per call, so cost stays bounded; flush on stop/finish;
resumes after an interruption), `NotesRepository` (one transaction per pass,
revision snapshots, rolling summary + last processed segment), `llm_calls`
ledger, notes REST (`GET`, `refresh`, user add/edit/delete) and
`notes.updated`/`notes.status` events. UI: AI notes panel (default side tab)
with sections, summary so far, evidence chips that scroll to and highlight the
transcript line, inline edit, done checkbox, delete, non-blocking failure
banner and token-use footer. Found while verifying: a log field name that
crashed passes when INFO logging was on, and that SQL parameters and SDK
request bodies would reach logs at DEBUG; library loggers are now held at
WARNING unless content logging is on. Tests: 283 backend (+2 slow, +1 live
eval), 48 frontend, 1 Playwright e2e (now includes AI notes). The live eval
has not been run here (no API key in this environment).

### M6 — Post-meeting processing & export ☑
Tasks: stop → drain audio → finalise transcription → final summary
(map-reduce for long transcripts) → consolidate/dedupe → save → `completed`;
retryable `needs_attention`; manual notes preserved verbatim; exporters
(Markdown, plain text, JSON with schema version), copy summary.
Acceptance: a stopped meeting reaches `completed` with summary, decisions,
actions, unresolved questions; failure leaves a retry button and all data;
exports open cleanly and round-trip JSON schema validation.
Tests: finalisation pipeline with fakes, chunking boundaries, exporter
snapshot tests, JSON schema test.
Delivered: stop now returns once capture has stopped and the last audio is
transcribed; post-meeting processing runs in the background while the
meeting is `finalizing` (another meeting can be recorded meanwhile). The
`Finalizer` (`notes/finalize.py`) runs the last incremental pass, then one
call with the whole transcript, the running notes and the user's notes
(read-only context), or — over 50,000 words — condenses 20,000-word parts
first (map) and works from those digests (reduce). Its answer goes through
the same validation as live passes; the model's merges are checked (only
unlocked AI items of the same section can be folded away), then the
deterministic dedupe runs, all in one transaction with a revision snapshot,
the final summary (replaced on retry) and the meeting's summary preview.
A failure (no key, service down, unusable answer) leaves the meeting in
`needs_attention` with every line and note kept, the reason in the session
snapshot (`attention`) and a *Retry summary* button; a missing key is not
counted as a call or as external processing. Shutdown while finalizing
leaves the meeting interrupted (finishable); deleting waits until it ends.
Exports: `GET /api/meetings/{id}/export?format=md|txt|json` (dated ASCII
filename, `summary_only` for *Copy summary*), JSON validated against the
committed schema `schemas/meeting-export.v1.json`. UI: final summary at the
top of AI notes, unresolved questions first, Export menu (Markdown, text,
JSON, copy summary), finalizing and needs-attention banners. Tests: 317
backend (+2 slow, +1 live eval), 53 frontend, 1 Playwright e2e (now stops,
reads the summary and downloads the Markdown export). The live eval has not
been run here (no API key in this environment).


### M7 — History, detail, settings ☑
Tasks: history list (search, sort, filter, preview, delete), meeting detail
tabs, participant editing & speaker-label mapping, settings screens (devices,
providers, model, credentials, frequency, default template, retention, theme),
retention job, Templates screen (read-only "General" + "coming soon").
Acceptance: all Phase 1 UI requirements in the brief are reachable and
functional; changing providers takes effect on the next meeting; retention
deletes audio/meetings on schedule.
Tests: API + component tests per screen, Playwright: create → record (fake) →
stop → find in history → export → delete.
Delivered: History (full-text search, type/status/date filters, sort, pages,
summary preview, delete with confirm; filters kept in the URL). After Stop the
meeting page becomes a tabbed detail view (AI notes, Transcript, My notes,
People, Details) with Export and Delete. People: participants are edited in
place (an `id` keeps a participant and its speaker matches) and each speaker
label heard can be matched to one; the transcript, Markdown/text/JSON exports
show the name (export schema unchanged). Settings screen: default devices,
echo gate, transcription provider and Whisper size (switching sizes no longer
needs a restart and never affects a meeting already recording), AI provider,
write-only API key (Keychain), models, notes frequency, default template,
retention, theme (one shared preference). `/api/info` now reports the
providers chosen in Settings. Retention: the current settings decide (so a
shorter period applies to older audio), audio of meetings still recording or
summarising is kept, `GET /api/retention` + `/preview` + `POST /run`, the job
wakes right after a retention change, and the UI previews and confirms any
change that would delete data. Templates screen: General (read-only) plus
the coming-soon list. Saving `null` resets a setting to its default, so audio
retention offers periods up to 10 years rather than "forever". Tests: 329
backend (+2 slow, +1 live eval), 67 frontend, 2 Playwright e2e.

### M8 — Hardening & packaging ◐
Tasks: 3-hour soak test (memory, CPU, latency), sleep/wake handling,
collapse the sidebar on narrow windows (beside a video call it takes ~40 %),
error-copy review, accessibility pass, pywebview shell (always-on-top toggle,
recording indicator in title), Info.plist usage strings, docs refresh.
Acceptance: soak test within budgets (documented); app launches from one
command or bundle; README walkthrough verified on a clean user account.
Delivered: `stenivo-soak` (real server process, looped text-to-speech audio
for Whisper, memory/CPU/latency sampling, budgets in `docs/soak-test.md`);
its first runs showed interim lines keeping Whisper busy on every core
(343 % CPU, final lines delayed), so interims are now capped at 25 % of the
transcription worker (152 %, p95 5.2 s on a 2-minute run) and
`STENIVO_WHISPER_THREADS` is available. 3-hour run (local Whisper, continuous speech): all budgets met — memory +3 MB after warm-up, CPU 151 %, p95 5.8 s, no latency drift, 0 errors; see `docs/soak-test.md`. After testing with a real conversation, the default became Whisper `small` with beam search (5) for final lines, run on the Apple GPU (`STENIVO_WHISPER_DEVICE`, CPU fallback); per-call token caps and no temperature retries for live lines removed 10–40 s stalls from repetition loops. 3-hour run on the new defaults: CPU 24 %, p95 1.6 s, memory flat, 0 errors.
Sleep/wake: `caffeinate -i` while recording (released while paused), sleep
detected from a wall-vs-monotonic clock jump → a self-clearing notice;
devices recover through the existing device-loss path. Desktop: `stenivo-app`
(server thread + pywebview window, keep-on-top pin, title mirrors ● REC,
confirm before quitting while recording, downloads allowed, `--smoke-test`),
`scripts/build-macos-app.sh` → ad-hoc-signed `dist/Stenivo.app` with
`packaging/macos/Info.plist` (microphone and audio-capture usage strings).
UI: sidebar folds to an icon rail under 960 px (toggle either way), skip
link, visible keyboard focus, WAI-ARIA tabs with arrow keys, reduced motion,
AA contrast for text on accent/recording buttons in both themes (new
`on-accent`/`on-recording` tokens; dark mode was ~2.8:1). Error copy: device,
Keychain, deleted-meeting and can't-start messages now say what to do.
Not done here: the README walkthrough on a clean macOS account and the
microphone prompt of the bundle (both need the user).

## 4. Phase 1.5 (after Phase 1 sign-off)
- Swift Core Audio process-tap helper (`native/`), `TapHelperSource`, removes BlackHole requirement.
- Cloud STT provider if not done in M3b.
- Per-app audio capture (only the meeting app) via the tap helper.

## 5. Phase 2 (designed for, not built)
- Templates: registry already drives extraction schemas; add the 11 templates + custom editor.
- Meeting chat: retrieval over FTS + embeddings (sqlite-vec), grounded answers with segment citations.
- Cross-meeting: commitments tracker, recurring topics, follow-up drafts, prep briefs.

## 6. Phase 3 (designed for, not built)
Calendar (Google/Outlook) metadata import, Drive/Notion/Slack/Teams export,
MCP server over the meeting store, local LLM (Ollama/MLX) provider, mobile companion.

## 7. Testing strategy summary
- Unit tests by default; no network; fakes for audio, STT, LLM.
- `slow` marker: real local Whisper on WAV fixtures. `live` marker: real APIs (manual, never CI).
- Audio fixtures are synthetic or recorded by the developer for the project — never real meeting content.
- Coverage target 85 % for `domain`, `notes`, `session`, `storage`.

## 8. Progress log
| Date | Change |
|---|---|
| 2026-12-03 | Interview Assistant analysed; architecture, plan, docs drafted for review. |
| 2026-12-03 | Architecture approved (D6 open). M0 implemented and verified locally. |
| 2026-12-03 | M0 pushed as PR #1. M1 (persistence, search, settings, credentials, retention) implemented. |
| 2026-12-03 | PR #1 and #2 merged; `main` protected. M2 (audio capture engine) implemented and checked on real devices. |
| 2026-12-03 | PR #3 merged. M3 (local real-time transcription) implemented; Whisper base model downloaded with approval and verified live. |
| 2026-12-03 | M3 CI formatting fix pushed. M4 (session lifecycle, live meeting UI) implemented and checked in the browser and Playwright. |
| 2026-12-03 | PR #4 and #5 merged. M5 (incremental AI notes) implemented and checked in the browser with the demo provider. |
| 2026-12-03 | PR #6 merged. M6 (post-meeting summary, consolidation, retry, exports) implemented and checked in the browser, including the no-key failure and retry. |
| 2026-12-04 | PR #7 merged. M7 (history, meeting detail, people and speakers, settings, retention, templates) implemented and checked in the browser and Playwright. |
| 2026-12-04 | PR #8 merged. M8 (soak test, interim CPU cap, sleep/wake, desktop window and app bundle, accessibility, error copy) implemented; 3-hour soak run. |
| 2026-12-05 | M8: after a real-conversation test, Whisper `small` + beam search on the Apple GPU became the default; repetition-loop stalls fixed; 3-hour soak passed (CPU 24 %, p95 1.6 s). |
