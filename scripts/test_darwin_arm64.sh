#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
[ "$(uname -s)" = "Darwin" ] && [ "$(uname -m)" = "arm64" ] || {
  echo "test_darwin_arm64.sh must be run on Apple Silicon macOS (arm64)" >&2
  exit 1
}
codesign --verify --strict bin/pi-zero-darwin-arm64 2>/dev/null || codesign -f -s - bin/pi-zero-darwin-arm64
PI_ZERO_BIN="$PWD/bin/pi-zero-darwin-arm64" python3 tests/test_integration.py -v
PI_ZERO_BIN="$PWD/bin/pi-zero-darwin-arm64" python3 tests/test_mac_v2.py -v
