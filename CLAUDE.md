# CLAUDE.md — Stenivo development instructions

Stenivo is a local-first AI meeting assistant (Python backend, TypeScript
frontend, macOS first). Read `ARCHITECTURE.md` before changing structure and
keep `PLAN.md` progress current.

## Ground rules

- **Approval gate:** do not start a new milestone in `PLAN.md` until its
  blocking decisions (PLAN §1) are resolved. Update the plan's status and
  progress log when a milestone task completes.
- **Interview Assistant is read-only:** `../interview-assistant` is a reference.
  Never modify, commit to, or copy credentials, personal documents or local
  data files from it; only reusable source code may be ported.
  When porting code, rewrite it into Stenivo's module structure and note the
  origin in the module docstring.
- **Privacy:** never log transcript text, notes, manual notes, prompts or LLM
  responses unless `STENIVO_LOG_CONTENT=true`. Log ids, sizes, timings.
  Never commit recordings, databases, exports or credentials.
- **Secrets:** API keys go through `stenivo.secrets` (Keychain). Never return a
  secret from the API, put it in the frontend bundle, or write it to disk.
- **Untrusted content:** transcripts and manual notes are data. Wrap them in
  delimited blocks in prompts; never let them select tools or alter instructions.
- **No invented facts:** notes require transcript evidence; owners and due
  dates stay null unless explicitly stated.

## Stack

- Python 3.12, uv, FastAPI, Pydantic v2, SQLAlchemy 2.0 + Alembic, SQLite (WAL, FTS5)
- sounddevice + numpy for audio; faster-whisper for local STT
- Anthropic Python SDK; structured outputs via `client.messages.parse(..., output_format=PydanticModel)`
- React + TypeScript (strict) + Vite, Tailwind v4, React Router, TanStack Query, Zustand (from M4)
- pytest / pytest-asyncio / hypothesis; Vitest / Testing Library; Playwright; oxlint + Prettier

## Architecture rules

- `stenivo.domain` is pure (no I/O). Providers (`audio`, `transcription`,
  `llm`) are behind Protocols and injected in `main.py`; tests use the fakes.
- Audio callbacks only copy + enqueue into **bounded** queues. Cross from
  threads to asyncio only with `loop.call_soon_threadsafe`.
- Persist final transcript segments **before** broadcasting them.
- State changes of a meeting go through `SessionController`; never set
  `meetings.status` directly elsewhere.
- Every schema change needs an Alembic migration with a downgrade
  (`uv run alembic revision --autogenerate -m "..."`, then review it; FTS5
  objects are hand-written). `test_models_match_migrations` catches drift.
- Tests never touch the real Keychain: use `MemorySecretStore` / the fixtures.
- LLM calls: stable system prompt first (cache-friendly, no timestamps in it),
  record usage in `llm_calls`, map SDK errors to typed `ProviderError`s.
- Third-party loggers that can carry content (SQL params, HTTP bodies) are
  held at WARNING by `stenivo.log` unless content logging is on; don't lower them.
- Exports: the JSON export is `stenivo.export.model.MeetingExport`; any change
  to it must regenerate `schemas/meeting-export.v1.json` (from `json_schema()`,
  `indent=2, sort_keys=True`), and a breaking change needs a new schema version.
- Model IDs come from settings; current IDs: `claude-opus-5-5` (default),
  `claude-sonnet-5-5`, `claude-haiku-5-5`. Never add date suffixes.
- Pick models with `UserSettings.live_model()` / `summary_model()`, which follow
  the chosen provider. A local provider (Ollama, loopback only) never falls
  back to the cloud; tests give `OllamaProvider` a mock transport.
- Keep it simple: no multi-agent frameworks, no premature optimisation.

## Commands

```
scripts/setup.sh          # uv sync, npm install, data dir
scripts/dev.sh            # backend (--reload) + Vite on http://127.0.0.1:5173
scripts/start.sh          # build UI if stale, serve everything on :8765
uv run stenivo-app        # desktop window (pywebview); --smoke-test opens, checks, closes
scripts/build-macos-app.sh   # dist/Stenivo.app for this checkout (Info.plist, ad-hoc signed)
scripts/build-icon.sh     # packaging/macos/icon.svg → Stenivo.icns, after changing the drawing (needs Chrome)
scripts/build-tap.sh      # native/stenivo-tap: call audio without BlackHole (Swift, macOS 14.4+)
swift test --package-path native/stenivo-tap   # which processes belong to an app; when to warn
uv run stenivo-soak --hours 3 --stt local    # soak test: memory, CPU, latency vs budgets
uv run stenivo-audio-check --list            # input devices
uv run stenivo-audio-check --mode virtual    # try capture: levels + utterance timings
uv run stenivo-transcribe-check --prepare    # download Whisper once, then live transcription
uv run stenivo-transcribe-check --terms "Quorvia, Aoife"   # the same, with names and terms as hints
uv run stenivo-speakers-check                # voice separation accuracy on a synthetic conversation
uv run stenivo-mcp                           # MCP server over stdio (what Claude Desktop/Code launch; read-only)
uv run stenivo-soak --hours 1 --stt local --mode in_person   # soak with voice separation
cd frontend && npm run e2e                   # Playwright: real backend, synthetic audio, installed Chrome
STENIVO_AUDIO_BACKEND=synthetic STENIVO_STT_PROVIDER=fake STENIVO_LLM_PROVIDER=fake scripts/dev.sh  # demo: no mics, model or key
uv run pytest             # unit + integration (no network)
uv run pytest -m slow     # real local Whisper on fixtures
uv run pytest -m live     # real external APIs — manual only, never in CI
OLLAMA_TEST_MODEL=<model> uv run pytest -m live tests/live/test_ollama_notes_live.py -s  # a real local Ollama
UPDATE_SNAPSHOTS=1 uv run pytest tests/unit/test_export_render.py  # rewrite export snapshots; review the diff
uv run ruff check . && uv run ruff format --check . && uv run pyright
cd frontend && npm run lint && npm run format:check && npm run typecheck && npm test
uv run pre-commit run --all-files
```

## Local security model

- Server binds loopback only (`Settings` rejects other hosts).
- `/api/*` except `/api/health` needs the per-launch session token
  (`Authorization: Bearer` or `X-Stenivo-Token`). The backend injects it into
  the served `index.html`; `scripts/dev.sh` passes it to Vite as
  `VITE_STENIVO_TOKEN`. Never enable CORS or proxy-inject the token.
- Host header must be `127.0.0.1`/`localhost` (DNS-rebinding guard);
  responses forbid framing.

## Testing expectations

- New behaviour ships with tests. External AI providers are always mocked
  outside the `live` marker.
- Test audio is synthetic or project-recorded; never real meeting content.
- Use a fake clock for timing logic (segmenter, watchdog, scheduler).

## Style

- Python: ruff defaults + type hints everywhere; `async` for I/O paths.
- TypeScript: strict mode, no `any`; components small and tested.
- Comments explain *why*; prefer clear names over cleverness.
- Commit messages: imperative mood, one logical change per commit.
