#!/bin/sh
# Build and test the unified Linux x86-64 binary. Off Linux x86-64 this re-runs
# itself in the same Alpine container that scripts/build.sh uses.
set -eu
cd "$(dirname "$0")/.."
if [ "$(uname -s)-$(uname -m)" != Linux-x86_64 ]; then
  exec docker run --rm --platform linux/amd64 -v "$PWD":/src -w /src alpine:3.22 \
    sh -c 'apk add --no-cache gcc musl-dev python3 bash coreutils curl >/dev/null && ./scripts/test.sh'
fi
./scripts/build.sh
python3 tests/test_integration.py -v
python3 tests/test_tui.py -v
