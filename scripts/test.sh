#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
export PATH="$HOME/.zerolang/bin:$PATH"
# Probe the requested interfaces, not substitutes shadowing the installed binary.
probe() {
    if result=$(zero "$@" 2>&1); then printf '%s\n' "$result"; return; fi
    case "$result" in *'"error":"unknown-command"'*) echo "UNAVAILABLE: zero $* — $result";;
    *) echo "$result" >&2; exit 1;; esac
}
probe check --json
probe build
rm -f bin/pi-zero bin/pi-zero.hex
./scripts/build.sh
zero lint-offsets --file bin/pi-zero.hex --json
python3 tests/test_integration.py -v
