#!/bin/sh
# Build the unified bin/pi-zero-darwin-arm64: authored Zerolang core + C99 TUI.
set -eu
cd "$(dirname "$0")/.."
mkdir -p bin build
out=bin/pi-zero-darwin-arm64
python3 scripts/link_darwin_arm64.py                                   # bin/pi-zero-darwin-arm64.hex
python3 scripts/link_darwin_arm64.py --emit-asm build/pi-zero-core-darwin-arm64.s
${CC:-cc} -arch arm64 -mmacosx-version-min=14.0 -Oz -std=c99 -Wall -Wextra -Werror -fno-common \
  tui/dispatch.c tui/main.c tui/editor.c tui/protocol.c tui/view.c \
  build/pi-zero-core-darwin-arm64.s -o build/pi-zero-darwin-arm64
python3 scripts/link_darwin_arm64.py --verify build/pi-zero-darwin-arm64
strip -o "$out" build/pi-zero-darwin-arm64
codesign -f -s - "$out"
codesign --verify --strict "$out"
