# pi-zero 0.1.0

A Linux x86-64, text-only coding agent in hand-authored Zerolang machine bytes. The [12,150-byte static PIE](bin/pi-zero) implements the CLI, conversation history, OpenAI Chat Completions, JSON, file tools, loopback HTTP and process management. No Node, Python, libc, dynamic loader or helper daemon is required for the native loopback read/edit path. See [measured results](BENCHMARK.md).

**Trust boundary:** a model can read and overwrite files and run arbitrary Bash commands as your user without approval. Use a disposable, unprivileged workspace with no sensitive mounts or credentials, and only a trusted endpoint. This is not a sandbox. File paths are not confined. The subprocess environment is empty, but that is not isolation.

## Run

```sh
chmod +x bin/pi-zero
bin/pi-zero --version
bin/pi-zero --help
# Point this at a running OpenAI-compatible service. Supply the complete POST URL.
url=http://127.0.0.1:8080/v1/chat/completions
bin/pi-zero -p --api-url "$url" --model local 'Read README.md and summarize it.'
bin/pi-zero --api-url "$url" --model local --max-turns 5  # one prompt per line; Ctrl-D exits
printf 'What does the project build?' | bin/pi-zero --print --api-url "$url" --model local --json
```

`-p` / `--print` asks once, using one positional string or all stdin. Without it, an optional positional prompt runs before the line REPL. Use `--` before a prompt starting with `-`. `--system TEXT` replaces the whole system message. `--json` emits one assistant message per line, including tool requests; text mode prints only final answers. Errors go to stderr with a nonzero exit. The limit is 10 model requests **per user prompt** by default; calls on the last allowed response still run, then another request would fail. History persists only within this process.

Default model: `gpt-4o-mini`. Default endpoint: `https://api.openai.com/v1/chat/completions`. For authenticated requests in your own installation, configure `OPENAI_BASE_URL` as the trusted API base and `OPENAI_API_KEY` via your credential manager. Pass the full matching endpoint via `--api-url`; the base variable gates the bearer header, **not** endpoint selection. Both variables are required for the header. A literal base and path-boundary check prevents forwarding to a different host. Use HTTPS for remote service. The token is passed to curl by a separate anonymous file descriptor, not argv. The local tests use synthetic credentials only.

## Toolchain and rebuild

The supplied [vercel-labs/zerolang v0.12.0](https://github.com/vercel-labs/zerolang/tree/4c16664a4f0ead4a5e022bd940ff0d84ccca0299) is a **hex-byte toolchain**, not a high-level compiler. The [upstream example](https://github.com/vercel-labs/zerolang/blob/v0.12.0/examples/cat/cat.hex) shows its actual ELF format. The SHA-256-verified release reported `zero 0.12.0 (linux-x86_64)`. `zero doctor`, `zero skills`, `zero skills get stdlib` (also language/graph/build), `zero check --json` and `zero build` all returned `unknown-command`. There is no `World`, `std.net`, `std.http`, built-in graph compiler or TLS library in that distribution. No replacement executable masquerades as `zero` here.

Install the two official Linux x64 executables next to one another. From this directory, with the supplied files in `../inputs`:

```sh
(cd ../inputs && grep -E '  (zero|guest-exec)-linux-x64$' CHECKSUMS.txt | sha256sum -c -)
mkdir -p "$HOME/.zerolang/bin"
for x in zero guest-exec; do install -m755 "../inputs/$x-linux-x64" "$HOME/.zerolang/bin/$x"; done
export PATH="$HOME/.zerolang/bin:$PATH"
zero --version
./build.sh
./test.sh
```

Build/test scripts need Python 3.10+ (stdlib only). The suite needs Linux loopback, `/bin/bash`, `/usr/bin/timeout`, `/usr/bin/curl` and `/proc`. No external API is used. `test.sh` reports both unsupported command probes, removes the generated files, rebuilds, runs `zero lint-offsets --json` and 17 integration tests. See [TEST.log](TEST.log). Offset lint is not a semantic verifier; the included tests run the actual ELF directly, not the restricted guest leaf ABI.

`zero.graph` is **our** ordered module list, and `.0` is our relocatable hex notation. The instruction bytes are the source. `link.py` resolves `@name` (signed rel32) and `%name` (signed rel8) from the end of each placeholder, emits `.str` JSON strings with NUL terminators and reserves `.buf` decimal byte counts in BSS. It checks symbols and displacement ranges, then adds the ELF and program headers. [bin/pi-zero.hex](bin/pi-zero.hex) is the complete, resolved Zero source with offset rulers and a source map. To rebuild from it without Python:

```sh
zero lint-offsets --file bin/pi-zero.hex --json
zero pack --file bin/pi-zero.hex --out bin/pi-zero --executable
```

## Architecture and parity

Reference: [Pi 1.10.0, cce88ce](https://github.com/earendil-works/pi/tree/cce88ce417d2870218a2fa54c550b172964af897/packages/coding-agent/src). The prompt starts with Pi's coding-assistant preamble (see [LICENSE.pi](LICENSE.pi)).

| Native module | Upstream counterpart | Behavior |
|---|---|---|
| `src/cli.0` | `main.ts`, `cli/args.ts`, `modes/print-mode.ts` | Argument validation, stdin, print, line REPL. No TUI, session files, extensions or RPC. |
| `src/core.0` | `core/system-prompt.ts`, [agent loop](https://github.com/earendil-works/pi/blob/cce88ce417d2870218a2fa54c550b172964af897/packages/agent/src/agent-loop.ts) | Append user to a bounded serialized message history. Temporarily close the JSON request, POST, preserve the assistant object, then run calls in order and append `role:tool` results with matching IDs. Repeat until text or turn limit. No streaming or event bus. |
| `src/json.0` | [OpenAI provider](https://github.com/earendil-works/pi/blob/cce88ce417d2870218a2fa54c550b172964af897/packages/ai/src/api/openai-completions.ts) | Validate JSON with depth limit 64, walk values without a DOM, decode UTF-8 and surrogate pairs, quote text. Uses `choices[0].message`, stringified function arguments, at most 64 calls per response. No native Anthropic, image, Responses or SSE support. |
| `src/tools.0` | [core/tools](https://github.com/earendil-works/pi/tree/cce88ce417d2870218a2fa54c550b172964af897/packages/coding-agent/src/core/tools) | `read(path,offset?,limit?)` scans 8 KiB chunks with 1-based offset, 2,000-line/50 KiB window. `write(path,content)` creates missing parents. `edit(path,edits:[{oldText,newText}])` requires one unique exact match, including overlapping-match detection via KMP; also accepts flat `oldText,newText`. Unlike Pi, no batch edits. File writes truncate in place, not atomic or race-proof. |
| `src/http.0` | Local transport | Direct Linux nonblocking sockets, HTTP/1.0 close framing, 2xx, 16 KiB headers, 120 s deadline. For literal `http://127.0.0.1:PORT/path` without both auth variables. No transfer coding. A failed POST isn't replayed. |
| `src/transport.0` | Other HTTP(S), `core/tools/bash.ts` | Linux `fork`, pipes, `execve`, polling and `wait4`. Curl handles DNS/TLS and authenticated requests, with config, proxies and redirects disabled. Bash runs via GNU timeout (default 30 s; optional `timeout` seconds), stdin `/dev/null`, merged stdout/stderr limited to 50 KiB plus diagnostics. No PTY. |

### Memory and limitations

One RX mapping includes headers, instructions and constants. A separate RW mapping reserves 14,758,205 bytes of zero-fill **virtual** space; pages are touched on demand. The stack is non-executable. Read buffers alias mutually exclusive edit buffers. The assistant message is copied into history before tools can reuse response storage. No heap or per-message object tree. The 4 MiB serialized request limit includes schemas/history. A completion is capped at 2 MiB; stdin prompts at 65,535 bytes, paths at 4,095 bytes, edit inputs at 1 MiB per file, and decoded file-content/replacement fields at 1 MiB minus one. Large edits can touch a 4 MiB KMP prefix table. Files are treated as text; embedded NULs are rejected in decoded strings. The OS imposes smaller command argument limits. A rejected tool normally returns an error string; malformed envelopes/argument JSON and size exhaustion stop the session. Earlier successful actions are not rolled back. RSS measurements below are for small fixtures, not worst-case limits.

For reproducible comparisons see [BENCHMARK.md](BENCHMARK.md), `benchmark.py`, `rss.py`, `measurements.json` and `version-rss.txt`.
