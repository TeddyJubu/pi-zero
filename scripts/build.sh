#!/bin/sh
# Build the unified Linux x86-64 bin/pi-zero: authored Zerolang core + C99 TUI,
# statically linked against musl. Off Linux x86-64 this re-runs itself in Docker.
set -eu
cd "$(dirname "$0")/.."
if [ "$(uname -s)-$(uname -m)" != Linux-x86_64 ]; then
  exec docker run --rm --platform linux/amd64 -v "$PWD":/src -w /src alpine:3.22 \
    sh -c 'apk add --no-cache gcc musl-dev python3 >/dev/null && ./scripts/build.sh'
fi
mkdir -p bin build
python3 scripts/link.py                                   # bin/pi-zero.hex
python3 scripts/link.py --emit-asm build/pi-zero-core.s
${CC:-cc} -Os -std=c99 -Wall -Wextra -Werror -fno-common -static-pie \
  -ffunction-sections -fdata-sections -Wl,--gc-sections \
  -fno-asynchronous-unwind-tables -Wl,-z,noseparate-code -Wl,--build-id=none -Wl,-e,pz_entry \
  tui/dispatch.c tui/main.c tui/editor.c tui/protocol.c tui/view.c \
  build/pi-zero-core.s -o build/pi-zero
python3 scripts/link.py --verify build/pi-zero
strip -o bin/pi-zero build/pi-zero
