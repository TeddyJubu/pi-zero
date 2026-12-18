<p align="center">
  <img src="assets/hero.jpg" alt="pi-zero — 12 KB native x86-64 coding agent" width="100%" />
</p>

<h1 align="center">pi-zero</h1>

<p align="center">
  <strong>An ultra-tiny, lowest-RAM native coding agent for Linux x86-64 (12 KiB) &amp; Apple Silicon macOS (16 KiB), rewritten from <a href="https://github.com/earendil-works/pi/tree/main/packages/coding-agent">Pi</a> in <a href="https://zerolang.ai">Zerolang</a> machine code.</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/linux%20x86__64-12%2C150%20B-10B981?style=flat-square&logo=linux&logoColor=white" alt="Linux x86_64: 12,150 bytes" />
  <img src="https://img.shields.io/badge/macOS%20arm64-16%2C800%20B-38BDF8?style=flat-square&logo=apple&logoColor=white" alt="macOS Apple Silicon: 16,800 bytes" />
  <img src="https://img.shields.io/badge/RAM-24%E2%80%9356%20KiB%20RSS-10B981?style=flat-square" alt="RAM: 24-56 KiB RSS" />
  <img src="https://img.shields.io/badge/startup-0.457%20ms-38BDF8?style=flat-square" alt="Startup: 0.457 ms" />
  <img src="https://img.shields.io/badge/deps-0%20(no%20libc)-0F172A?style=flat-square" alt="Zero dynamic dependencies" />
  <img src="https://img.shields.io/badge/tests-17%2F17%20passing-10B981?style=flat-square" alt="17/17 tests passing" />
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

### Native Apple Silicon macOS (`darwin-arm64`) benchmarks

Measured natively on an M-series Mac (macOS 27.4, `arm64`) using the signed Mach-O ARM64 binary (`bin/pi-zero-darwin-arm64`) on the same 3-turn loopback read/edit workload:

| Metric | `pi-zero` (macOS Apple Silicon) |
|---|---:|
| Signed Mach-O ARM64 binary | **16,800 bytes** (16.4 KiB; 16,448 B unsigned) |
| `--version` startup (median of 5) | **4.602 ms** |
| `--version` peak RSS (`ru_maxrss`, incl. `dyld`/`libSystem`) | **1,440 KiB** (1.41 MiB) |
| 3-turn read/edit session peak RSS | **1,520 KiB** (1.48 MiB; +80 KiB over idle) |
| 3-turn read/edit session latency (median of 5) | **11.787 ms** |
| Native Apple Silicon integration tests | **17/17 PASS** (`tests/TEST_DARWIN_ARM64.log`) |

> [!NOTE]
> The measured native read/edit session uses direct Linux loopback sockets and launches **zero subprocesses**. Invoking the `bash` tool or remote HTTPS via `curl` adds the child process's memory while it runs.

---

## Installation

### Requirements
- **Linux `x86_64`:** Static PIE ELF64 (`bin/pi-zero`, 12,150 B) — no libc or dynamic loader needed for local loopback HTTP + file tools.
- **macOS Apple Silicon (`arm64` / M-series):** Native signed Mach-O 64-bit ARM64 (`bin/pi-zero-darwin-arm64`, 16,800 B) — links only `/usr/lib/libSystem.B.dylib` (for `dyld` loading) with direct XNU `svc #0x80` syscalls and zero external libraries.
- **Optional runtime helpers:** `/bin/bash` + `/usr/bin/timeout` (for the `bash` tool) and `/usr/bin/curl` (for remote HTTPS / authenticated endpoints).

### Option 1: One-line installer (Linux x86-64 & Apple Silicon macOS)

Auto-detects your OS/architecture, downloads the matching prebuilt binary, verifies its SHA-256 (Linux: `c80f5a16...`; macOS arm64: `95ab6b46...`), verifies the macOS code signature, and installs it to `~/.local/bin/pi-zero`:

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

### CLI Flags & Environment Variables

| Flag / Env | Default | Description |
|---|---|---|
| `-p`, `--print` | off | Run a single prompt (from positional arg or stdin) and exit |
| `--api-url URL` | `https://api.openai.com/v1/chat/completions` | Full POST URL for OpenAI Chat Completions |
| `--model NAME` | `gpt-4o-mini` | Model ID sent in the request payload |
| `--system TEXT` | Built-in Pi prompt | Replace the default coding-assistant system prompt |
| `--max-turns N` | `10` | Maximum model requests per user prompt |
| `--json` | off | Emit one JSONL assistant message per line (including tool calls) |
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
