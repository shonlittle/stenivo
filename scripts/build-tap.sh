#!/usr/bin/env bash
# Build native/stenivo-tap, the helper that records this Mac's system audio
# without BlackHole (macOS 14.4+). Rebuilds only when its sources changed.
# Without the Swift toolchain Stenivo still works, using BlackHole.
set -euo pipefail
cd "$(dirname "$0")/../native/stenivo-tap"

binary=".build/release/stenivo-tap"
if [[ "$(uname -s)" != "Darwin" ]]; then
  exit 0
fi
if ! command -v swift >/dev/null 2>&1; then
  echo "!!  Swift not found: system audio will need BlackHole. Install Xcode or: xcode-select --install" >&2
  exit 0
fi
if [[ -x "$binary" && -z "$(find Package.swift Sources -newer "$binary" -print -quit)" ]]; then
  exit 0
fi
swift build -c release --quiet
echo "Built native/stenivo-tap/$binary"
