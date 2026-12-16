#!/bin/sh
# Development only. Ship the PNGs so the app and browser need no SVG renderer.
set -eu
cd "$(dirname "$0")/.."
for size in 16 32 48 128 256; do
    inkscape artwork/focusdesk.svg --export-width="$size" --export-filename="extension/icon-$size.png"
done
