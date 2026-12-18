#!/bin/sh
# Install the prebuilt pi-zero Linux x86-64 static PIE executable with SHA-256 verification.
#
#   curl -fsSL https://raw.githubusercontent.com/TeddyJubu/pi-zero/main/install.sh | sh
#
# Environment overrides:
#   PI_ZERO_PREFIX   Install directory prefix (default: $HOME/.local)
#   PI_ZERO_REF      Git ref to fetch from (default: main)
set -eu

REPO="${PI_ZERO_REPO:-TeddyJubu/pi-zero}"
REF="${PI_ZERO_REF:-main}"
PREFIX="${PI_ZERO_PREFIX:-${HOME:-}/.local}"
EXPECTED_SHA256="c80f5a16b43bedf1ecef1dd4f496293a2a5a540307a22c5572f28f5e931cda9b"

fail() {
  printf 'pi-zero install: %s\n' "$1" >&2
  exit 1
}

os="$(uname -s)"
arch="$(uname -m)"
if [ "$os" != "Linux" ] || [ "$arch" != "x86_64" ]; then
  fail "prebuilt binary targets Linux x86_64 (detected ${os} ${arch}). Run inside Linux x86_64 or Docker/VM."
fi

command -v curl >/dev/null 2>&1 || fail "missing required command: curl"

if command -v sha256sum >/dev/null 2>&1; then
  sha_cmd="sha256sum"
elif command -v shasum >/dev/null 2>&1; then
  sha_cmd="shasum -a 256"
else
  fail "missing required command: sha256sum or shasum"
fi

[ -n "$PREFIX" ] || fail "HOME is not set; set PI_ZERO_PREFIX"

tmpdir="$(mktemp -d)"
trap 'rm -rf "$tmpdir"' EXIT

url="https://raw.githubusercontent.com/${REPO}/${REF}/bin/pi-zero"
printf 'Downloading pi-zero from %s ...\n' "$url"
curl -fsSL "$url" -o "$tmpdir/pi-zero"

actual_sha="$($sha_cmd "$tmpdir/pi-zero" | awk '{print $1}')"
if [ "$REF" = "main" ] && [ "$actual_sha" != "$EXPECTED_SHA256" ]; then
  fail "SHA-256 mismatch (expected ${EXPECTED_SHA256}, got ${actual_sha})"
fi

mkdir -p "$PREFIX/bin"
install -m 755 "$tmpdir/pi-zero" "$PREFIX/bin/pi-zero"

printf 'Installed pi-zero (%s bytes) to %s/bin/pi-zero\n' "$(wc -c < "$PREFIX/bin/pi-zero" | tr -d ' ')" "$PREFIX"
"$PREFIX/bin/pi-zero" --version

case ":${PATH:-}:" in
  *":$PREFIX/bin:"*) ;;
  *)
    printf '\nAdd to your PATH:\n  export PATH="%s/bin:$PATH"\n' "$PREFIX"
    ;;
esac
