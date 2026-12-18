#!/usr/bin/env python3
"""Benchmark fresh CLI executions on Linux (Python 3.9+, /proc and pidfds).

Run: python3 benchmarks/benchmark.py [--runs 3] [--target node|pi-zero|both]
Times are wall-clock spawn-to-exit; filesystem caches are not flushed. The Node
compile cache is disabled. RSS is the CLI process's own VmHWM, not a process-tree
sum (in particular, it does not include pi-zero's curl helpers).
"""

import argparse
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import math
import os
from pathlib import Path
import select
import signal
from statistics import median
import subprocess
import tempfile
import threading
import time


NODE = Path('/tmp/baseline/node_modules/.bin/pi')
ZERO = Path(__file__).resolve().parent.parent / 'bin/pi-zero'
MODEL = 'benchmark-model'
PROVIDER = 'benchmark-local'
KEY = 'dummy-loopback-benchmark-key'
API_PATH = '/v1/chat/completions'
PROMPT = 'Read bench.txt, then replace before with after.'
SYSTEM = 'You are a coding assistant. Use tools to read and edit files.'
DONE = 'Benchmark edit complete.'
TIMEOUT = 20


def tool_call(name, **arguments):
    return {'id': f'bench-{name}', 'type': 'function',
            'function': {'name': name, 'arguments': json.dumps(arguments)}}


def response(turn, stream):
    if turn == 0:
        call = tool_call('read', path='bench.txt')
    elif turn == 1:
        call = tool_call('edit', path='bench.txt',
                         edits=[{'oldText': 'before', 'newText': 'after'}])
    else:
        call = None
    finish = 'tool_calls' if call else 'stop'
    envelope = {'id': f'chatcmpl-bench-{turn}', 'created': 1, 'model': MODEL}
    message = {'role': 'assistant', 'content': None if call else DONE}
    if call:
        message['tool_calls'] = [call]
    if not stream:
        body = dict(envelope, object='chat.completion', choices=[
            {'index': 0, 'message': message, 'finish_reason': finish}])
        return 'application/json', json.dumps(body).encode()

    def chunk(delta, reason=None):
        data = dict(envelope, object='chat.completion.chunk', choices=[
            {'index': 0, 'delta': delta, 'finish_reason': reason}])
        return 'data: ' + json.dumps(data) + '\n\n'

    delta = {'tool_calls': [dict(call, index=0)]} if call else {'content': DONE}
    events = chunk({'role': 'assistant'}) + chunk(delta) + chunk({}, finish)
    return 'text/event-stream', (events + 'data: [DONE]\n\n').encode()


class PeakRSS:
    def __init__(self):
        self.pid = None
        self.pid_ready = threading.Event()
        self.serving = threading.Event()
        self.samples = []

    def sample(self):
        try:
            with open(f'/proc/{self.pid}/status', 'rb') as status:
                for line in status:
                    if line.startswith(b'VmHWM:'):
                        self.samples.append(int(line.split()[1]))
                        break
        except (FileNotFoundError, ProcessLookupError):
            pass  # Process exited; retain previous samples.

    def on_request(self):
        # A POST proves the CLI has exec'd, so we cannot sample the Python image.
        if self.pid_ready.wait(TIMEOUT):
            self.sample()
            self.serving.set()


@contextmanager
def mock_server(peak):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.connection.settimeout(3)
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if not 0 < size <= 1024 * 1024:
                    raise ValueError('invalid Content-Length')
                body = json.loads(self.rfile.read(size))
                if not isinstance(body, dict):
                    raise ValueError('expected a request object')
            except (ValueError, OSError):
                self.send_error(400, 'Invalid mock request')
                return
            turn = len(requests)
            requests.append((self.path, body))
            if self.path != API_PATH or turn >= 3:
                self.send_error(404, 'Unexpected mock request')
                return
            peak.on_request()
            mime, data = response(turn, body.get('stream') is True)
            self.send_response(200)
            self.send_header('Content-Type', mime)
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, *_args):
            pass

    with HTTPServer(('127.0.0.1', 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever,
                                  kwargs={'poll_interval': 0.02}, daemon=True)
        worker.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}/v1', requests
        finally:
            server.shutdown()
            worker.join()


def run(args, cwd, env, peak=None):
    with tempfile.TemporaryFile(dir=cwd) as out, tempfile.TemporaryFile(dir=cwd) as err:
        start = time.perf_counter()
        proc = subprocess.Popen(args, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                stdout=out, stderr=err, start_new_session=True)
        try:
            if peak is not None:
                peak.pid = proc.pid
                peak.pid_ready.set()
            pidfd = os.pidfd_open(proc.pid)
            try:
                poll = select.poll()
                poll.register(pidfd, select.POLLIN)
                while True:
                    left = TIMEOUT - (time.perf_counter() - start)
                    if left <= 0:
                        raise RuntimeError(f'{args[0]} timed out after {TIMEOUT}s')
                    ms = math.ceil(left * 1000)
                    if poll.poll(ms if peak is None else min(ms, 5)):
                        break
                    if peak is not None and peak.serving.is_set():
                        peak.sample()
            finally:
                os.close(pidfd)
            _, status, usage = os.wait4(proc.pid, 0)
            elapsed_ms = (time.perf_counter() - start) * 1000
            proc.returncode = os.waitstatus_to_exitcode(status)
        finally:
            if proc.returncode is None:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait()
        out.seek(0)
        err.seek(0)
        stdout = out.read().decode('utf-8', errors='replace').strip()
        stderr = err.read().decode('utf-8', errors='replace').strip()
    if proc.returncode:
        raise RuntimeError(f'{args[0]} exited {proc.returncode}\n{stdout}\n{stderr}')
    # wait4 supplies CPU times. Its ru_maxrss can include the fork/exec RSS of
    # this Python harness on Linux, so it is not used as the benchmark's RSS.
    return stdout, {'wall_ms': round(elapsed_ms, 3),
                    'user_ms': round(usage.ru_utime * 1000, 3),
                    'sys_ms': round(usage.ru_stime * 1000, 3)}


def clean_env(home, agent_dir, scratch):
    return {'PATH': '/usr/local/bin:/usr/bin:/bin', 'LC_ALL': 'C',
            'HOME': str(home), 'XDG_CONFIG_HOME': str(home / 'config'),
            'XDG_CACHE_HOME': str(home / 'cache'), 'XDG_DATA_HOME': str(home / 'data'),
            'XDG_STATE_HOME': str(home / 'state'), 'TMPDIR': str(scratch),
            'PI_CODING_AGENT_DIR': str(agent_dir), 'PI_OFFLINE': '1',
            'NODE_DISABLE_COMPILE_CACHE': '1'}


def validate_session(requests, stdout, file, node):
    if len(requests) != 3 or any(path != API_PATH or body.get('model') != MODEL
                                 for path, body in requests):
        raise RuntimeError('Expected exactly three requests to the loopback benchmark model')
    if node and not all(body.get('stream') is True for _, body in requests):
        raise RuntimeError('Expected Node Pi to use SSE on all three turns')
    for (_, body), name in zip(requests[1:], ('read', 'edit')):
        last = body.get('messages', [{}])[-1]
        if last.get('role') != 'tool' or last.get('tool_call_id') != f'bench-{name}':
            raise RuntimeError(f'No {name} tool result in the next request')
        if name == 'read' and 'before' not in json.dumps(last.get('content')):
            raise RuntimeError('Read result did not include the original file content')
    if DONE not in stdout or file.read_bytes() != b'after\n':
        raise RuntimeError(f'Edit or final response missing: {stdout!r}')


def benchmark(binary, node, runs):
    versions, sessions = [], []
    version = None
    for _ in range(runs):
        with tempfile.TemporaryDirectory(prefix='pi-bench-') as tmp:
            home, agent, cwd, scratch = [Path(tmp) / d for d in ('home', 'agent', 'work', 'tmp')]
            for directory in (home, agent, cwd, scratch):
                directory.mkdir()
            env = clean_env(home, agent, scratch)
            reported, timing = run([binary, '--version'], cwd, env)
            if not reported or (node and reported != '1.10.0') or version not in (None, reported):
                raise RuntimeError(f'Unexpected version for {binary}: {reported!r}')
            version = reported
            versions.append(timing['wall_ms'])

            file = cwd / 'bench.txt'
            file.write_bytes(b'before\n')
            peak = PeakRSS()
            with mock_server(peak) as (base, requests):
                if node:
                    config = {'providers': {PROVIDER: {
                        'baseUrl': base, 'api': 'openai-completions', 'apiKey': KEY,
                        'models': [{'id': MODEL}],
                    }}}
                    (agent / 'models.json').write_text(json.dumps(config), encoding='utf-8')
                    args = ['--no-session', '--no-extensions', '--no-mcp', '--no-skills',
                            '--no-prompt-templates', '--no-context-files', '--no-themes',
                            '--no-approve', '--model', f'{PROVIDER}/{MODEL}',
                            '--system-prompt', SYSTEM]
                else:
                    if CURL:
                        env.update(OPENAI_API_KEY=KEY, OPENAI_BASE_URL=base)
                    args = ['--api-url', base + '/chat/completions', '--model', MODEL,
                            '--system', SYSTEM, '--max-turns', '3']
                stdout, stats = run([binary, *args, '-p', PROMPT], cwd, env, peak)
            validate_session(requests, stdout, file, node)
            if not peak.samples:
                raise RuntimeError(f'No VmHWM samples for {binary}')
            sessions.append(dict(stats, peak_rss_kib=max(peak.samples)))
    return {'binary': str(binary), 'version': version,
            'startup_ms': versions, 'startup_median_ms': round(median(versions), 3),
            'session_runs': sessions,
            'session_median_ms': round(median(s['wall_ms'] for s in sessions), 3),
            'session_max_peak_rss_kib': max(s['peak_rss_kib'] for s in sessions)}


def main():
    global CURL
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runs', type=int, default=3, help='fresh runs per workload and target')
    parser.add_argument('--target', choices=['both', 'node', 'pi-zero'], default='both')
    parser.add_argument('--node', type=Path, default=NODE, help='path to the Node Pi 1.10.0 CLI')
    parser.add_argument('--pi-zero', type=Path, default=ZERO, help='path to the pi-zero binary')
    parser.add_argument("--curl", action="store_true", help="use dummy bearer to exercise curl path")
    args = parser.parse_args()
    CURL = args.curl
    if args.runs < 1:
        parser.error('--runs must be positive')
    if not hasattr(os, 'pidfd_open') or not Path('/proc/self/status').is_file():
        parser.error('benchmark requires Linux /proc and Python with os.pidfd_open')
    results = {}
    for name, path in (('node', args.node), ('pi-zero', args.pi_zero)):
        if args.target not in ('both', name):
            continue
        path = path.absolute()
        if not path.is_file() and name == 'pi-zero' and args.target == 'both':
            results[name] = {'skipped': f'{path} is not built'}
            continue
        if not path.is_file() or not os.access(path, os.X_OK):
            parser.error(f'{path} is not an executable file')
        try:
            results[name] = benchmark(path, name == 'node', args.runs)
        except (OSError, RuntimeError) as exc:
            parser.exit(1, f'{name}: {exc}\n')
    print(json.dumps(results, indent=2))


if __name__ == '__main__':
    main()
