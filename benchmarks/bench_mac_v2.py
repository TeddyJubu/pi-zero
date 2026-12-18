#!/usr/bin/env python3
"""Measure fresh CLI, thin client and in-process socket use on Apple Silicon."""
import argparse, json, os, platform, socket, statistics, subprocess, sys, tempfile, time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tests'))
from test_mac_v2 import assistant, call, persistent_server


def elapsed(fn):
    start = time.perf_counter_ns()
    result = fn()
    return (time.perf_counter_ns() - start) / 1e6, result


def ask(path):
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(15)
        sock.connect(str(path))
        sock.sendall(b'Update notes.\n')
        with sock.makefile('rb') as reply:
            return reply.read()


def run(binary, n):
    with tempfile.TemporaryDirectory(dir='/tmp') as tmp:
        work = Path(tmp)
        path = work / 'agent.sock'
        env = {'PATH': os.defpath, 'HOME': tmp}
        def invoke(*args):
            return subprocess.check_output([binary, *args], cwd=tmp, env=env, timeout=15)
        times = {key: [] for key in ('version', 'fresh', 'client', 'socket')}
        for _ in range(n):
            ms, version = elapsed(lambda: invoke('--version'))
            times['version'].append(ms)
        replies = [assistant(calls=[call('r', 'read', path='notes')]),
                   assistant(calls=[call('e', 'edit', path='notes',
                       edits=[{'oldText':'before', 'newText':'after'}])]), assistant('Done.')]
        with persistent_server(*(replies * n * 3)) as (url, posts, conns):
            def measure(mode, fn):
                for _ in range(n):
                    notes = work/'notes'
                    notes.write_text('before\n')
                    ms, ans = elapsed(fn)
                    if ans != b'Done.\n' or notes.read_text() != 'after\n':
                        raise RuntimeError((mode, ans))
                    times[mode].append(ms)
            measure('fresh', lambda: invoke('-p', '--api-url', url, 'Update notes.'))
            with subprocess.Popen([binary, '--daemon', '--socket', path, '--api-url', url],
                                  cwd=tmp, env=env, stdin=subprocess.DEVNULL) as daemon:
                try:
                    deadline = time.monotonic() + 10
                    while not path.exists():
                        if daemon.poll() is not None or time.monotonic() > deadline:
                            raise RuntimeError('daemon startup failed')
                        time.sleep(.01)
                    measure('client', lambda: invoke('--client', '--socket', path, 'Update notes.'))
                    measure('socket', lambda: ask(path))
                    def sample():
                        return subprocess.check_output(['ps', '-p', str(daemon.pid), '-o', 'rss=,time=,state='], text=True).strip()
                    idle = [sample()]
                    time.sleep(2)
                    idle.append(sample())
                finally:
                    daemon.terminate()
                    daemon.wait(timeout=5)
        if len(posts) != 9*n or len(conns) != n+1:
            raise RuntimeError(f'unexpected POST/connection count {len(posts)}/{len(conns)}')
        print(json.dumps(dict(version=version.decode().strip(), runs=n, platform=platform.platform(),
            bytes=binary.stat().st_size, posts=len(posts), accepts=len(conns),
            median_ms={k:round(statistics.median(v), 4) for k,v in times.items()},
            idle_ps_rss_kib_cpu_time_state=idle, raw_ms=times), indent=2))


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--bin', type=Path, default=ROOT/'bin/pi-zero-darwin-arm64')
    ap.add_argument('--runs', type=int, default=10)
    args = ap.parse_args()
    if (platform.system(), platform.machine()) != ('Darwin', 'arm64') or args.runs < 1:
        ap.error('requires Apple Silicon macOS and positive --runs')
    run(args.bin.resolve(), args.runs)
