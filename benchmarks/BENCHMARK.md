# Native vs Node Pi · Linux x86-64

Measured on Linux 6.8.0-151-generic, Python 3.12, Node v24.22.3 and the published `@earendil-works/pi-coding-agent@1.10.0`. Raw runs: [measurements.json](measurements.json), [version-rss.txt](version-rss.txt). These are observed values, not minimum hardware requirements.

| Metric | pi-zero 0.1.0 | Node Pi 1.10.0 |
|---|---:|---:|
| Fresh `--version`, first timed run | 0.457 ms | 256.310 ms |
| Fresh `--version`, median of 5 | 0.457 ms | 254.532 ms |
| `--version` VmHWM at output | 24 KiB | 113,964 KiB |
| Three-request session, median of 5 | 1.890 ms | 390.723 ms |
| Session maximum observed VmHWM across 5 runs | 56 KiB | 127,188 KiB |

## Binary inspection

```text
$ stat -c%s bin/pi-zero
12150
$ ls -lh bin/pi-zero
-rwxr-xr-x 1 agentrun-tool agentrun-tool 12K Dec 17 22:46 bin/pi-zero
$ file bin/pi-zero
bin/pi-zero: ELF 64-bit LSB shared object, x86-64, version 1 (SYSV), statically linked, stripped
$ ldd bin/pi-zero
        not a dynamic executable
$ sha256sum bin/pi-zero
c80f5a16b43bedf1ecef1dd4f496293a2a5a540307a22c5572f28f5e931cda9b  bin/pi-zero
```

The host lacked `file`; the output above used `/tmp/filecmd/file -m /tmp/filecmd/magic.mgc bin/pi-zero` (file 5.32). Its “shared object” label reflects ELF type `ET_DYN`: this is an executable static PIE with entry 0xe8, two load segments, `PT_GNU_STACK`, no interpreter, no dynamic section or section table. It runs directly. No further strip step is needed. `ldd` returns nonzero as expected.

## Reproduce

```sh
./scripts/test.sh
# The Node baseline is optional and only used by the comparison scripts.
npm install --prefix /tmp/baseline --no-audit --no-fund @earendil-works/pi-coding-agent@1.10.0
python3 benchmarks/benchmark.py --runs 5
python3 benchmarks/rss.py
# Native only: append --target pi-zero to either command.
# Optional adapter check with a synthetic bearer against localhost:
python3 benchmarks/benchmark.py --target pi-zero --curl --runs 1
```

- Fresh processes, new isolated home/config/work directories and disabled Node compile cache. Startup is spawn through exit, including harness launch/wait overhead. **Cold process, not cold disk**: filesystem caches were not cleared. The CLI’s version write was measured separately by flow-stopping a raw PTY, confirming the target executable and blocked write, reading `/proc/<pid>/status` `VmHWM`, and releasing it. This avoids counting the Python parent’s pre-exec RSS.
- The same loopback mock asks both clients to read `bench.txt`, replace `before` with `after`, and print a final answer. The harness checks all three requests, tool IDs, read result, modified bytes and answer. Pi uses its actual streaming OpenAI provider (SSE); pi-zero uses non-streaming JSON and native sockets. Pi uses a temporary provider config, no saved session, and disables optional features such as extensions and skills. This compares the common task, not identical feature sets. No real model inference or internet latency.
- Session VmHWM is sampled during each POST and at 5 ms intervals after the first POST. A peak during the final unsampled exit interval could be missed. The report gives the largest sample across all runs. Only the CLI process is counted, not the mock server or subprocesses. **The measured native read/edit session launches no subprocess.** Authenticated/remote curl and Bash workflows require additional memory; do not use these numbers as their combined footprint. The optional curl path also completed the three-turn workload locally. No live HTTPS provider was tested.

## Apple Silicon macOS (`darwin-arm64`)

Measured natively on Apple Silicon (`arm64-apple-darwin27.4.0`, macOS 27.4) against the signed 16,800-byte Mach-O 64-bit ARM64 binary (`bin/pi-zero-darwin-arm64`, `sha256: 95ab6b46695ffc8d175b537709d95ec117e030ee1ef8f2f66d2633bddc577096`, 16,448 bytes unsigned) via `os.wait4` `ru_maxrss` (bytes on Darwin) and wall-clock spawn-to-exit across 5 runs on the same 3-turn loopback read/edit workload:

| Metric | `pi-zero-darwin-arm64` 0.1.0 |
|---|---:|
| Signed Mach-O ARM64 binary size | **16,800 bytes** (16.4 KiB; 16,448 B unsigned) |
| `--version` startup (median of 5; runs 2–5 after initial AMFI scan) | **4.602 ms** (3.95–4.74 ms) |
| `--version` peak RSS (`ru_maxrss`, incl. `dyld`/`libSystem`) | **1,440 KiB** (1.41 MiB) |
| 3-turn read/edit session latency (median of 5) | **11.787 ms** |
| 3-turn read/edit session peak RSS (`ru_maxrss`) | **1,520 KiB** (1.48 MiB; +80 KiB over idle) |
| Native Apple Silicon integration suite (`tests/TEST_DARWIN_ARM64.log`) | **17/17 PASS** (2.369 s) |

## Apple Silicon macOS `v0.2.0` (HTTP/1.1 Keep-Alive, `TCP_NODELAY`, Always-On Daemon & `MADV_FREE_REUSABLE`)

Measured natively on Apple Silicon (`arm64-apple-darwin27.4.0`, macOS 27.4) against the signed 33,216-byte Mach-O 64-bit ARM64 `v0.2.0` binary (`bin/pi-zero-darwin-arm64`, `sha256: 9b6949f8cb6ded40a88455d50684e45d134fb45b8caa2ed1c0a9de7f50cf35c4`, 32,832 B unsigned) across 10 runs via `benchmarks/bench_mac_v2.py`, `ps`, and macOS `footprint`:

| Metric | `v0.1.0` (Mac) | `v0.2.0` (Mac) | Delta |
|---|---:|---:|---:|
| Signed Mach-O ARM64 binary (`libSystem` only) | 16,800 B | **33,216 B** | +16 KiB (2 pages; adds daemon + Keep-Alive + HTTPS worker) |
| `--version` cold startup (median of 10) | 4.602 ms | **3.838 ms** | **1.2× faster** |
| 3-turn fresh CLI session (HTTP/1.1 Keep-Alive + `TCP_NODELAY`) | 11.787 ms | **5.110 ms** | **2.3× faster** |
| 3-turn always-on daemon via `--client` CLI | — | **4.609 ms** | Includes macOS `--client` spawn |
| **3-turn always-on daemon over `AF_UNIX` socket** | 11.787 ms | **0.834 ms** (min **0.667 ms**) | **14.1× faster** (sub-millisecond!) |
| TCP connections across 5 consecutive 3-turn prompts (15 turns) | 15 | **1** | **15× fewer TCP handshakes** |
| HTTP `write()` syscalls per 3-turn session | 24 | **3** | **8× fewer syscalls** |
| Always-on daemon idle CPU (`ps`) | — | **0.0% CPU** | Kernel sleep (`S+`) |
| Always-on daemon idle physical footprint (`footprint`) | — | **1,120 KB** (1.09 MiB) | **144 KB** reclaimed via `MADV_FREE_REUSABLE` (`25 KB` dirty `__DATA`) |
| Integration + v0.2.0 + HTTPS worker suite | 17/17 | **27/27** (25 native + 2 emulator traces) | Zero regressions |

See full engineering breakdown in [`docs/OPTIMIZATION_RESEARCH.md`](../docs/OPTIMIZATION_RESEARCH.md) and LaunchAgent setup in [`docs/MACOS_DAEMON.md`](../docs/MACOS_DAEMON.md).
