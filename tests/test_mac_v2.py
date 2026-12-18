#!/usr/bin/env python3
"""Darwin v2 integration: run directly on Apple Silicon or via verify_arm64_emu.py."""

import contextlib
import http.server
import json
import os
from pathlib import Path
import signal
import socket
import stat
import subprocess
import tempfile
import threading
import time
import unittest

import test_integration as integration
from test_integration import ENDPOINT, TIMEOUT, assistant, call, completion

BIN = integration.BIN
TRACE_BIN = None  # Set by the emulator runner, not required on native macOS.


@contextlib.contextmanager
def persistent_server(*responses, chunked=False, stale_after=None, close_after=None):
    """Serve framed HTTP/1.1 messages and count accepted sockets, not just POSTs."""
    requests = []
    accepted = []

    class Server(http.server.HTTPServer):
        def get_request(self):
            conn, address = super().get_request()
            conn.settimeout(5)
            accepted.append(address)
            return conn, address

    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self):
            try:
                if (self.request_version, self.headers.get('Host'), self.headers.get('Connection')) != (
                        'HTTP/1.1', f'127.0.0.1:{self.server.server_port}', 'keep-alive'):
                    raise ValueError('wrong HTTP version, Host or Connection')
                size = int(self.headers["Content-Length"])
                if not 0 < size <= 1024 * 1024:
                    raise ValueError(f"unexpected Content-Length: {size}")
                body = json.loads(self.rfile.read(size))
            except (TypeError, ValueError, OSError) as exc:
                requests.append((self.path, self.headers.get_content_type(), exc))
                self.send_error(400)
                return
            index = len(requests)
            requests.append((self.path, self.headers.get_content_type(), body))
            if self.path != ENDPOINT or index >= len(responses):
                self.send_error(404)
                return
            data = json.dumps(completion(responses[index])).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            if index == close_after:
                self.send_header('Connection', 'close')
            if chunked:
                self.send_header("Transfer-Encoding", "chunked")
            else:
                self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            try:
                if chunked:
                    for pos in range(0, len(data), 23):
                        part = data[pos:pos + 23]
                        self.wfile.write(f"{len(part):x}\r\n".encode() + part + b"\r\n")
                    self.wfile.write(b"0\r\n\r\n")
                else:
                    self.wfile.write(data)
                if index == stale_after:
                    # Send a normal FIN despite the reusable response headers.
                    self.connection.shutdown(socket.SHUT_WR)
                    self.close_connection = True
            except (BrokenPipeError, ConnectionResetError):
                self.close_connection = True

        def log_message(self, *args):
            pass

    with Server(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever,
                                  kwargs={"poll_interval": 0.02}, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}{ENDPOINT}", requests, accepted
        finally:
            server.shutdown()
            worker.join()


class MacV2(unittest.TestCase):
    success = integration.Integration.success
    request_bodies = integration.Integration.request_bodies
    roles = integration.Integration.roles
    tool_results = integration.Integration.tool_results

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="pi-zero-v2-", dir="/tmp")
        self.addCleanup(tmp.cleanup)
        self.cwd = Path(tmp.name)
        # No user configuration, proxies, or credentials are inherited.
        self.env = {"PATH": os.defpath, "HOME": str(self.cwd), "LC_ALL": "C"}

    def run_cli(self, *args, stdin="", program=None):
        return subprocess.run([program or BIN, *args], cwd=self.cwd, env=self.env, input=stdin,
                              capture_output=True, text=True, encoding="utf-8", timeout=TIMEOUT)

    def read_edit_workload(self):
        path = self.cwd / "notes.txt"
        path.write_bytes(b"before\n")
        read = call("read-notes", "read", path=path.name)
        edit = call("edit-notes", "edit", path=path.name,
                    edits=[{"oldText": "before", "newText": "after"}])
        responses = (assistant(calls=[read]), assistant(calls=[edit]), assistant("Done."))
        return path, read, edit, responses

    def check_read_edit(self, result, requests, path, read, edit):
        self.success(result)
        self.assertIn("Done.\n", result.stdout)
        first, second, third = self.request_bodies(requests, 3)
        self.assertEqual(self.roles(first), ["system", "user"])
        self.assertEqual(second["messages"][:2], first["messages"])
        self.assertEqual(third["messages"][:len(second["messages"])], second["messages"])
        self.assertEqual(self.tool_results(second, read), ["before\n"])
        self.tool_results(third, edit)
        self.assertEqual(path.read_bytes(), b"after\n")

    def read_edit_session(self, *, chunked=False, stale_after=None, program=None):
        path, read, edit, responses = self.read_edit_workload()
        with persistent_server(*responses, chunked=chunked, stale_after=stale_after) as (url, requests, accepted):
            result = self.run_cli("-p", "--api-url", url, "Read and edit notes.txt.", program=program)
        self.check_read_edit(result, requests, path, read, edit)
        self.assertEqual(len(accepted), 1 if stale_after is None else 2, accepted)
        return result

    def test_keepalive_three_turn_read_edit(self):
        self.read_edit_session()

    def test_chunked_three_turn_read_edit(self):
        self.read_edit_session(chunked=True)

    def test_explicit_connection_close(self):
        path, read, edit, replies = self.read_edit_workload()
        with persistent_server(*replies, close_after=1) as (url, requests, accepted):
            result = self.run_cli('-p', '--api-url', url, 'Update notes')
        self.check_read_edit(result, requests, path, read, edit)
        self.assertEqual(len(accepted), 2, accepted)

    def test_stale_eof_reconnect(self):
        self.read_edit_session(stale_after=0)

    def test_tcp_nodelay_trace(self):
        if TRACE_BIN is None:
            self.skipTest("syscall trace is provided by the emulator")
        result = self.read_edit_session(program=TRACE_BIN)
        trace = self.syscall_trace(result.stderr)
        nodelay = [entry for entry in trace if entry["syscall"] == 105 and entry["args"][1:3] == [6, 1]]
        self.assertEqual(len(nodelay), 1, trace)
        self.assertFalse(nodelay[0]["error"], nodelay)
        self.assertEqual(nodelay[0]["optval"], 1)
        connects = [entry for entry in trace if entry["syscall"] == 98]
        self.assertEqual(len(connects), 1, trace)
        self.assertEqual(connects[0]["args"][0], nodelay[0]["args"][0])
        self.assertLess(trace.index(nodelay[0]), trace.index(connects[0]))
        writes = [e for e in trace if e['syscall'] == 4 and e['args'][0] == connects[0]['args'][0]]
        self.assertEqual(len(writes), 3, writes)
        self.assertTrue(all(e['ret'] == e['args'][2] for e in writes))

    @staticmethod
    def syscall_trace(stderr):
        return [json.loads(line.removeprefix("xnu-trace ")) for line in stderr.splitlines()
                if line.startswith("xnu-trace ")]

    def check_advice_trace(self, stderr):
        advice = [entry for entry in self.syscall_trace(stderr) if entry["syscall"] == 75]
        self.assertEqual([entry["args"][2] for entry in advice], [8, 7, 8, 7], advice)
        self.assertEqual(len({tuple(entry["args"][:2]) for entry in advice}), 1, advice)
        for entry in advice:
            address, length, _ = entry["args"]
            self.assertGreater(length, 0, entry)
            self.assertEqual(address % 0x4000, 0, entry)
            self.assertEqual(length % 0x4000, 0, entry)
            self.assertFalse(entry["error"], entry)

    def test_safe_socket_collision(self):
        target = self.cwd / 'ordinary'
        target.write_text('preserve')
        link = self.cwd / 'link'
        link.symlink_to(target)
        for entry in (target, link):
            result = self.run_cli('--daemon', '--socket', str(entry))
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(entry.read_text(), 'preserve')
        self.assertTrue(link.is_symlink())
        with socket.socket(socket.AF_UNIX) as live:
            name = str(self.cwd / 'live')
            live.bind(name)
            live.listen(2)
            result = self.run_cli('--daemon', '--socket', name)
            self.assertNotEqual(result.returncode, 0)
            self.assertTrue(Path(name).is_socket())

    def test_daemon_client_multi_turn_and_shutdown(self):
        sock = self.cwd / "pi-zero.sock"
        # Leave a same-user, unlistened stale socket for startup recovery.
        with socket.socket(socket.AF_UNIX) as stale:
            stale.bind(str(sock))
        os.chmod(sock, 0o600)
        old_inode = sock.stat().st_ino
        path, read, edit, responses = self.read_edit_workload()
        with persistent_server(*responses, assistant("Fresh session.")) as (url, requests, accepted):
            with subprocess.Popen([TRACE_BIN or BIN, "--daemon", "--socket", sock, "--api-url", url],
                                  cwd=self.cwd, env=self.env, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as daemon:
                try:
                    deadline = time.monotonic() + TIMEOUT
                    while daemon.poll() is None and time.monotonic() < deadline:
                        try:
                            if sock.stat().st_ino != old_inode or stat.S_IMODE(sock.stat().st_mode) == 0o700:
                                break
                        except FileNotFoundError:
                            pass
                        time.sleep(0.01)
                    if daemon.poll() is not None:
                        stdout, stderr = daemon.communicate()
                        self.fail(f"daemon exited at startup: {stdout!r}, {stderr!r}")
                    self.assertTrue(sock.is_socket(), "daemon did not create its Unix socket")
                    self.assertEqual(stat.S_IMODE(sock.stat().st_mode) & 0o077, 0)
                    first = self.run_cli("--client", "--socket", str(sock), "Read and edit notes.txt.")
                    self.check_read_edit(first, requests, path, read, edit)
                    second = self.run_cli("--client", "--socket", str(sock), stdin="Start fresh.\n")
                    self.success(second)
                    self.assertIn("Fresh session.\n", second.stdout)
                    self.assertIsNone(daemon.poll(), "daemon exited after serving a client")
                finally:
                    if daemon.poll() is None:
                        daemon.terminate()
                    try:
                        stdout, stderr = daemon.communicate(timeout=5)
                    except subprocess.TimeoutExpired:
                        daemon.kill()
                        daemon.communicate()
                        raise
                self.assertIn(daemon.returncode, (0, -signal.SIGTERM), (stdout, stderr))
                if TRACE_BIN is not None:
                    self.check_advice_trace(stderr)
        self.assertEqual(len(accepted), 1, accepted)
        *_, fresh = self.request_bodies(requests, 4)
        self.assertEqual(self.roles(fresh), ["system", "user"])
        self.assertEqual(fresh["messages"][-1]["content"], "Start fresh.")


if __name__ == "__main__":
    unittest.main()
