<p align="center">
  <img src="assets/hero.jpg" alt="pi-zero — 12 KB native x86-64 coding agent" width="100%" />
</p>

<h1 align="center">pi-zero</h1>

<p align="center">
  <strong>An ultra-tiny, lowest-RAM native coding agent in ONE executable — agent core, always-on daemon and terminal UI (<code>pi-zero --tui</code>) — for Linux x86-64 (78 KiB) &amp; Apple Silicon macOS (84 KiB), rewritten from <a href="https://github.com/earendil-works/pi/tree/main/packages/coding-agent">Pi</a> in <a href="https://zerolang.ai">Zerolang</a> machine code.</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/linux%20x86__64-79%2C840%20B-10B981?style=flat-square&logo=linux&logoColor=white" alt="Linux x86_64: 79,840 bytes" />
  <img src="https://img.shields.io/badge/macOS%20arm64-86%2C352%20B-38BDF8?style=flat-square&logo=apple&logoColor=white" alt="macOS Apple Silicon: 86,352 bytes" />
  <img src="https://img.shields.io/badge/daemon%20footprint-1.1%20MiB-10B981?style=flat-square" alt="Idle daemon footprint: 1.1 MiB" />
  <img src="https://img.shields.io/badge/daemon%20turn-0.83%20ms-38BDF8?style=flat-square" alt="3-turn daemon session: 0.83 ms" />
  <img src="https://img.shields.io/badge/dynamic%20deps-0%20(Linux)%20%C2%B7%20libSystem%20(macOS)-0F172A?style=flat-square" alt="No dynamic dependencies on Linux; libSystem only on macOS" />
  <img src="https://img.shields.io/badge/tests-52%20macOS%20%C2%B7%2043%20Linux%20passing-10B981?style=flat-square" alt="52 macOS and 43 Linux tests passing" />
  <img src="https://img.shields.io/badge/zerolang-v0.12.0-38BDF8?style=flat-square" alt="Zerolang v0.12.0" />
</p>

---

**`pi-zero`** ships as **one executable per platform** (`bin/pi-zero` for Linux x86-64, `bin/pi-zero-darwin-arm64` for Apple Silicon macOS). Each contains:

- **The agent core** — six hand-authored [Zerolang](https://github.com/vercel-labs/zerolang) machine-code modules, embedded byte-for-byte: the coding-agent loop, CLI, bounded conversation history, OpenAI Chat Completions JSON engine, native file tools (`read`, `write`, `edit`), native loopback HTTP sockets, `bash` / HTTPS adapters and (macOS) the always-on `AF_UNIX` daemon. The core uses raw syscalls, no libc and no heap allocator.
- **The terminal UI** — ~1,500 lines of portable POSIX C99 (no ncurses), reached with `pi-zero --tui` or `pi-zero tui`.

Every invocation other than `--tui` / `tui` jumps straight into the unmodified core, so the daemon, print mode, JSONL mode and REPL behave exactly as the standalone core did, and the TUI's memory pages are never touched. No Node.js, no Python runtime, no dynamic loader on Linux.

Designed to run on the most memory-constrained environments (tiny containers, microVMs, rescue shells, low-RAM SBCs, and dense agent sandboxes).

---

## Benchmarks

The Linux table below was measured natively on the **standalone 12,150-byte core image** (still reproducible with `make build-core`); the unified `bin/pi-zero` enters that same machine code directly from its ELF entry point without running any libc code, but it has **not** been re-measured on native x86-64 Linux hardware (see [Unified binary](#unified-single-binary-measured)). Measured on Linux 6.8 x86-64 against published `@earendil-works/pi-coding-agent@1.10.0` on the same 3-turn mock-LLM read/edit workload. Full methodology and raw logs live in [`benchmarks/BENCHMARK.md`](benchmarks/BENCHMARK.md).

<p align="center">
  <img src="assets/benchmarks.svg" alt="pi-zero 0.1.0 vs Node.js Pi 1.10.0 benchmark comparison" width="100%" />
</p>

| Metric | `pi-zero` 0.1.0 | Node.js Pi 1.10.0 | Improvement |
|---|---:|---:|---:|
| Binary size (standalone core) | **12,150 bytes** (11.9 KiB) | Node runtime + npm tree | Static PIE, zero libc |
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

### Unified single binary (measured)

Measured on the same Mac (macOS 27.4, Apple clang 21) with `benchmarks/bench_mac_v2.py --runs 30`, four interleaved rounds per binary in one session, plus macOS `footprint`. "v0.2.0 pair" is the previous release's separate `pi-zero` + `pi-zero-tui` binaries re-measured in the same session (so the absolute numbers differ slightly from the table above, which was taken on a quieter machine).

| Metric (Apple Silicon macOS) | v0.2.0 pair | **Unified `pi-zero`** | Notes |
|---|---:|---:|---|
| Shipped bytes (signed, stripped) | 33,216 + 69,424 = 102,640 B | **86,352 B** | 16,288 B (16%) smaller than the pair; `libSystem` only |
| **3-turn always-on daemon over `AF_UNIX`** (median) | 0.81–0.85 ms | **0.76–0.84 ms** (min 0.646 ms) | Unchanged |
| Always-on daemon idle footprint (`footprint`) | 1,136–1,152 KB | **1,136–1,152 KB** | Unchanged; idle CPU 0.0% |
| Always-on daemon idle `ps` RSS | 1,552–1,568 KiB | 1,600 KiB | +32–48 KiB of clean, file-backed pages |
| `--version` process startup (median) | 2.84–3.16 ms | 3.19–3.23 ms | **~0.25 ms slower**: `dyld` maps a larger image and binds ~60 `libSystem` imports for the TUI |
| 3-turn fresh CLI session (median) | 4.12–4.45 ms | 4.56–4.65 ms | Same per-process cost |
| 3-turn `--client` CLI session (median) | 4.17–4.30 ms | 4.50–4.65 ms | Same per-process cost |
| TUI idle footprint (`pi-zero --tui`) | 1,392 KB | **1,360–1,376 KB** | Idle CPU 0.0% |

| Metric (Linux x86-64) | v0.2.0 pair | **Unified `pi-zero`** | Notes |
|---|---:|---:|---|
| Shipped bytes (stripped) | 12,150 + 63,712 = 75,862 B | **79,840 B** | 3,978 B (5%) larger: static-PIE musl with RELRO; no dynamic dependencies |
| `--version` startup, 500-spawn loop under emulation | 1.58–1.63 ms | 1.62–1.65 ms | Equal within noise (Docker `linux/amd64` on Apple Silicon) |
| Native RSS / startup | 24–56 KiB / 0.457 ms (standalone core) | not re-measured | No native x86-64 Linux host was available; the emulator pre-faults the whole BSS (~15 MiB RSS for old and new alike), so its RSS figures are not meaningful. Expect file-backed RSS to rise by a few pages because the file is larger. |

> [!NOTE]
> The measured native read/edit session uses direct Linux loopback sockets and launches **zero subprocesses**. Invoking the `bash` tool or remote HTTPS via `curl` adds the child process's memory while it runs.

---

## Installation

### Requirements
- **Linux `x86_64`:** One static-PIE ELF64 (`bin/pi-zero`, 79,840 B) — no dynamic loader or shared libraries. musl is linked statically for the TUI only; the agent core runs no libc code.
- **macOS Apple Silicon (`arm64` / M-series):** One native signed Mach-O 64-bit ARM64 (`bin/pi-zero-darwin-arm64`, 86,352 B, macOS 14+) — links only `/usr/lib/libSystem.B.dylib`; the agent core uses direct XNU `svc #0x80` syscalls.
- **Optional runtime helpers:** `/bin/bash` + `/usr/bin/timeout` (for the `bash` tool) and `/usr/bin/curl` (for remote HTTPS / authenticated endpoints).

### Option 1: One-line installer (Linux x86-64 & Apple Silicon macOS)

Auto-detects your OS/architecture, downloads the **single** matching prebuilt binary, verifies its SHA-256 (Linux: `84a0d057...`; macOS arm64: `4e426de7...`), verifies the macOS code signature, and installs it to `~/.local/bin/pi-zero` (the TUI is `pi-zero --tui`; there is no separate `pi-zero-tui` any more):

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
make install        # installs the one binary to ~/.local/bin/pi-zero
pi-zero --version
pi-zero --tui --version
```

### Option 3: Rebuild from source

The unified binaries need only Python 3.10+ (stdlib) and a C compiler; the build is byte-reproducible (the committed binaries rebuild to the same SHA-256 with the toolchains below):

```sh
make build-mac && make test-mac && make test-tui   # Apple Silicon macOS (Xcode command line tools, Apple clang 21)
make build && make test                            # Linux x86-64 (gcc + musl); elsewhere runs in Docker alpine:3.22 linux/amd64
```

Both builds first regenerate the resolved hex images (`bin/pi-zero.hex`, `bin/pi-zero-darwin-arm64.hex`), then embed the same linked bytes and verify every core byte and fixup in the final executable.

To pack the **pure-Zerolang standalone core** (no TUI, no libc — 12,150 B on Linux) install the official [vercel-labs/zerolang v0.12.0](https://github.com/vercel-labs/zerolang/releases/tag/v0.12.0) toolchain:

```sh
ZEROLANG_VERSION=0.12.0 curl -fsSL https://zerolang.ai/install.sh | sh
export PATH="$HOME/.zerolang/bin:$PATH"
make build-core       # bin/pi-zero-core               (Linux x86-64)
make build-core-mac   # bin/pi-zero-core-darwin-arm64  (Apple Silicon macOS)
```

The standalone cores are optional build outputs and are not committed; the `.hex` images they are packed from are.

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

### 4. Native Terminal UI (`pi-zero --tui`)

The zero-dependency POSIX C99 terminal UI lives in the same executable (zero Node, zero Python, zero ncurses; **1.33 MiB** idle footprint / **0.0%** idle CPU on Apple Silicon). `pi-zero --tui` and `pi-zero tui` are equivalent. Running it does not affect an always-on `pi-zero --daemon`, which is a separate process that never touches the TUI's pages:

```sh
# Attach to your always-on Mac daemon (sub-millisecond handoff)
pi-zero --tui --socket ~/.pi-zero/agent.sock

# Or run standalone: the TUI re-executes its own binary as `pi-zero --json ...`
pi-zero --tui --api-url http://127.0.0.1:8080/v1/chat/completions --model local
```

In standalone mode the TUI finds its own executable (`_NSGetExecutablePath` on macOS, `/proc/self/exe` on Linux, falling back to `argv[0]`), so no sibling binary or `PATH` entry is needed; `--pi-bin PATH` still selects a different backend.

- **Features:** Live status bar (mode, model, turns, tools, latency ms, scroll offset), formatted tool-call cards (`read`, `write`, `edit`, `bash`), strict ANSI/OSC escape-injection sanitization, full line editor (arrows, Home/End, `Ctrl-A/E/K/U/W`, prompt history Up/Down, bracketed paste up to 64 KiB), scrollback (`PgUp`/`PgDn`, `Ctrl-B`/`Ctrl-F`, mouse wheel), slash commands (`/help`, `/clear`, `/status`, `/raw`, `/model NAME`, `/url URL`, `/key KEY` (saved owner-only to `~/.pi-zero/key`, kept out of history), `/quit`), dynamic `SIGWINCH` resize, `Ctrl-C` mid-turn cancel, and guaranteed `termios` restoration.
- **API key handling:** an exported `OPENAI_API_KEY` wins over `~/.pi-zero/key`; a key from `/key` or the saved file is passed to the child process via its environment, so it reaches the default self-re-executed backend — or whatever `--pi-bin` names — and is only sent to the endpoint given with `/url`/`--api-url`.
- **Verified across 30 PTY scenarios** natively on Apple Silicon macOS (`make test-tui`, logged in [`tests/TUI_TEST_DARWIN_ARM64.log`](tests/TUI_TEST_DARWIN_ARM64.log) and [`benchmarks/TUI_BENCHMARK.md`](benchmarks/TUI_BENCHMARK.md)) and 29 on Linux x86-64 (one scenario is macOS-daemon-only; [`tests/TEST_LINUX_UNIFIED.log`](tests/TEST_LINUX_UNIFIED.log)).

### CLI Flags & Environment Variables

| Flag / Env | Default | Description |
|---|---|---|
| `--tui` / `tui` (first argument) | off | Run the built-in terminal UI; remaining arguments are TUI options (`pi-zero --tui --help`) |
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

### One executable: how the core and the TUI are joined

- **Same bytes, relocated.** `scripts/link.py` and `scripts/link_darwin_arm64.py` still write the standalone hex images, and with `--emit-asm` emit the *same* linked text + constants as one assembler blob. Branches and data references inside the blob are pre-patched; references to the core's 14 MiB zero-fill BSS become ordinary relocations. Nothing in the authored modules changes.
- **macOS.** `main()` in [`tui/dispatch.c`](tui/dispatch.c) calls the TUI for `--tui` / `tui` and otherwise calls the core's `start` with the `argc/argv/envp` that `dyld` passed — the same ABI the standalone image used. Apple's assembler cannot relocate `ADR` across sections, so each of the 53 `ADR`-to-BSS instructions becomes a branch to a three-instruction `ADRP`+`ADD` veneer that branches back; the BSS keeps 16 KiB alignment so the cold arenas remain whole pages for `MADV_FREE_REUSABLE`.
- **Linux.** The ELF entry point is a 10-instruction stub: unless `argv[1]` is `--tui` or `tui` it jumps to the core on the untouched kernel stack, so the core path executes no libc code. Only the TUI path continues into musl's `_start`.
- **Verified at build time.** `--verify` reads the linked executable back and checks every core byte and every fixup (1,353 on arm64, 970 on x86-64) against the authored image before the binary is stripped and signed.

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
- `zero lint-offsets --json` validates every offset ruler and branch displacement, and `zero pack --executable` emits the 12,150-byte standalone static PIE core (`make build-core`). The shipped unified binary embeds the same linked bytes through the system assembler and does not need the `zero` toolchain.

### Memory Layout & Scope Boundaries

- **Address space (standalone core image):** One `PT_LOAD R-X` mapping holds ELF headers, machine code, and constants (12,150 B). One `PT_LOAD RW-` BSS mapping reserves ~14.1 MiB of zero-fill virtual space that Linux pages in strictly on demand (24 KiB at `--version`, 56 KiB during a 3-turn read/edit session). `PT_GNU_STACK` is non-executable (`RW-`). No heap allocator (`brk`/`mmap`) is used.
- **Buffer bounds:** 4 MiB serialized request/history cap, 2 MiB completion cap, 64 KiB stdin prompt cap, 1 MiB per-file edit cap.
- **Intentionally omitted from the core for minimal size:** persistent session files, extensions/skills loader, SSE streaming, batch multi-edits, and native Anthropic protocol.

---

## Repository Structure

```text
pi-zero/
├── README.md                  # Documentation, install guide, and benchmarks
├── LICENSE.pi                 # Upstream Pi MIT license attribution
├── install.sh                 # One-line installer: one binary per platform, SHA-256 + codesign verification
├── Makefile                   # make build / build-mac / build-core / test / test-mac / test-tui / install
├── zero.graph                 # Ordered module graph manifest
├── assets/                    # README visuals (hero banner, benchmark & architecture SVGs)
├── zero.darwin-arm64.graph    # Apple Silicon ARM64 module graph manifest
├── bin/
│   ├── pi-zero                # Unified 79,840 B static-PIE Linux x86-64 binary (core + TUI)
│   ├── pi-zero.hex            # Resolved Linux x86-64 Zerolang hex source (standalone core image)
│   ├── pi-zero-darwin-arm64   # Unified 86,352 B signed Apple Silicon Mach-O binary (core + TUI)
│   └── pi-zero-darwin-arm64.hex # Resolved ARM64 Mach-O hex source (standalone core image)
├── src/
│   ├── {cli,core,json,tools,http,transport}.0            # Linux x86-64 machine-code modules
│   └── darwin-arm64/{cli,core,json,tools,http,transport}.0 # Apple Silicon ARM64 modules
├── tui/
│   ├── dispatch.c             # main(): `--tui` / `tui` -> TUI, everything else -> core
│   └── {main,editor,protocol,view}.c, ui.h               # POSIX C99 terminal UI
├── scripts/
│   ├── link.py / link_darwin_arm64.py  # Linkers: hex image, --emit-asm blob, --verify
│   ├── build.sh / build_darwin_arm64.sh # Reproducible unified builds (+ codesign on macOS)
│   ├── build_core.sh / build_core_darwin_arm64.sh # Optional standalone cores via `zero pack`
│   ├── test.sh / test_darwin_arm64.sh   # Rebuild + integration (+ TUI on Linux) tests
│   └── verify_arm64_emu.py    # Capstone disassembler + Unicorn ARM64 XNU test harness
├── tests/
│   ├── test_integration.py    # 17 end-to-end integration tests (Linux + macOS arm64)
│   ├── test_tui.py / socket_cases.py # 30 PTY scenarios against `pi-zero --tui`
│   ├── test_mac_v2.py / test_https_worker.py # macOS daemon, Keep-Alive and HTTPS worker tests
│   ├── TEST_LINUX_UNIFIED.log # Unified Linux x86-64 output (17/17 + 29 passed, 1 macOS-only skip)
│   ├── TEST_DARWIN_ARM64.log  # Unified Apple Silicon output (17/17, 6 + 1 skip, 2 + 1 skip)
│   ├── TUI_TEST_DARWIN_ARM64.log # Unified Apple Silicon TUI output (30/30)
│   ├── TEST.log               # Standalone Linux core output from v0.1.0 (17/17 OK)
│   └── EMU_DARWIN_ARM64.log   # Unicorn ARM64 emulator verification log (standalone core)
└── benchmarks/
    ├── BENCHMARK.md           # Full benchmark methodology and comparison
    ├── TUI_BENCHMARK.md       # TUI size, footprint and PTY verification
    ├── benchmark.py           # Timed startup & 3-turn session harness
    ├── bench_mac_v2.py        # macOS fresh CLI / client / daemon socket latency
    ├── rss.py                 # PTY-stopped /proc/<pid>/status VmHWM profiler
    ├── measurements.json      # Raw benchmark runs
    └── version-rss.txt        # Raw --version VmHWM trace
```

---

## Testing & Reproducing Benchmarks

On Linux x86-64 (Python 3.10+, gcc + musl, `/bin/bash`, GNU `timeout`, `/usr/bin/curl`, `/proc`) — or anywhere with Docker, where `make test` runs in an `alpine:3.22` `linux/amd64` container:

```sh
# Rebuild the unified binary, verify every core fixup, run 17 integration + 27 TUI tests
make test

# Apple Silicon macOS
make build-mac && make test-mac && make test-tui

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
