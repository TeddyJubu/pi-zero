<p align="center">
  <img src="assets/hero.jpg" alt="pi-zero — 12 KB native x86-64 coding agent" width="100%" />
</p>

<h1 align="center">pi-zero</h1>

<p align="center">
  <strong>An ultra-tiny, lowest-RAM native coding agent for Linux x86-64 (12 KiB) &amp; Apple Silicon macOS (32 KiB always-on daemon), rewritten from <a href="https://github.com/earendil-works/pi/tree/main/packages/coding-agent">Pi</a> in <a href="https://zerolang.ai">Zerolang</a> machine code.</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/linux%20x86__64-12%2C150%20B-10B981?style=flat-square&logo=linux&logoColor=white" alt="Linux x86_64: 12,150 bytes" />
  <img src="https://img.shields.io/badge/macOS%20arm64-33%2C216%20B-38BDF8?style=flat-square&logo=apple&logoColor=white" alt="macOS Apple Silicon: 16,800 bytes" />
  <img src="https://img.shields.io/badge/RAM-24%E2%80%9356%20KiB%20RSS-10B981?style=flat-square" alt="RAM: 24-56 KiB RSS" />
  <img src="https://img.shields.io/badge/startup-0.457%20ms-38BDF8?style=flat-square" alt="Startup: 0.457 ms" />
  <img src="https://img.shields.io/badge/deps-0%20(no%20libc)-0F172A?style=flat-square" alt="Zero dynamic dependencies" />
  <img src="https://img.shields.io/badge/tests-54%2F54%20passing-10B981?style=flat-square" alt="17/17 tests passing" />
  <img src="https://img.shields.io/badge/zerolang-v0.12.0-38BDF8?style=flat-square" alt="Zerolang v0.12.0" />
</p>

---

**`pi-zero`** is a **12,150-byte static PIE Linux x86-64 executable** built from six hand-authored [Zerolang](https://github.com/vercel-labs/zerolang) machine-code modules. It implements the core coding-agent loop, CLI, bounded conversation history, OpenAI Chat Completions JSON engine, native file tools (`read`, `write`, `edit`), native loopback HTTP sockets, and `bash` / HTTPS adapters—with **no Node.js, no Python runtime, no libc, no dynamic loader, and no heap allocator**.

Designed to run on the most memory-constrained Linux x86-64 environments (tiny containers, microVMs, rescue shells, low-RAM SBCs, and dense agent sandboxes).

---

## Benchmarks

Measured on Linux 6.8 x86-64 against published `@earendil-works/pi-coding-agent@1.10.0` on the same 3-turn mock-LLM read/edit workload. Full methodology and raw logs live in [`benchmarks/BENCHMARK.md`](benchmarks/BENCHMARK.md).

<p align="center">
  <img src="assets/benchmarks.svg" alt="pi-zero 0.1.0 vs Node.js Pi 1.10.0 benchmark comparison" width="100%" />
</p>

| Metric | `pi-zero` 0.1.0 | Node.js Pi 1.10.0 | Improvement |
|---|---:|---:|---:|
| Binary size (`bin/pi-zero`) | **12,150 bytes** (11.9 KiB) | Node runtime + npm tree | Static PIE, zero libc |
| Cold `--version` startup (median of 5) | **0.457 ms** | 254.532 ms | **557× faster** |
| `--version` peak RSS (`VmHWM`) | **24 KiB** | 113,964 KiB | **4,748× less RAM** |
| 3-turn read/edit session peak RSS (`VmHWM`) | **56 KiB** | 127,188 KiB | **2,271× less RAM** |
| 3-turn session latency (median of 5) | **1.890 ms** | 390.723 ms | **207× faster** |

### Native Apple Silicon macOS (`darwin-arm64` v0.2.0) benchmarks

Measured natively on an M-series Mac (macOS 27.4, `arm64`) with HTTP/1.1 Keep-Alive, `TCP_NODELAY`, always-on `AF_UNIX` daemon mode, and `MADV_FREE_REUSABLE` idle RAM reclamation (`benchmarks/bench_mac_v2.py` + macOS `footprint`):

| Metric | `v0.1.0` (Mac) | `v0.2.0` (Mac) | Improvement |
|---|---:|---:|---:|
| Signed Mach-O ARM64 binary (`libSystem` only) | 16,800 B | **33,216 B** (32.4 KiB) | 2 × 16 KiB pages |
| Cold `--version` startup (median of 10) | 4.602 ms | **3.838 ms** | **1.2× faster** |
| 3-turn fresh CLI session (Keep-Alive + `TCP_NODELAY`) | 11.787 ms | **5.110 ms** | **2.3× faster** |
| **3-turn always-on daemon (over `AF_UNIX` socket)** | 11.787 ms | **0.834 ms** (min `0.667 ms`) | **14.1× faster** |
| TCP connections across 5 consecutive 3-turn prompts | 15 | **1** | **15× fewer handshakes** |
| Always-on daemon idle CPU (`ps`) | — | **0.0% CPU** | Kernel sleep |
| Always-on daemon idle physical footprint (`footprint`) | — | **1,120 KB** (1.09 MiB) | `144 KB` reclaimed via `MADV_FREE_REUSABLE` |
| Apple Silicon verification suite | 17/17 | **27/27 PASS** (`tests/TEST_DARWIN_ARM64.log`) | 25 native + 2 emulator traces |

> [!NOTE]
> The measured native read/edit session uses direct Linux loopback sockets and launches **zero subprocesses**. Invoking the `bash` tool or remote HTTPS via `curl` adds the child process's memory while it runs.

---

## Installation

### Requirements
- **Linux `x86_64`:** Static PIE ELF64 (`bin/pi-zero`, 12,150 B) — no libc or dynamic loader needed for local loopback HTTP + file tools.
- **macOS Apple Silicon (`arm64` / M-series):** Native signed Mach-O 64-bit ARM64 (`bin/pi-zero-darwin-arm64`, 33,216 B) — links only `/usr/lib/libSystem.B.dylib` (for `dyld` loading) with direct XNU `svc #0x80` syscalls and zero external libraries.
- **Optional runtime helpers:** `/bin/bash` + `/usr/bin/timeout` (for the `bash` tool) and `/usr/bin/curl` (for remote HTTPS / authenticated endpoints).

### Option 1: One-line installer (Linux x86-64 & Apple Silicon macOS)

Auto-detects your OS/architecture, downloads the matching prebuilt binary, verifies its SHA-256 (Linux: `c80f5a16...`; macOS arm64: `9b6949f8...`), verifies the macOS code signature, and installs it to `~/.local/bin/pi-zero`:

```sh
curl -fsSL https://raw.githubusercontent.com/TeddyJubu/pi-zero/main/install.sh | sh
```

Override the install prefix if desired:

```sh
PI_ZERO_PREFIX=/usr/local curl -fsSL https://raw.githubusercontent.com/TeddyJubu/pi-zero/main/install.sh | sh
```

### Option 2: Clone and install locally

```sh
git clone https://github.com/TeddyJubu/pi-zero.git
cd pi-zero
make install        # installs bin/pi-zero to ~/.local/bin/pi-zero
pi-zero --version
```

### Option 3: Rebuild from source with Zerolang v0.12.0

Install the official [vercel-labs/zerolang v0.12.0](https://github.com/vercel-labs/zerolang/releases/tag/v0.12.0) Linux x64 toolchain (`zero` and `guest-exec`), then rebuild:

```sh
# 1. Install Zerolang v0.12.0
ZEROLANG_VERSION=0.12.0 curl -fsSL https://zerolang.ai/install.sh | sh
export PATH="$HOME/.zerolang/bin:$PATH"
zero --version

# 2. Rebuild from modular sources (requires Python 3.10+ stdlib only)
make build && make test         # Linux x86-64
make build-mac && make test-mac # Apple Silicon macOS (arm64)
```

You can also pack `bin/pi-zero` directly from the resolved hex source **without Python**:

```sh
zero lint-offsets --file bin/pi-zero.hex --json
zero pack --file bin/pi-zero.hex --out bin/pi-zero --executable
```

---

## Usage

### 1. Local OpenAI-compatible server (zero subprocesses)

Works directly over native Linux loopback sockets with Ollama, `llama-server`, vLLM, or any OpenAI-compatible local server:

```sh
# One-shot print mode (-p / --print)
pi-zero -p \
  --api-url http://127.0.0.1:11434/v1/chat/completions \
  --model qwen2.5-coder:7b \
  "Read README.md and summarize how pi-zero is built."

# Interactive line REPL (one prompt per line, Ctrl-D to exit)
pi-zero \
  --api-url http://127.0.0.1:8080/v1/chat/completions \
  --model local \
  --max-turns 8

# Pipe a prompt on stdin and emit structured JSONL assistant messages
printf 'Find any TODOs in src/ and list them.' | \
  pi-zero --print \
    --api-url http://127.0.0.1:8080/v1/chat/completions \
    --model local \
    --json
```

### 2. Remote HTTPS endpoints (OpenAI or compatible providers)

For authenticated remote APIs, set **both** `OPENAI_BASE_URL` (the trusted base URL) and `OPENAI_API_KEY`. `pi-zero` verifies that `--api-url` matches `OPENAI_BASE_URL` on a strict path boundary before sending your bearer token—and passes the token to `curl` over an anonymous file descriptor (never in `argv` or process listings):

```sh
export OPENAI_BASE_URL="https://api.openai.com"
export OPENAI_API_KEY="your-api-key"

pi-zero -p \
  --api-url "https://api.openai.com/v1/chat/completions" \
  --model gpt-4o-mini \
  "Inspect src/tools.0 and explain how exact-match edit works."
```

### 3. Always-On Mac Daemon Mode (`darwin-arm64` v0.2.0)

Keep a single `pi-zero` process asleep in the macOS kernel at **0.0% CPU** and **~1.1 MiB physical footprint** (`MADV_FREE_REUSABLE` reclaims scratch pages between prompts), answering multi-turn prompts in **0.83 ms** over a private Unix socket while reusing warm HTTP/1.1 & HTTPS connections:

```sh
# Start the always-on daemon on a private Unix socket
mkdir -p -m 700 ~/.pi-zero
pi-zero --daemon   --socket ~/.pi-zero/agent.sock   --api-url http://127.0.0.1:8080/v1/chat/completions   --model local

# Send prompts instantly from any shell or script
pi-zero --client --socket ~/.pi-zero/agent.sock "Read README.md and summarize it."

# Optional: build the lazy persistent HTTP/2+TLS worker (30s idle auto-exit)
make build-https-worker

# Optional: install as a macOS LaunchAgent (persistent or launchd on-demand)
./macos/install-agent.sh
```

See [`docs/MACOS_DAEMON.md`](docs/MACOS_DAEMON.md) and [`docs/OPTIMIZATION_RESEARCH.md`](docs/OPTIMIZATION_RESEARCH.md) for the full architecture, `launchd` plists (`macos/com.pi-zero.agent.plist`, `macos/com.pi-zero.ondemand.plist`), and security details.

### 4. Native Terminal UI (`pi-zero-tui`)

A separate zero-dependency POSIX C99 terminal UI (**69824 B** signed on Apple Silicon macOS with **1.34 MiB** idle footprint / **0.0%** idle CPU; **67216 B** static musl on Linux x86-64; zero Node, zero Python, zero ncurses) so your always-on `pi-zero --daemon` stays untouched at 1.09 MiB:

```sh
# Attach to your always-on Mac daemon (sub-millisecond handoff)
pi-zero-tui --socket ~/.pi-zero/agent.sock

# Or run standalone (spawns pi-zero --json directly)
pi-zero-tui --api-url http://127.0.0.1:8080/v1/chat/completions --model local
```

- **Features:** Live status bar (mode, model, turns, tools, latency ms, scroll offset), formatted tool-call cards (`read`, `write`, `edit`, `bash`), strict ANSI/OSC escape-injection sanitization, full line editor (arrows, Home/End, `Ctrl-A/E/K/U/W`, prompt history Up/Down, bracketed paste up to 64 KiB), scrollback (`PgUp`/`PgDn`, `Ctrl-B`/`Ctrl-F`, mouse wheel), slash commands (`/help`, `/clear`, `/status`, `/raw`, `/model NAME`, `/url URL`, `/key KEY` (saved owner-only to `~/.pi-zero/key`, kept out of history), `/quit`), dynamic `SIGWINCH` resize, `Ctrl-C` mid-turn cancel, and guaranteed `termios` restoration.
- **API key handling:** an exported `OPENAI_API_KEY` wins over `~/.pi-zero/key`; a key from `/key` or the saved file is passed to the child process via its environment, so it reaches the default `pi-zero` binary — or whatever `--pi-bin` names — and is only sent to the endpoint given with `/url`/`--api-url`.
- **Verified across 30 PTY scenarios** natively on Apple Silicon macOS (`make test-tui`, logged in [`tests/TUI_TEST_DARWIN_ARM64.log`](tests/TUI_TEST_DARWIN_ARM64.log) and [`benchmarks/TUI_BENCHMARK.md`](benchmarks/TUI_BENCHMARK.md)).

### CLI Flags & Environment Variables

| Flag / Env | Default | Description |
|---|---|---|
| `-p`, `--print` | off | Run a single prompt (from positional arg or stdin) and exit |
| `--api-url URL` | `https://api.openai.com/v1/chat/completions` | Full POST URL for OpenAI Chat Completions |
| `--model NAME` | `gpt-4o-mini` | Model ID sent in the request payload |
| `--system TEXT` | Built-in Pi prompt | Replace the default coding-assistant system prompt |
| `--max-turns N` | `10` | Maximum model requests per user prompt |
| `--json` | off | Emit one JSONL assistant message per line (including tool calls) |
| `--daemon` | off | *(macOS arm64)* Serve prompts over a Unix socket (`0%` idle CPU + `MADV_FREE_REUSABLE`) |
| `--client` | off | *(macOS arm64)* Send one prompt (arg or stdin) to a running `--daemon` |
| `--socket PATH` | `/tmp/pi-zero.sock` | *(macOS arm64)* Unix domain socket path for `--daemon` / `--client` |
| `--version` | — | Print `pi-zero 0.1.0` and exit |
| `--help` | — | Print usage summary and exit |
| `--` | — | End option parsing (use before prompts beginning with `-`) |
| `OPENAI_BASE_URL` | unset | Trusted API base required to authorize sending `OPENAI_API_KEY` |
| `OPENAI_API_KEY` | unset | Bearer token passed via anonymous FD to `curl` when base matches |

### Built-in Tools

| Tool | Implementation | Behavior & Bounds |
|---|---|---|
| `read(path, offset?, limit?)` | Native syscalls (`src/tools.0`) | Streams in 8 KiB chunks; 1-based line offset; 2,000-line / 50 KiB output window |
| `write(path, content)` | Native syscalls (`src/tools.0`) | Creates missing parent directories and writes UTF-8 text |
| `edit(path, edits:[{oldText, newText}])` | Native syscalls + KMP (`src/tools.0`) | Exact single-match replacement with KMP overlap detection (also accepts flat `oldText`/`newText`) |
| `bash(command, timeout?)` | `fork`/`execve` (`src/transport.0`) | Runs `/bin/bash` via GNU `timeout` (default 30 s), `/dev/null` stdin, 50 KiB merged output cap |

> [!WARNING]
> **Security & trust boundary:** `pi-zero` executes model-requested file reads, writes, edits, and shell commands as your user **without interactive approval**. It is not a sandbox and does not confine file paths. Run it only in a disposable, unprivileged workspace against a trusted endpoint.

---

## Architecture & Zerolang Pipeline

<p align="center">
  <img src="assets/architecture.svg" alt="pi-zero Zerolang build pipeline and ELF64 runtime architecture" width="100%" />
</p>

### Module Map (vs `earendil-works/pi` 1.10.0)

| Module | Upstream Pi Counterpart | Responsibility |
|---|---|---|
| [`src/cli.0`](src/cli.0) | `main.ts`, `cli/args.ts`, `modes/print-mode.ts` | Argument parsing, stdin handling, print mode, line REPL |
| [`src/core.0`](src/core.0) | `core/system-prompt.ts`, `agent-loop.ts` | Bounded serialized history, POST cycle, ordered tool dispatch, turn limits |
| [`src/json.0`](src/json.0) | `api/openai-completions.ts` | Zero-DOM JSON validator (depth ≤ 64), UTF-8 + surrogate decoding, encoder (≤ 64 tool calls/response) |
| [`src/tools.0`](src/tools.0) | `core/tools/{read,write,edit}.ts` | Native `read`, `write`, and KMP exact-match `edit` directly over Linux syscalls |
| [`src/http.0`](src/http.0) | Local transport | Nonblocking Linux TCP sockets, HTTP/1.0 close framing, 16 KiB headers, 120 s deadline |
| [`src/transport.0`](src/transport.0) | Remote transport & `core/tools/bash.ts` | Linux `fork`, pipes, `execve`, `poll`, `wait4` for `bash` and authenticated/HTTPS `curl` |

### Zerolang v0.12.0 Toolchain Notes

The official checksum-verified [`vercel-labs/zerolang` v0.12.0](https://github.com/vercel-labs/zerolang/tree/v0.12.0) release is a **raw x86-64 hex-byte toolchain** (`zero lint-offsets`, `zero pack --executable`), not a high-level compiler.

- `src/*.0` contains the six hand-authored relocatable x86-64 machine-code modules ordered by [`zero.graph`](zero.graph).
- [`scripts/link.py`](scripts/link.py) resolves `@name` (`rel32`) and `%name` (`rel8`) branch/data fixups, reserves `.buf` BSS buffers, emits ELF64 + `PT_LOAD` + `PT_GNU_STACK` headers, and writes [`bin/pi-zero.hex`](bin/pi-zero.hex) (3,197 lines, 467 labels, 854 branches, 0 gaps).
- `zero lint-offsets --json` validates every offset ruler and branch displacement, and `zero pack --executable` emits the final 12,150-byte static PIE executable.

### Memory Layout & Scope Boundaries

- **Address space:** One `PT_LOAD R-X` mapping holds ELF headers, machine code, and constants (12,150 B). One `PT_LOAD RW-` BSS mapping reserves ~14.1 MiB of zero-fill virtual space that Linux pages in strictly on demand (24 KiB at `--version`, 56 KiB during a 3-turn read/edit session). `PT_GNU_STACK` is non-executable (`RW-`). No heap allocator (`brk`/`mmap`) is used.
- **Buffer bounds:** 4 MiB serialized request/history cap, 2 MiB completion cap, 64 KiB stdin prompt cap, 1 MiB per-file edit cap.
- **Intentionally omitted for minimal size:** Interactive TUI, persistent session files, extensions/skills loader, SSE streaming, batch multi-edits, and native Anthropic protocol.

---

## Repository Structure

```text
pi-zero/
├── README.md                  # Documentation, install guide, and benchmarks
├── LICENSE.pi                 # Upstream Pi MIT license attribution
├── install.sh                 # One-line Linux x86-64 installer with SHA-256 verification
├── Makefile                   # make build / lint / test / bench / rss / install
├── zero.graph                 # Ordered module graph manifest
├── assets/                    # README visuals (hero banner, benchmark & architecture SVGs)
├── zero.darwin-arm64.graph    # Apple Silicon ARM64 module graph manifest
├── bin/
│   ├── pi-zero                # Prebuilt 12,150 B static Linux x86-64 PIE binary
│   ├── pi-zero.hex            # Resolved Linux x86-64 Zerolang hex source
│   ├── pi-zero-darwin-arm64   # Prebuilt 16,800 B signed Apple Silicon Mach-O ARM64 binary
│   └── pi-zero-darwin-arm64.hex # Resolved ARM64 Mach-O hex source (2,921 instructions)
├── src/
│   ├── {cli,core,json,tools,http,transport}.0            # Linux x86-64 machine-code modules
│   └── darwin-arm64/{cli,core,json,tools,http,transport}.0 # Apple Silicon ARM64 modules
├── scripts/
│   ├── link.py / link_darwin_arm64.py  # Relocatable ELF64 & Mach-O ARM64 linkers
│   ├── build.sh / build_darwin_arm64.sh # Reproducible builds (+ codesign on macOS)
│   ├── test.sh / test_darwin_arm64.sh   # Automated rebuild + 17 integration tests
│   └── verify_arm64_emu.py    # Capstone disassembler + Unicorn ARM64 XNU test harness
├── tests/
│   ├── test_integration.py    # 17 end-to-end integration tests (Linux + macOS arm64)
│   ├── TEST.log               # Verified Linux x86-64 test output (17/17 OK)
│   ├── TEST_DARWIN_ARM64.log  # Verified Apple Silicon macOS test output (17/17 OK)
│   └── EMU_DARWIN_ARM64.log   # Unicorn ARM64 emulator verification log (17/17 OK)
└── benchmarks/
    ├── BENCHMARK.md           # Full benchmark methodology and comparison
    ├── benchmark.py           # Timed startup & 3-turn session harness
    ├── rss.py                 # PTY-stopped /proc/<pid>/status VmHWM profiler
    ├── measurements.json      # Raw benchmark runs
    └── version-rss.txt        # Raw --version VmHWM trace
```

---

## Testing & Reproducing Benchmarks

On Linux x86-64 (Python 3.10+, `/bin/bash`, `/usr/bin/timeout`, `/usr/bin/curl`, `/proc`):

```sh
# Full clean rebuild, zero offset-lint, and 17 integration tests
make test

# Benchmark pi-zero only (startup + 3-turn mock-LLM read/edit session + VmHWM)
make bench
make rss

# Optional: compare head-to-head against Node.js Pi 1.10.0
npm install --prefix /tmp/baseline --no-audit --no-fund @earendil-works/pi-coding-agent@1.10.0
python3 benchmarks/benchmark.py --runs 5
python3 benchmarks/rss.py
```

---

## Attribution

- Reference design & coding-assistant prompt preamble: [`earendil-works/pi`](https://github.com/earendil-works/pi) (`packages/coding-agent`, MIT License — see [`LICENSE.pi`](LICENSE.pi)).
- Executable hex-byte toolchain: [`vercel-labs/zerolang`](https://github.com/vercel-labs/zerolang) (`v0.12.0`).
