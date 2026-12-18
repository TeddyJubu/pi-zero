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
