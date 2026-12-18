# pi-zero 0.2.0 for Apple Silicon

The six `.0` files are relocatable ARM64 instruction bytes, not a C runtime. The packed CLI/daemon uses raw Darwin `svc #0x80` and loads only `/usr/lib/libSystem.B.dylib`. There is no service, interpreter, or helper to install for unauthenticated IPv4 loopback. The optional libcurl worker is a **separate executable**. The `bash` tool inherits the baseline dependency on `/usr/bin/timeout` (GNU-compatible options) and `/bin/bash`; check those on the target OS. The fallback uses `/usr/bin/curl`.

**Trust boundary:** the model can read and write files and execute commands without asking. A socket client gets those powers as the daemon user. Do not expose this service over TCP. Use a private directory and trusted endpoints; `WorkingDirectory` is not a sandbox. The client trusts whoever controls the socket path. The compatibility default `/tmp/pi-zero.sock` is predictable; prefer the private path below. Do not run the daemon as root.

## Run the packed binary

From the unpacked directory on an Apple Silicon Mac:

```sh
shasum -a 256 -c SHA256SUMS
mkdir -p "$HOME/.local/bin" "$HOME/.pi-zero/project"
chmod 700 "$HOME/.pi-zero"
P="$HOME/.local/bin/pi-zero"; S="$HOME/.pi-zero/agent.sock"
install -m 755 bin/pi-zero-darwin-arm64 "$P"
codesign -f -s - "$P" && codesign --verify --strict "$P"
"$P" --version
# Replace the URL and model with those served by your local model server.
cd "$HOME/.pi-zero/project"
"$P" --daemon --socket "$S" --api-url http://127.0.0.1:8080/v1/chat/completions --model local &
pid=$!
# After the listener starts:
"$P" --client --socket "$S" 'Read README.md and summarize it.'
printf '%s\n' 'List the top-level files.' | "$P" --client --socket "$S"
kill -TERM "$pid"; wait "$pid" || :
```

`--daemon` stays in the foreground. Start only one per path. It handles one client at a time. A connected client that never sends a line or EOF can monopolize it. Each prompt has a fresh history, but the working directory, tool effects and upstream transport survive. Startup retries bind once after checking that a collision is a same-owner socket, connect returns `ECONNREFUSED`, and `lstat64` still finds the same node. It refuses live listeners and ordinary files. This is not race-proof in a hostile directory. SIGTERM closes descriptors; it can leave a stale node for the next start. Socket path limit: 103 bytes. Command-line or stdin prompts are single-line in socket mode (up to 65,535 bytes). The client streams raw output until EOF, including daemon diagnostics. Exit status indicates client transport success, not remote tool success. Use `--json` on the **daemon** for assistant JSONL. No token-level SSE.

**No per-prompt spawn:** calling `--client` still pays macOS spawn cost. A long-lived editor can instead call this function directly, once per prompt:

```python
import os, socket

def ask(prompt):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.connect(os.path.expanduser('~/.pi-zero/agent.sock'))
        s.sendall(prompt.encode('utf-8'))  # one line, no NUL
        s.shutdown(socket.SHUT_WR)        # or LF for the persistent daemon
        with s.makefile('rb') as reply:
            return reply.read().decode('utf-8')
```

Standalone: `pi-zero -p --api-url URL --model MODEL 'prompt'`, `--print` with stdin, or omit the prompt and `-p` for a history-preserving line REPL. `--system TEXT`, `--max-turns N` (default 10), `--json`, `--help`, `--version` and `--` are supported. The core serializes Chat Completions `messages` with a system prompt and `read`, `write`, `edit`, `bash` schemas. It verifies assistant JSON, dispatches ordered tool calls, appends results by ID, and repeats until a final response or the limit. History is bounded at 4 MiB, responses at 2 MiB and edits at 1 MiB, with a single unique exact replacement. No TUI, plugin loader or disk session store.

## HTTPS and auth

See [worker build and protocol](src/darwin-arm64/https-worker.md). For reuse, build with Xcode Command Line Tools and install **only into a trusted, non-user-writable executable path and ancestry**:

```sh
cc -std=c11 -Os -Wall -Wextra src/darwin-arm64/https_worker.c -lcurl -o bin/pi-zero-https
sudo install -d -m 755 /usr/local/libexec
sudo install -m 755 bin/pi-zero-https /usr/local/libexec/pi-zero-https
```

No helper is bundled or started for local native HTTP. The first HTTPS POST lazily starts the installed worker. It reuses a curl easy handle, negotiates HTTP/2 where available, and exits on parent EOF or 30 s idle. No warm connection is guaranteed if the server closes it. Worker frames cap request bodies at 2 MiB; oversized requests within the core limit, absent worker and failures before the frame ACK use one-shot curl (`--http2` on HTTPS, `--tcp-nodelay`). No CLI replay after ACK. Curl does not preserve connections between processes. Configure `OPENAI_BASE_URL` and `OPENAI_API_KEY` privately in the **agent's** environment; supply the full endpoint with `--api-url`. No bearer unless the base matches exactly or on a path boundary. Secrets travel to helpers by anonymous descriptor, not argv or child environment. Keep keys out of plists and URLs. Use HTTPS for real credentials. Client environment is not forwarded. Plain loopback with both auth variables present uses the curl adapter rather than native pooling.

## launchd

From the release root, choose **one** mode. `macos/install-agent.sh agent` signs a copy and prepares the persistent LaunchAgent. `macos/install-agent.sh ondemand` prepares the alternative socket-activated template (launchd accepts and passes the connected fd to `-p` via `inetdCompatibility`; clients must half-close; no cross-prompt process or connection reuse). Both use background scheduling and low-priority I/O. Inspect/edit the installed model, URL and working directory before bootstrap. Stop a manually started daemon first. When switching to on-demand, remove any confirmed stale socket in the private directory before bootstrap.

```sh
mode=agent  # or ondemand
./macos/install-agent.sh "$mode"
job="com.pi-zero.$mode"; domain="gui/$(id -u)"
plist="$HOME/Library/LaunchAgents/$job.plist"
plutil -lint "$plist"
launchctl bootstrap "$domain" "$plist"
launchctl print "$domain/$job"
# To stop and uninstall:
# launchctl bootout "$domain/$job" && rm "$plist"
```

## Rebuild and verify

Use [Zerolang 0.12.0](https://github.com/vercel-labs/zerolang/tree/v0.12.0) on PATH and Python 3.10+. `./scripts/build_darwin_arm64.sh` links `zero.darwin-arm64.graph`, lints and packs; on Darwin it also ad-hoc signs. No assembler, C compiler or SDK is needed for the main image. The supplied Linux Zero reports `unknown-command` for `doctor`, `skills`, `skills get stdlib`, `check --json` and `build` ([probes](TOOLCHAIN.log)); actual commands are `zero lint-offsets` and `zero pack --executable`. Use Capstone, not the offset lint alone, to verify direct ARM64 control flow.

```sh
python3 -m pip install capstone==5.0.7 unicorn==2.1.4
./scripts/verify_v2.sh  # rebuilds UNSIGNED; run before signing
# On Apple Silicon:
./scripts/build_darwin_arm64.sh
./scripts/test_darwin_arm64.sh
python3 scripts/bench_mac_v2.py --runs 20
```

The emulator runs trusted machine code with host file/process permissions. TLS tests require `cc`, libcurl development files and `openssl`; check for skips. The guest TLS test relocates only the worker path in a temporary unsigned copy to use a test-only local CA. On native macOS the syscall-trace-only case skips. The benchmark uses synthetic loopback replies and temporary files. It measures fresh process, thin client and direct socket separately; `ps` reports idle RSS, cumulative CPU time and state. Compare repeated runs on the same machine. The [verification log](EMU_TEST_V2.log) is from Linux, not native macOS. Signing adds `LC_CODE_SIGNATURE` and bytes; the 12-command check is for the original unsigned image only.
