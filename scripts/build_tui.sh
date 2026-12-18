#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
mkdir -p bin
if [ -n "${CC:-}" ]; then set -- $CC
elif command -v cc >/dev/null 2>&1; then set -- cc
elif command -v clang >/dev/null 2>&1; then set -- clang
elif command -v gcc >/dev/null 2>&1; then set -- gcc
elif [ "$(uname -s)-$(uname -m)" = Linux-x86_64 ]; then
  set -- python3 -m ziglang cc -target x86_64-linux-musl
else
  set -- python3 -m ziglang cc
fi
if [ "$(uname -s)" = Darwin ] && [ "$(uname -m)" = arm64 ]; then
  out=bin/pi-zero-tui-darwin-arm64
  "$@" -arch arm64 -Oz -std=c99 -Wall -Wextra -Werror tui/main.c tui/editor.c tui/protocol.c tui/view.c -o "$out"
  strip "$out"
  codesign -f -s - "$out"
  codesign --verify --strict "$out"
else
  out=bin/pi-zero-tui
  "$@" -Os -std=c99 -Wall -Wextra -Werror -s tui/main.c tui/editor.c tui/protocol.c tui/view.c -o "$out"
fi
