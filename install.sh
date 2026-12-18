#!/bin/sh
# Install the prebuilt pi-zero native executable with SHA-256 verification.
# One binary per platform holds the agent core and the terminal UI (`pi-zero --tui`):
# Linux x86_64 (79,840 B static-PIE ELF64) and macOS Apple Silicon arm64 (85,904 B signed Mach-O).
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

SHA_LINUX_X64="84a0d057edab205d936e1fdbf6364aac0320f4271ecc1d77ee6e1eab9ac0bcab"
SHA_DARWIN_ARM64="4e426de789fd346620d780c082ddc9b9f2eda2a140dff532ca12e9b09ff1f09b"

fail() {
  printf 'pi-zero install: %s\n' "$1" >&2
  exit 1
}

os="$(uname -s)"
arch="$(uname -m)"
case "${os}:${arch}" in
  Linux:x86_64)
    asset="bin/pi-zero"
    expected_sha="$SHA_LINUX_X64"
    ;;
  Darwin:arm64)
    asset="bin/pi-zero-darwin-arm64"
    expected_sha="$SHA_DARWIN_ARM64"
    ;;
  *)
    fail "unsupported platform ${os} ${arch} (supported: Linux x86_64, macOS Apple Silicon arm64)"
    ;;
esac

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

url="https://raw.githubusercontent.com/${REPO}/${REF}/${asset}"
printf 'Downloading pi-zero (%s %s) from %s ...\n' "$os" "$arch" "$url"
curl -fsSL "$url" -o "$tmpdir/pi-zero"

actual_sha="$($sha_cmd "$tmpdir/pi-zero" | awk '{print $1}')"
if [ "$REF" = "main" ] && [ "$actual_sha" != "$expected_sha" ]; then
  fail "SHA-256 mismatch (expected ${expected_sha}, got ${actual_sha})"
fi

mkdir -p "$PREFIX/bin"
install -m 755 "$tmpdir/pi-zero" "$PREFIX/bin/pi-zero"

if [ "$os" = "Darwin" ]; then
  codesign --verify --strict "$PREFIX/bin/pi-zero" 2>/dev/null || codesign -f -s - "$PREFIX/bin/pi-zero"
  codesign --verify --strict "$PREFIX/bin/pi-zero" || fail "code signature verification failed"
fi

printf 'Installed pi-zero (%s bytes) to %s/bin/pi-zero\n' "$(wc -c < "$PREFIX/bin/pi-zero" | tr -d ' ')" "$PREFIX"
"$PREFIX/bin/pi-zero" --version
"$PREFIX/bin/pi-zero" --tui --version
printf 'Terminal UI: pi-zero --tui\n'

case ":${PATH:-}:" in
  *":$PREFIX/bin:"*) ;;
  *)
    printf '\nAdd to your PATH:\n  export PATH="%s/bin:$PATH"\n' "$PREFIX"
    ;;
esac
