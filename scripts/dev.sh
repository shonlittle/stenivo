#!/usr/bin/env bash
# Development: backend with auto-reload + Vite dev server with hot reload.
# Open http://127.0.0.1:5173 (Vite proxies /api to the backend).
set -euo pipefail
cd "$(dirname "$0")/.."

# One random session token shared by the backend and the Vite dev page.
# It never leaves this machine and changes on every run.
STENIVO_SESSION_TOKEN="${STENIVO_SESSION_TOKEN:-$(uv run python -c 'import secrets; print(secrets.token_urlsafe(32))')}"
export STENIVO_SESSION_TOKEN
export VITE_STENIVO_TOKEN="$STENIVO_SESSION_TOKEN"
export STENIVO_PORT="${STENIVO_PORT:-8765}"

uv run stenivo --reload &
backend_pid=$!
trap 'kill "$backend_pid" 2>/dev/null || true; wait "$backend_pid" 2>/dev/null || true' EXIT INT TERM

for _ in $(seq 1 50); do
  if curl -fsS "http://127.0.0.1:${STENIVO_PORT}/api/health" >/dev/null 2>&1; then break; fi
  sleep 0.2
done

printf '\n\033[1mStenivo dev UI: http://127.0.0.1:5173\033[0m\n\n'
cd frontend && npm run dev
