#!/bin/sh
# Optional: pack the pure-Zerolang standalone macOS core (no TUI) to
# bin/pi-zero-core-darwin-arm64 from the same .hex the unified build embeds.
set -eu
cd "$(dirname "$0")/.."
export PATH="$HOME/.zerolang/bin:$PATH"
zero --version | grep '^zero 0\.12\.0 '
python3 scripts/link_darwin_arm64.py
zero lint-offsets --file bin/pi-zero-darwin-arm64.hex --json
zero pack --file bin/pi-zero-darwin-arm64.hex --out bin/pi-zero-core-darwin-arm64 --executable
if [ "$(uname -s)" = "Darwin" ]; then
  codesign -f -s - bin/pi-zero-core-darwin-arm64
  codesign --verify --strict bin/pi-zero-core-darwin-arm64
fi
