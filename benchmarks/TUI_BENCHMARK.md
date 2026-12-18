# `pi-zero-tui` 0.2.0 — Native Size, Footprint & PTY Verification

Zero-dependency portable POSIX C99 terminal UI (`tui/{main,editor,protocol,view}.c`, `ui.h`) — no Node.js, no Python, no ncurses.

| Target | Binary | Size | Dynamic Deps | Idle CPU | Idle Physical Footprint | PTY Scenario Suite |
|---|---|---:|---|---:|---:|---|
| **Apple Silicon macOS (`arm64`)** | `bin/pi-zero-tui-darwin-arm64` | **69824 bytes** (68.2 KiB) | `/usr/lib/libSystem.B.dylib` only | **0.0%** | **1,376 KB** (1.34 MiB; `ps` RSS 1,664 KiB) | **30/30 PASS** in ~3.8 s (`tests/TUI_TEST_DARWIN_ARM64.log`) |
| **Linux `x86_64`** | `bin/pi-zero-tui` | **67216 bytes** (65.6 KiB) | Static musl (0 dynamic deps) | — | — | **30/30 OK** (1 skipped) on x86-64 Linux; built with `CC="python -m ziglang cc -target x86_64-linux-musl" ./scripts/build_tui.sh` |

## Scenarios verified natively on Apple Silicon (`tests/test_tui.py` + `tests/socket_cases.py`)
- **Direct mode (12/12):** `/url` + `/key` (Bearer reaches endpoint, key saved `0600`, never in history), saved-key startup load (`~/.pi-zero/key` → `OPENAI_API_KEY`), `/key` save replaces a symlinked key file without following it, real `pi-zero --json` multi-turn `read`/`write`/`edit`/`bash`, >4 KiB prompts, `/clear`, `/model` + custom `--system`, `--max-turns` + tool error cards, HTTP 500 & malformed JSON recovery, connection refused, `Ctrl-C` mid-turn cancellation + follow-up turn, idle & busy `SIGWINCH` resize storms (`40x12` ↔ `160x50`), sibling binary lookup & missing binary error.
- **Daemon & Unix socket mode (13/13):** real `pi-zero-darwin-arm64 --daemon` Unix socket mode, inetd/launchd socket mode, plain & JSONL successive turns, offline/mid-tool EOF/restart recovery, empty & truncated reply handling, line editor (arrows, Home/End, `Ctrl-A/E/K/U/W`, history Up/Down, >5.4 KiB bracketed paste with CJK & emoji), >65 KiB overflow rejection, `/help`/`/status`/`/raw`/`/clear`, 120-line scrollback (`PgUp`/`PgDn`, `Ctrl-B`/`Ctrl-F`, SGR mouse wheel), and strict ANSI/OSC/CSI escape-injection sanitization.
- **Terminal & signals (5/5):** `--help`/`--version`/bad flags, `--no-alt-screen`, non-TTY stdin/stdout fast rejection, PTY hangup exit, and guaranteed `termios` + alternate-screen + cursor restoration on `/quit`, `Ctrl-D`, double `Ctrl-C`, `SIGTERM`, and `SIGHUP`.
