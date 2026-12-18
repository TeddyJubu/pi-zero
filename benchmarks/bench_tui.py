#!/usr/bin/env python3
"""Benchmark local Linux builds: PI_BIN=/path/to/pi-zero python3 tests/bench.py.

Uses the unified bin/pi-zero (run as `pi-zero --tui`) unless TUI_BIN/PI_BIN are set.
Only the loopback mock is used; the harness supplies a fresh HOME and a dummy
API key. No prompts, replies, environment values, or absolute paths are reported.
"""

import os
from pathlib import Path
import re
import statistics
import subprocess
import sys
import threading
import time
from unittest.mock import patch

from test_tui import PI_BIN, TIMEOUT, TUI, TUI_BIN, assistant, mock_http


RUNS = 15
FRAME_END = b"\x1b[?25h"
FINAL = b"Local benchmark complete."


class BenchmarkError(Exception):
    pass


def memory(pid):
    status = Path(f"/proc/{pid}/status").read_text()
    values = dict(re.findall(r"^(VmRSS|VmHWM):\s+(\d+) kB$", status, re.MULTILINE))
    if not {"VmRSS", "VmHWM"} <= values.keys():
        raise BenchmarkError("The TUI process did not report VmRSS and VmHWM.")
    return int(values["VmRSS"]), int(values["VmHWM"])


def linkage():
    result = subprocess.run(
        ["ldd", TUI_BIN], capture_output=True, text=True, timeout=TIMEOUT,
        env={"PATH": os.defpath, "LC_ALL": "C"},
    )
    output = result.stdout + result.stderr
    if output.strip() in {"statically linked", "not a dynamic executable"}:
        return output.strip()
    if result.returncode or "=> not found" in output:
        raise BenchmarkError("`ldd` failed or reported a missing TUI dependency.")
    # Report only dependency names, never resolved paths or load addresses.
    names = []
    for line in result.stdout.splitlines():
        token = line.strip().split(maxsplit=1)
        if token:
            name = Path(token[0]).name
            if re.fullmatch(r"[a-zA-Z0-9_.+-]+", name):
                names.append(f"`{name}`")
    if not names:
        raise BenchmarkError("`ldd` did not report recognizable TUI dependencies.")
    return ", ".join(names)


def start(url):
    # Timestamp immediately before the harness calls Popen, excluding its PTY
    # and temporary-home setup. Stop at the end of the first idle redraw.
    popen = subprocess.Popen
    started = None

    def timed_popen(*args, **kwargs):
        nonlocal started
        started = time.perf_counter_ns()
        return popen(*args, **kwargs)

    try:
        with patch("test_tui.subprocess.Popen", timed_popen):
            ui = TUI("--pi-bin", PI_BIN, "--api-url", url, "--model", "mock-model")
        try:
            ui.expect_re(rb"scroll:\d+ idle\b")
            ui.expect(FRAME_END)
            return ui, (time.perf_counter_ns() - started) / 1_000_000
        except BaseException:
            ui.close()
            raise
    except AssertionError:
        raise BenchmarkError("The TUI did not render its first idle frame.") from None


def measure():
    arrived = threading.Event()
    release = threading.Event()

    def delayed_final(_connection):
        arrived.set()
        release.wait()
        return assistant(FINAL.decode("ascii"))

    startup_ms = []
    with mock_http(delayed_final) as (url, requests):
        try:
            for run in range(RUNS):
                ui, elapsed = start(url)
                with ui:
                    startup_ms.append(elapsed)
                    if run != RUNS - 1:
                        continue
                    idle = memory(ui.proc.pid)
                    ui.send(b"Local benchmark prompt.\r")
                    ui.expect_re(rb"scroll:\d+ busy\b")
                    ui.expect(FRAME_END)
                    if not arrived.wait(TIMEOUT):
                        raise BenchmarkError("The PI CLI did not reach the loopback mock.")
                    active = memory(ui.proc.pid)
                    release.set()
                    ui.expect_re(rb"(?s)scroll:\d+ idle\b(?:(?!\x1b\[\?25l).)*?"
                                 + re.escape(FINAL))
                    ui.expect(FRAME_END)
            if len(requests) != 1:
                raise BenchmarkError("Expected exactly one mock HTTP request.")
        finally:
            release.set()
    return statistics.median(startup_ms), idle, active


def main():
    try:
        if sys.platform != "linux" or not Path("/proc/self/status").is_file():
            raise BenchmarkError("Linux with `/proc` mounted is required.")
        for label, path in (("Unified build (`bin/pi-zero --tui`)", TUI_BIN),
                            ("PI CLI build (`PI_BIN`)", PI_BIN)):
            if not path.is_file() or not os.access(path, os.X_OK):
                raise BenchmarkError(f"Missing executable {label}.")
        size = TUI_BIN.stat().st_size
        dependencies = linkage()
        startup, idle, active = measure()
    except BenchmarkError as exc:
        print(f"# pi-zero-tui benchmark\n\nNot completed: {exc}")
        return 1
    except (OSError, subprocess.SubprocessError, AssertionError):
        # Harness failures can contain raw PTY output and OS errors can expose paths.
        print("# pi-zero-tui benchmark\n\nNot completed: OS, `ldd`, or PTY failure.")
        return 1

    print(f"""# pi-zero-tui benchmark (Linux)

- TUI executable size (`stat`): {size:,} bytes
- TUI dependencies (`ldd`, names only): {dependencies}
- Startup median ({RUNS} launches): {startup:.3f} ms

| TUI process state | VmRSS (KiB) | VmHWM (KiB) |
| --- | ---: | ---: |
| Idle | {idle[0]} | {idle[1]} |
| Active (waiting for HTTP) | {active[0]} | {active[1]} |

Startup is measured in the parent from immediately before `Popen` to receipt
of the first complete idle frame (cursor-show sequence) on the 120×36 PTY.
Each launch is a fresh process; OS caches are not cleared.

Both memory samples are from `/proc/<tui-pid>/status` on the last launch.
Idle is sampled just after the first frame. Active is sampled after a busy
frame and after the real PI CLI's POST reaches the loopback mock. The mock
holds its final reply until after the sample; the benchmark then verifies the
TUI renders that reply and returns to idle. VmHWM is the lifetime peak RSS up
to each sample, not a per-phase peak. Neither metric includes the PI CLI child
or the mock server. The workload uses only synthetic data.""")
    return 0


if __name__ == "__main__":
    sys.exit(main())
