#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
[ "$(uname -sm)" = 'Darwin arm64' ] || { echo 'Apple Silicon macOS required' >&2; exit 1; }
case "${1:-agent}" in agent|ondemand) mode=${1:-agent};; *) echo 'usage: install-agent.sh [agent|ondemand]' >&2; exit 2;; esac
umask 077
mkdir -p "$HOME/.local/bin" "$HOME/.pi-zero/project" "$HOME/Library/LaunchAgents"
chmod 700 "$HOME/.pi-zero"
install -m 755 bin/pi-zero-darwin-arm64 "$HOME/.local/bin/pi-zero"
codesign -f -s - "$HOME/.local/bin/pi-zero"
codesign --verify --strict "$HOME/.local/bin/pi-zero"
job="com.pi-zero.$mode"
plist="$HOME/Library/LaunchAgents/$job.plist"
cp "macos/$job.plist" "$plist"
plutil -replace ProgramArguments.0 -string "$HOME/.local/bin/pi-zero" "$plist"
plutil -replace WorkingDirectory -string "$HOME/.pi-zero/project" "$plist"
if [ "$mode" = agent ]; then key=ProgramArguments.3; else key=Sockets.Requests.SockPathName; fi
plutil -replace "$key" -string "$HOME/.pi-zero/agent.sock" "$plist"
plutil -lint "$plist"
printf 'Review %s, then: launchctl bootstrap gui/$(id -u) "%s"\n' "$plist" "$plist"
