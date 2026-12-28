#!/usr/bin/env bash
# Redraw packaging/macos/Stenivo.icns from icon.svg. Only needed after changing
# the drawing: the .icns is committed, so building the app needs no browser.
# Uses the installed Google Chrome (as the e2e tests do) to render the SVG.
set -euo pipefail
cd "$(dirname "$0")/.."
chrome="${CHROME:-/Applications/Google Chrome.app/Contents/MacOS/Google Chrome}"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

{
  echo '<style>body{margin:0}svg{display:block;width:1024px;height:1024px}</style>'
  cat packaging/macos/icon.svg
} > "$work/icon.html"
"$chrome" --headless --disable-gpu --user-data-dir="$work/profile" \
  --force-device-scale-factor=1 --window-size=1024,1024 \
  --default-background-color=00000000 \
  --screenshot="$work/1024.png" "file://$work/icon.html" >/dev/null 2>&1

set="$work/Stenivo.iconset"
mkdir "$set"
# No 16 or 32 px bitmaps: macOS 26 doesn't recognise the tile's shape in them and
# puts the icon on a grey plate. Left out, it scales the 64 px one down cleanly.
sips -z 64 64 "$work/1024.png" --out "$set/icon_32x32@2x.png" >/dev/null
for size in 128 256 512; do
  sips -z "$size" "$size" "$work/1024.png" --out "$set/icon_${size}x${size}.png" >/dev/null
  double=$((size * 2))
  sips -z "$double" "$double" "$work/1024.png" --out "$set/icon_${size}x${size}@2x.png" >/dev/null
done
iconutil --convert icns "$set" --output packaging/macos/Stenivo.icns
echo "Wrote packaging/macos/Stenivo.icns"
