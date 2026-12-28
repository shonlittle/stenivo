#!/usr/bin/env bash
# Build dist/Stenivo.app: a double-clickable app that runs this checkout.
#
# The bundle holds the Info.plist (name, microphone usage text), the icon and a
# small launcher; the code, virtual environment and data stay where they are, so
# rebuild the app after pulling changes to the UI. Not for distribution: it
# is ad-hoc signed and points at this folder.
set -euo pipefail
cd "$(dirname "$0")/.."
repo="$(pwd)"

uv sync --quiet
(cd frontend && npm run build)
scripts/build-tap.sh

version="$(uv run python -c 'import stenivo; print(stenivo.__version__)')"
app="dist/Stenivo.app"
rm -rf "$app"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
sed "s/@VERSION@/${version}/g" packaging/macos/Info.plist > "$app/Contents/Info.plist"
cp packaging/macos/Stenivo.icns "$app/Contents/Resources/Stenivo.icns"

# The system-audio helper ships inside the bundle; macOS asks for "System
# Audio Recording" on behalf of Stenivo.app, which starts it.
tap_env=""
if [[ -x native/stenivo-tap/.build/release/stenivo-tap ]]; then
  cp native/stenivo-tap/.build/release/stenivo-tap "$app/Contents/MacOS/stenivo-tap"
  tap_env="export STENIVO_TAP_HELPER=\"\$(dirname \"\$0\")/stenivo-tap\""
fi

# Finder starts apps with a minimal environment: everything needed is absolute.
cat > "$app/Contents/MacOS/Stenivo" <<LAUNCHER
#!/bin/bash
${tap_env}
cd "${repo}" || exit 1
exec "${repo}/.venv/bin/stenivo-app" "\$@"
LAUNCHER
chmod +x "$app/Contents/MacOS/Stenivo"

plutil -lint "$app/Contents/Info.plist" >/dev/null
if command -v codesign >/dev/null; then
  codesign --force --deep --sign - "$app" >/dev/null 2>&1 || echo "Ad-hoc signing skipped"
fi
echo "Built $app — open it from Finder, or: open $app"
