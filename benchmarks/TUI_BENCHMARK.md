# `pi-zero --tui` 0.2.0 — Native Size, Footprint & PTY Verification

The zero-dependency portable POSIX C99 terminal UI (`tui/{dispatch,main,editor,protocol,view}.c`, `ui.h`) — no Node.js, no Python, no ncurses — is part of the single `pi-zero` executable and is started with `pi-zero --tui` (or `pi-zero tui`). There is no separate `pi-zero-tui` binary.

| Target | Binary (core + TUI) | Size | Dynamic Deps | TUI Idle CPU | TUI Idle Physical Footprint | PTY Scenario Suite |
|---|---|---:|---|---:|---:|---|
| **Apple Silicon macOS (`arm64`)** | `bin/pi-zero-darwin-arm64` | **86,352 bytes** (was 33,216 + 69,424 as two binaries) | `/usr/lib/libSystem.B.dylib` only | **0.0%** | **1,360–1,376 KB** (1.33 MiB; `ps` RSS 1,664 KiB) | **30/30 PASS** in ~3.8 s (`tests/TUI_TEST_DARWIN_ARM64.log`) |
| **Linux `x86_64`** | `bin/pi-zero` | **79,840 bytes** (was 12,150 + 63,712 as two binaries) | Static-PIE musl (0 dynamic deps) | not measured | not measured | **29 PASS + 1 macOS-only skip** on x86-64 Linux (`tests/TEST_LINUX_UNIFIED.log`) |

In direct mode the TUI re-executes its own image as `pi-zero --json ...` (`_NSGetExecutablePath` / `/proc/self/exe`, falling back to `argv[0]`); `--pi-bin` overrides. The scenario formerly named "sibling binary lookup" now copies the binary to another directory under a different name with an empty `PATH` and confirms the direct backend still launches.

## Scenarios verified on Apple Silicon and Linux x86-64 (`tests/test_tui.py` + `tests/socket_cases.py`)
- **Direct mode (12/12):** `/url` + `/key` (Bearer reaches endpoint, key saved `0600`, never in history), saved-key startup load (`~/.pi-zero/key` → `OPENAI_API_KEY`), `/key` save replaces a symlinked key file without following it, real `pi-zero --json` multi-turn `read`/`write`/`edit`/`bash`, >4 KiB prompts, `/clear`, `/model` + custom `--system`, `--max-turns` + tool error cards, HTTP 500 & malformed JSON recovery, connection refused, `Ctrl-C` mid-turn cancellation + follow-up turn, idle & busy `SIGWINCH` resize storms (`40x12` ↔ `160x50`), self-launch from a relocated, renamed copy with an empty `PATH` & missing `--pi-bin` error.
- **Daemon & Unix socket mode (13/13):** real `pi-zero-darwin-arm64 --daemon` Unix socket mode, inetd/launchd socket mode, plain & JSONL successive turns, offline/mid-tool EOF/restart recovery, empty & truncated reply handling, line editor (arrows, Home/End, `Ctrl-A/E/K/U/W`, history Up/Down, >5.4 KiB bracketed paste with CJK & emoji), >65 KiB overflow rejection, `/help`/`/status`/`/raw`/`/clear`, 120-line scrollback (`PgUp`/`PgDn`, `Ctrl-B`/`Ctrl-F`, SGR mouse wheel), and strict ANSI/OSC/CSI escape-injection sanitization.
- **Terminal & signals (5/5):** `--help`/`--version`/bad flags, `--no-alt-screen`, non-TTY stdin/stdout fast rejection, PTY hangup exit, and guaranteed `termios` + alternate-screen + cursor restoration on `/quit`, `Ctrl-D`, double `Ctrl-C`, `SIGTERM`, and `SIGHUP`.
