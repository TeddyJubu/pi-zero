#!/bin/sh
# Optional: pack the pure-Zerolang standalone Linux core (12,150 B, no libc, no TUI)
# to bin/pi-zero-core from the same bin/pi-zero.hex that the unified build embeds.
set -eu
cd "$(dirname "$0")/.."
export PATH="$HOME/.zerolang/bin:$PATH"
zero --version | grep '^zero 0\.12\.0 '
python3 scripts/link.py
zero lint-offsets --file bin/pi-zero.hex --json
zero pack --file bin/pi-zero.hex --out bin/pi-zero-core --executable
