#!/usr/bin/env bash
# Run Stenivo the way a user would: build the UI once, serve it from the backend.
set -euo pipefail
cd "$(dirname "$0")/.."

if [[ ! -f frontend/dist/index.html || -n "$(find frontend/src frontend/index.html -newer frontend/dist/index.html -print -quit)" ]]; then
  (cd frontend && npm run build)
fi

scripts/build-tap.sh
exec uv run stenivo
