#!/usr/bin/env bash
# One-time developer setup for Stenivo. Safe to re-run.
set -euo pipefail
cd "$(dirname "$0")/.."

say() { printf '\033[1m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[33m!!  %s\033[0m\n' "$*"; }

if [[ "$(uname -s)" != "Darwin" ]]; then
  warn "Stenivo targets macOS first; continuing, but audio capture is untested here."
fi

if ! command -v uv >/dev/null 2>&1; then
  echo "uv is required: brew install uv  (or see https://docs.astral.sh/uv/)" >&2
  exit 1
fi
if ! command -v npm >/dev/null 2>&1; then
  echo "Node.js 20+ is required: brew install node" >&2
  exit 1
fi

say "Installing Python 3.12 (if needed) and backend dependencies"
uv python install 3.12
uv sync

say "Installing frontend dependencies"
(cd frontend && npm ci)

if [[ -d .git ]]; then
  say "Installing git pre-commit hooks"
  uv run pre-commit install
fi

say "Creating the private data directory"
uv run python -c 'from stenivo.config import Settings, ensure_data_dirs; s = Settings(); ensure_data_dirs(s); print(s.data_dir)'

if [[ "$(uname -s)" == "Darwin" ]]; then
  say "Building the system-audio helper (records call audio without BlackHole)"
  scripts/build-tap.sh
  if [[ -x native/stenivo-tap/.build/release/stenivo-tap ]] \
    && [[ "$(native/stenivo-tap/.build/release/stenivo-tap --check)" == *'"supported":true'* ]]; then
    say "System audio: 'This Mac' is available (BlackHole is optional)"
  elif system_profiler SPAudioDataType 2>/dev/null | grep -qi blackhole; then
    say "BlackHole detected — system-audio capture is available"
  else
    warn "System-audio capture (virtual meetings) needs macOS 14.4+ with Swift, or BlackHole:"
    warn "  brew install blackhole-2ch   then follow README > System audio setup"
  fi
fi

say "Done. Start developing with: scripts/dev.sh"
