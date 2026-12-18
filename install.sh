#!/bin/sh
# Install the prebuilt pi-zero native executable with SHA-256 verification.
# Supports Linux x86_64 (12,150 B static ELF64 PIE) and macOS Apple Silicon arm64 (33,216 B signed Mach-O).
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

SHA_LINUX_X64="c80f5a16b43bedf1ecef1dd4f496293a2a5a540307a22c5572f28f5e931cda9b"
SHA_DARWIN_ARM64="9b6949f8cb6ded40a88455d50684e45d134fb45b8caa2ed1c0a9de7f50cf35c4"
SHA_TUI_LINUX_X64="4f72068ba6e4eb5c26ba7c1983727f9f919a16bf3077e1a5b7b77db057ed3eb3"
SHA_TUI_DARWIN_ARM64="1446d281fadbec9d858a97bd9727734192ba3818711f5736a696572168044373"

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
    tui_asset="bin/pi-zero-tui"
    tui_expected_sha="$SHA_TUI_LINUX_X64"
    ;;
  Darwin:arm64)
    asset="bin/pi-zero-darwin-arm64"
    expected_sha="$SHA_DARWIN_ARM64"
    tui_asset="bin/pi-zero-tui-darwin-arm64"
    tui_expected_sha="$SHA_TUI_DARWIN_ARM64"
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
fi

printf 'Installed pi-zero (%s bytes) to %s/bin/pi-zero\n' "$(wc -c < "$PREFIX/bin/pi-zero" | tr -d ' ')" "$PREFIX"
"$PREFIX/bin/pi-zero" --version

tui_url="https://raw.githubusercontent.com/${REPO}/${REF}/${tui_asset}"
printf 'Downloading pi-zero-tui (%s %s) from %s ...\n' "$os" "$arch" "$tui_url"
curl -fsSL "$tui_url" -o "$tmpdir/pi-zero-tui"
tui_actual_sha="$($sha_cmd "$tmpdir/pi-zero-tui" | awk '{print $1}')"
if [ "$REF" = "main" ] && [ "$tui_actual_sha" != "$tui_expected_sha" ]; then
  fail "pi-zero-tui SHA-256 mismatch (expected ${tui_expected_sha}, got ${tui_actual_sha})"
fi
install -m 755 "$tmpdir/pi-zero-tui" "$PREFIX/bin/pi-zero-tui"
if [ "$os" = "Darwin" ]; then
  codesign --verify --strict "$PREFIX/bin/pi-zero-tui" 2>/dev/null || codesign -f -s - "$PREFIX/bin/pi-zero-tui"
fi
printf 'Installed pi-zero-tui (%s bytes) to %s/bin/pi-zero-tui\n' "$(wc -c < "$PREFIX/bin/pi-zero-tui" | tr -d ' ')" "$PREFIX"
"$PREFIX/bin/pi-zero-tui" --version

case ":${PATH:-}:" in
  *":$PREFIX/bin:"*) ;;
  *)
    printf '\nAdd to your PATH:\n  export PATH="%s/bin:$PATH"\n' "$PREFIX"
    ;;
esac
