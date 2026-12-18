#!/usr/bin/env python3
"""Exercise `pi-zero --tui` (the unified binary) in real PTYs; HTTP requests never leave loopback."""

import contextlib
import errno
import fcntl
import http.server
import json
import os
from pathlib import Path
import pty
import re
import select
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time
import unittest


_DARWIN_ARM64 = (sys.platform == "darwin" and os.uname().machine == "arm64")
_ROOT = Path(__file__).resolve().parents[1]
_UNIFIED = str(_ROOT / "bin" / ("pi-zero-darwin-arm64" if _DARWIN_ARM64 else "pi-zero"))
# One executable serves both roles: TUI_BIN is launched as `TUI_BIN --tui ...`.
TUI_BIN = Path(os.environ.get("TUI_BIN", _UNIFIED)).expanduser().resolve()
PI_BIN = Path(os.environ.get("PI_BIN", _UNIFIED)).expanduser().resolve()
ENDPOINT = "/mock/v1/chat/completions"
TIMEOUT = 5

def _norm_termios(attrs):
    a = list(attrs)
    a[3] &= ~getattr(termios, 'PENDIN', 0)
    return a


def clean_env(home):
    # No inherited config, proxies, or real API credentials. The auth value is
    # purely a fixture for CLI builds that require a key even against localhost.
    return {"PATH": os.defpath, "HOME": os.fspath(home), "TERM": "xterm",
            "LC_ALL": "C", "OPENAI_API_KEY": "local-test"}


class TUI:
    """Spawn the TUI on a PTY without taking over the test runner's terminal.

    expect() consumes through the first match and preserves any later bytes in
    the same read; EOF and timeout assertions include recent terminal output.
    """

    def __init__(self, *args, cwd=None, setup=None):
        self.master = self.slave = None
        self.proc = None
        self.pending = bytearray()
        self.recent = bytearray()
        self.eof = False
        self.home = tempfile.TemporaryDirectory(prefix="pi-tui-home-")
        try:
            self.master, self.slave = pty.openpty()
            os.set_blocking(self.master, False)
            self.before = termios.tcgetattr(self.slave)
            self.resize(120, 36)
            env = clean_env(self.home.name)
            if setup is not None:
                # Let a test pre-seed $HOME and adjust the environment before spawn.
                setup(self.home.name, env)
            self.proc = subprocess.Popen(
                [TUI_BIN, "--tui", *args], cwd=cwd if cwd is not None else self.home.name,
                env=env, stdin=self.slave, stdout=self.slave,
                stderr=self.slave, start_new_session=True,
            )
            self.startup = self.expect(b"pi-zero-tui")
        except BaseException:
            self.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def resize(self, cols, rows):
        fcntl.ioctl(self.slave, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        if self.proc is not None:
            self.proc.send_signal(signal.SIGWINCH)

    def send(self, data):
        remaining = memoryview(data)
        deadline = time.monotonic() + TIMEOUT
        while remaining:
            if time.monotonic() >= deadline:
                raise AssertionError(f"PTY input timed out; output tail: {self.recent[-2048:]!r}")
            # Limit each write and pump output too: a redraw-heavy app and a
            # large paste can otherwise fill both directions of the PTY.
            readable, writable, _ = select.select(
                [self.master], [self.master], [], max(0, deadline - time.monotonic()))
            if readable:
                self._read_ready()
            if writable:
                try:
                    remaining = remaining[os.write(self.master, remaining[:512]):]
                except BlockingIOError:
                    pass

    def _read_ready(self):
        try:
            data = os.read(self.master, 65536)
        except BlockingIOError:
            return False
        except OSError as exc:
            if exc.errno != errno.EIO:  # Linux reports a closed slave as EIO.
                raise
            data = b""
        if data:
            self.pending.extend(data)
            self.recent.extend(data)
            del self.recent[:-8192]
        else:
            self.eof = True
        return bool(data)

    def _pump(self, timeout):
        if self.master is not None and not self.eof:
            if select.select([self.master], [], [], timeout)[0]:
                return self._read_ready()
        elif timeout:
            time.sleep(timeout)
        return False

    def _expect(self, find, description, timeout):
        deadline = time.monotonic() + timeout
        while True:
            end = find(self.pending)
            if end is not None:
                matched = bytes(self.pending[:end])
                del self.pending[:end]
                return matched
            remaining = deadline - time.monotonic()
            if remaining <= 0 or self.eof or self.proc.poll() is not None:
                # The parent keeps the slave for termios checks, so child exit
                # need not make the master readable as EOF. Drain what is left.
                if remaining > 0 and self._pump(0):
                    continue
                raise AssertionError(f"Expected {description}; exit={self.proc.poll()}, "
                                     f"PTY output tail: {bytes(self.recent)!r}")
            self._pump(min(remaining, 0.05))

    def expect(self, data, timeout=TIMEOUT):
        def find(buf):
            offset = buf.find(data)
            return None if offset < 0 else offset + len(data)

        return self._expect(find, repr(data), timeout)

    def expect_re(self, pattern, timeout=TIMEOUT):
        pattern = re.compile(pattern)

        def find(buf):
            match = pattern.search(buf)
            return match.end() if match else None

        return self._expect(find, repr(pattern.pattern), timeout)

    def wait(self, timeout=TIMEOUT):
        deadline = time.monotonic() + timeout
        while self.proc.poll() is None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AssertionError(f"TUI did not exit; output tail: {bytes(self.recent)!r}")
            self._pump(min(remaining, 0.05))
        while self._pump(0):
            pass
        return self.proc.returncode

    def hangup(self):
        os.close(self.master)
        self.master = None

    def close(self):
        try:
            if self.proc is not None and self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.wait(timeout=1)
                except AssertionError:
                    self.proc.kill()
                    self.proc.wait(timeout=TIMEOUT)
        finally:
            for name in ("master", "slave"):
                fd = getattr(self, name)
                if fd is not None:
                    os.close(fd)
                    setattr(self, name, None)
            self.home.cleanup()


def assistant(content=None, *calls):
    message = {"role": "assistant", "content": content}
    if calls:
        message["tool_calls"] = list(calls)
    return message


def call(call_id, tool, **args):
    return {"id": call_id, "type": "function",
            "function": {"name": tool, "arguments": json.dumps(args)}}


@contextlib.contextmanager
def mock_http(*replies):
    """Yield the full API URL and recorded (path, JSON) requests.

    Reply fixtures can be assistant messages, (status, bytes), or callables
    returning either. Separate server threads let a new turn progress while a
    cancelled request's response remains deliberately blocked.
    """
    requests = []
    lock = threading.Lock()

    class Handler(http.server.BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(TIMEOUT)
            super().setup()

        def do_POST(self):
            try:
                size = int(self.headers["Content-Length"])
                if not 0 < size <= 1024 * 1024:
                    raise ValueError(f"unexpected body size {size}")
                body = json.loads(self.rfile.read(size))
            except (TypeError, ValueError, OSError) as exc:
                body = repr(exc)
            with lock:
                index = len(requests)
                requests.append((self.path, body, self.headers.get("Authorization")))
            if self.path != ENDPOINT or not isinstance(body, dict) or index >= len(replies):
                status, data = 400, b'{"error":{"message":"unexpected request"}}'
            else:
                reply = replies[index]
                if callable(reply):
                    reply = reply(self.connection)
                if isinstance(reply, tuple):
                    status, data = reply
                else:
                    status = 200
                    data = json.dumps({"id": "test", "object": "chat.completion",
                                       "created": 0, "model": "mock-model", "choices": [{
                                           "index": 0, "message": reply, "finish_reason":
                                           "tool_calls" if "tool_calls" in reply else "stop",
                                       }]}).encode()
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, *args):
            pass

    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}{ENDPOINT}", requests
        finally:
            server.shutdown()
            thread.join()


class TerminalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="pi-tui-test-")
        self.addCleanup(tmp.cleanup)
        self.cwd = Path(tmp.name)

    def cli(self, *args, stdin=None, stdout=subprocess.PIPE):
        return subprocess.run([TUI_BIN, "--tui", *args], cwd=self.cwd, env=clean_env(self.cwd),
                              stdin=subprocess.DEVNULL if stdin is None else stdin,
                              stdout=stdout, stderr=subprocess.PIPE, timeout=TIMEOUT)

    def test_help_version_and_bad_flags(self):
        for flag in ("-h", "--help"):
            with self.subTest(flag=flag):
                result = self.cli(flag)
                self.assertEqual(result.returncode, 0, result)
                for option in (b"--socket", b"--pi-bin", b"--api-url", b"--model",
                               b"--system", b"--max-turns", b"--no-alt-screen"):
                    self.assertIn(option, result.stdout)
        for flag in ("-v", "--version"):
            with self.subTest(flag=flag):
                result = self.cli(flag)
                self.assertEqual(result.returncode, 0, result)
                self.assertRegex(result.stdout, rb"\d+\.\d+(?:\.\d+)?")
        for args in [("--bogus-flag",), ("--socket",), ("--pi-bin",), ("--api-url",),
                     ("--model",), ("--system",), ("--max-turns",),
                     ("--max-turns", "0"), ("--max-turns", "-1"), ("--max-turns", "3x")]:
            # Give bad arguments real TTYs: a non-TTY failure must not masquerade
            # as successful argument validation.
            with self.subTest(args=args):
                master, slave = pty.openpty()
                try:
                    before = termios.tcgetattr(slave)
                    result = subprocess.run([TUI_BIN, "--tui", *args], cwd=self.cwd,
                                            env=clean_env(self.cwd), stdin=slave, stdout=slave,
                                            stderr=subprocess.PIPE, timeout=TIMEOUT)
                    self.assertGreater(result.returncode, 0, result)
                    self.assertTrue(result.stderr.strip(), result)
                    self.assertEqual(termios.tcgetattr(slave), before)
                finally:
                    os.close(master)
                    os.close(slave)

    def test_non_tty_on_either_stream(self):
        master, slave = pty.openpty()
        try:
            for stdin, stdout in ((None, slave), (slave, subprocess.PIPE),
                                  (None, subprocess.PIPE)):
                with self.subTest(stdin=stdin, stdout=stdout):
                    result = self.cli(stdin=stdin, stdout=stdout)
                    self.assertGreater(result.returncode, 0, result)
                    self.assertRegex(result.stderr.lower(), rb"tty|terminal")
        finally:
            os.close(master)
            os.close(slave)

    def test_terminal_cleanup(self):
        actions = {
            "slash quit": b"/quit\r", "ctrl-D": b"\x04", "double ctrl-C": b"\x03\x03",
            "SIGTERM": signal.SIGTERM, "SIGHUP": signal.SIGHUP,
        }
        for name, action in actions.items():
            with self.subTest(action=name), TUI(cwd=self.cwd) as ui:
                startup = ui.startup + ui.expect(b"idle") + ui.expect(b"\x1b[?25h")
                self.assertIn(b"\x1b[?1049h", startup)
                raw = termios.tcgetattr(ui.slave)
                self.assertFalse(raw[3] & (termios.ECHO | termios.ICANON), raw)
                if isinstance(action, bytes):
                    ui.send(action)
                    self.assertEqual(ui.wait(), 0)
                else:
                    ui.proc.send_signal(action)
                    self.assertIn(ui.wait(), (0, 128 + action, -action))
                cleanup = bytes(ui.pending)
                for code in (b"1049l", b"25h", b"2004l", b"1000l", b"1006l"):
                    esc = b"\x1b[?" + code
                    # Cursor-show must be part of the exit sequence, not merely
                    # a redraw finishing after the startup status was observed.
                    if code == b"25h":
                        self.assertIn(esc, cleanup[-128:])
                    else:
                        self.assertIn(esc, cleanup)
                self.assertEqual(_norm_termios(termios.tcgetattr(ui.slave)), _norm_termios(ui.before))

    def test_pty_hangup_exits(self):
        # The last master is deliberately closed. POSIX does not guarantee
        # that restoration data or slave tcgetattr remains readable thereafter.
        with TUI(cwd=self.cwd) as ui:
            ui.expect(b"idle")
            ui.hangup()
            self.assertIn(ui.wait(), (0, 128 + signal.SIGHUP, -signal.SIGHUP))

    def test_no_alternate_screen(self):
        with TUI("--no-alt-screen", cwd=self.cwd) as ui:
            output = ui.startup + ui.expect(b"idle")
            ui.send(b"/quit\r")
            self.assertEqual(ui.wait(), 0)
            output += bytes(ui.pending)
            self.assertNotIn(b"\x1b[?1049h", output)
            self.assertNotIn(b"\x1b[?1049l", output)
            self.assertEqual(_norm_termios(termios.tcgetattr(ui.slave)), _norm_termios(ui.before))


class DirectTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="pi-tui-direct-")
        self.addCleanup(tmp.cleanup)
        self.cwd = Path(tmp.name)

    def direct(self, url, *args):
        return TUI("--pi-bin", PI_BIN, "--api-url", url, *args, cwd=self.cwd)

    def idle_output(self, ui, marker):
        # The header precedes the transcript in each redraw. Require this
        # response and idle status in the same frame before sending new input.
        return ui.expect_re(rb"(?s)scroll:\d+ idle\b(?:(?!\x1b\[\?25l).)*?"
                            + re.escape(marker))

    def bodies(self, requests, count):
        self.assertEqual(len(requests), count, requests)
        bodies = []
        for path, body, _auth in requests:
            self.assertEqual(path, ENDPOINT)
            self.assertIsInstance(body, dict)
            self.assertFalse(body.get("stream", False))
            self.assertIsInstance(body.get("messages"), list)
            bodies.append(body)
        return bodies

    def result(self, body, expected_call):
        invoked, result = body["messages"][-2:]
        self.assertEqual(invoked["role"], "assistant")
        actual, = invoked["tool_calls"]
        self.assertEqual(actual["id"], expected_call["id"])
        self.assertEqual(actual["type"], "function")
        self.assertEqual(actual["function"]["name"], expected_call["function"]["name"])
        self.assertEqual(json.loads(actual["function"]["arguments"]),
                         json.loads(expected_call["function"]["arguments"]))
        self.assertEqual(result["role"], "tool")
        self.assertEqual(result["tool_call_id"], expected_call["id"])
        self.assertIsInstance(result["content"], str)
        return result["content"]

    def test_read_edit_bash_and_conversation_context(self):
        filename = "notes.txt"
        notes = self.cwd / filename
        notes.write_bytes(b"before\n")
        read = call("local-read", "read", path=filename)
        edit = call("local-edit", "edit", path=filename,
                    edits=[{"oldText": "before", "newText": "after"}])
        shell = call("local-shell", "bash", command="printf 'shell confirmed: '; cat notes.txt")
        final = "Local files updated."
        def delayed_read(_connection):
            time.sleep(0.03)  # Ensure the measured turn takes at least one millisecond.
            return assistant(None, read)

        replies = [delayed_read, assistant(None, edit), assistant(None, shell),
                   assistant(final), assistant("Follow-up acknowledged.")]
        with mock_http(*replies) as (url, requests), self.direct(url, "--model", "mock-model") as ui:
            header = ui.startup + ui.expect(b"idle")
            self.assertRegex(header, rb"pi-zero-tui.*direct.*mock-model.*turns:0.*tools:0.*\d+ms.*scroll:0.*idle")
            ui.send(b"Please update the notes.\r")
            ui.expect(b"busy")
            rendered = b"".join(ui.expect(text) for text in (b"[read]", b"[edit]", b"[bash]", final.encode()))
            status = rb"turns:[1-9]\d*[^\r\n]*tools:3\b[^\r\n]*[1-9]\d*ms[^\r\n]*scroll:0[^\r\n]*idle"
            if not re.search(status, rendered):
                ui.expect_re(status)
            self.assertEqual(notes.read_bytes(), b"after\n")
            ui.send(b"What was changed?\r")
            ui.expect(b"Follow-up acknowledged.")
            first, second, third, fourth, fifth = self.bodies(requests, 5)
        self.assertEqual(first["messages"][-1], {"role": "user", "content": "Please update the notes."})
        for prev, following in zip((first, second, third), (second, third, fourth)):
            self.assertEqual(following["messages"][:len(prev["messages"])], prev["messages"])
        self.assertEqual(self.result(second, read), "before\n")
        self.assertTrue(self.result(third, edit).strip())
        self.assertIn("shell confirmed: after", self.result(fourth, shell))
        self.assertEqual(fifth["messages"][-2:], [assistant(final),
                         {"role": "user", "content": "What was changed?"}])

    def test_real_write_long_prompt_and_clear_context(self):
        write = call("local-write", "write", path="new.txt", content="created")
        prompt = "中🐙" * 900
        with mock_http(assistant(None, write), assistant("Written successfully"),
                       assistant("Fresh session")) as (url, requests), self.direct(url) as ui:
            ui.send(b"\x1b[200~" + prompt.encode() + b"\x1b[201~\r")
            ui.expect(b"[write]")
            ui.expect(b"Written successfully")
            self.assertEqual((self.cwd / "new.txt").read_bytes(), b"created")
            ui.send(b"/clear\r")
            ui.expect(b"Cleared")
            ui.send(b"Fresh prompt\r")
            ui.expect(b"Fresh session")
            first, _, last = self.bodies(requests, 3)
            self.assertEqual(first["messages"][-1]["content"], prompt)
            self.assertEqual([m["role"] for m in last["messages"]], ["system", "user"])

    def test_model_command_and_custom_system(self):
        system = 'System with "quotes", a backslash \\ and a newline\nnext line'
        with mock_http(assistant("Initial reply."), assistant("Custom model reply.")) as (url, requests):
            with self.direct(url, "--model", "initial-model", "--system", system) as ui:
                self.assertIn(b"initial-model", ui.expect(b"idle"))
                ui.send(b"Initial model request.\r")
                self.idle_output(ui, b"Initial reply.")
                ui.send(b"/model custom-model\r")
                ui.expect_re(rb"pi-zero-tui[^\r\n]*custom-model")
                ui.send(b"Custom model request.\r")
                ui.expect(b"Custom model reply.")
            first, second = self.bodies(requests, 2)
        self.assertEqual([first["model"], second["model"]], ["initial-model", "custom-model"])
        for body, prompt in ((first, "Initial model request."), (second, "Custom model request.")):
            self.assertEqual(body["messages"][0], {"role": "system", "content": system})
            self.assertEqual(body["messages"][-1], {"role": "user", "content": prompt})

    def test_url_and_key_commands(self):
        with mock_http(assistant("Keyed reply.")) as (url, requests):
            with TUI("--pi-bin", PI_BIN, "--api-url", "http://127.0.0.1:9/none", cwd=self.cwd) as ui:
                ui.send(f"/url {url}\r".encode())
                ui.expect(b"API URL changed")
                ui.send(b"/key fw-secret-123\r")
                ui.expect(b"API key set")
                ui.send(b"Hello.\r")
                self.idle_output(ui, b"Keyed reply.")
                ui.send(b"\x1b[A")  # Up arrow must recall the prompt, never the key
                frame = ui.expect(b"Hello.")
                self.assertNotIn(b"fw-secret-123", frame)
                saved = Path(ui.home.name) / ".pi-zero" / "key"
                self.assertEqual(saved.read_text(), "fw-secret-123\n")
                self.assertEqual(saved.stat().st_mode & 0o777, 0o600)
            self.bodies(requests, 1)
            self.assertEqual(requests[0][2], "Bearer fw-secret-123")

    def test_key_save_replaces_symlink_without_following(self):
        with TUI("--pi-bin", PI_BIN, "--api-url", "http://127.0.0.1:9/none", cwd=self.cwd) as ui:
            victim = Path(ui.home.name) / "victim.txt"
            victim.write_text("untouched")
            keydir = Path(ui.home.name) / ".pi-zero"
            keydir.mkdir(mode=0o700)
            saved = keydir / "key"
            saved.symlink_to(victim)
            ui.send(b"/key new-secret\r")
            ui.expect(b"API key set")
            self.assertEqual(victim.read_text(), "untouched")
            self.assertFalse(saved.is_symlink())
            self.assertEqual(saved.read_text(), "new-secret\n")
            self.assertEqual(saved.stat().st_mode & 0o777, 0o600)

    def test_saved_key_loaded_at_startup(self):
        def setup(home, env):
            env.pop("OPENAI_API_KEY", None)
            keydir = Path(home) / ".pi-zero"
            keydir.mkdir(mode=0o700)
            (keydir / "key").write_text("saved-secret\n")

        with mock_http(assistant("Saved-key reply.")) as (url, requests):
            with TUI("--pi-bin", PI_BIN, "--api-url", url, setup=setup, cwd=self.cwd) as ui:
                ui.send(b"Hello.\r")
                self.idle_output(ui, b"Saved-key reply.")
            self.bodies(requests, 1)
            self.assertEqual(requests[0][2], "Bearer saved-secret")

    def test_invalid_http_responses_and_recovery(self):
        for reply in ((500, b'{"error":{"message":"mock failure"}}'), (200, b"not JSON"),
                      (200, b'{"choices":[]}')):
            with self.subTest(reply=reply), mock_http(reply, assistant("Healthy again.")) as (url, requests):
                with self.direct(url) as ui:
                    ui.send(b"Broken request.\r")
                    self.idle_output(ui, b"Error")
                    self.assertIsNone(ui.proc.poll())
                    ui.send(b"Retry request.\r")
                    ui.expect(b"Healthy again.")
                    _, retry = self.bodies(requests, 2)
                    self.assertEqual(retry["messages"][-1]["content"], "Retry request.")

    def test_self_launch_and_missing_binary(self):
        # Without --pi-bin the TUI executes its own image as the backend: a
        # relocated copy must work with no sibling binary and nothing on PATH.
        global TUI_BIN
        original = TUI_BIN
        moved = self.cwd / "elsewhere" / "renamed-agent"
        moved.parent.mkdir()
        shutil.copy2(original, moved)
        saved = os.defpath
        try:
            TUI_BIN, os.defpath = moved, os.fspath(self.cwd / "empty-path")
            with mock_http(assistant("Self launched")) as (url, requests), TUI("--api-url", url) as ui:
                ui.send(b"find backend\r")
                self.idle_output(ui, b"Self launched")
                self.bodies(requests, 1)
        finally:
            TUI_BIN, os.defpath = original, saved
        with TUI("--pi-bin", self.cwd / "nonexistent") as ui:
            ui.send(b"no backend\r")
            self.idle_output(ui, b"Error")
            ui.send(b"/status\r")
            ui.expect(b"Status")

    def test_connection_refused(self):
        # Hold the ephemeral port without listening so it cannot be claimed by
        # another process between discovery and the connection attempt.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        with self.direct(f"http://127.0.0.1:{port}{ENDPOINT}") as ui:
            ui.send(b"Try local endpoint.\r")
            ui.expect(b"Error")
            self.assertIsNone(ui.proc.poll())

    def test_max_turns_and_tool_failure(self):
        missing = call("local-missing", "read", path="does-not-exist.txt")
        with mock_http(assistant(None, missing), assistant("Recovered from missing file.")) as (url, requests):
            with self.direct(url) as ui:
                ui.send(b"Try a missing file.\r")
                ui.expect(b"[read]")
                ui.expect(b"Recovered from missing file.")
            _, second = self.bodies(requests, 2)
            self.assertRegex(self.result(second, missing).lower(), r"error|failed|not found|no such")
        with mock_http(assistant(None, missing), assistant("Should not be requested.")) as (url, requests):
            with self.direct(url, "--max-turns", "1") as ui:
                ui.send(b"Try beyond limit.\r")
                ui.expect(b"[read]")
                ui.expect(b"Error")
                self.assertIsNone(ui.proc.poll())
            self.bodies(requests, 1)

    def test_slow_cancel_then_next_turn_succeeds(self):
        started = threading.Event()
        peer_closed = threading.Event()

        def slow(connection):
            started.set()
            try:
                if connection.recv(1) == b"":
                    peer_closed.set()
            except ConnectionResetError:
                peer_closed.set()
            except socket.timeout:
                pass
            return assistant("Cancelled answer must not appear.")

        with mock_http(slow, assistant("Next turn worked.")) as (url, requests), self.direct(url) as ui:
            ui.send(b"Slow request.\r")
            ui.expect(b"busy")
            self.assertTrue(started.wait(TIMEOUT), "slow request never reached the server")
            ui.send(b"\x03")
            self.idle_output(ui, b"Cancelled")
            self.assertTrue(peer_closed.wait(TIMEOUT), "cancellation did not close the HTTP connection")
            self.assertIsNone(ui.proc.poll())
            ui.send(b"Fast request.\r")
            seen = ui.expect(b"Next turn worked.")
            self.assertNotIn(b"Cancelled answer must not appear.", seen)
            _, fast = self.bodies(requests, 2)
            self.assertEqual(fast["messages"][-1]["content"], "Fast request.")

    def test_resize_storm_idle_and_busy(self):
        started, release = threading.Event(), threading.Event()

        def slow(_connection):
            started.set()
            release.wait(2 * TIMEOUT)
            return assistant("Resized while waiting.")

        def storm(ui):
            # Wait for an actual redraw at each size once; burst twenty more
            # signals without waiting, allowing the kernel to coalesce them.
            for cols, rows in ((40, 12), (80, 24), (160, 50), (40, 12)):
                ui.resize(cols, rows)
                ui.expect(b"pi-zero-tui")
                ui.expect(b"\x1b[?25h")
            for index in range(20):
                ui.resize(40 + 10 * index, 12 + 2 * index)
                ui._pump(0)
            ui.resize(80, 24)
            while ui._pump(0):
                pass

        with mock_http(slow, assistant("Resized follow-up.")) as (url, requests), self.direct(url) as ui:
            ui.expect(b"idle")
            ui.expect(b"\x1b[?25h")
            storm(ui)
            ui.send(b"First resize prompt.\r")
            try:
                deadline = time.monotonic() + TIMEOUT
                while not started.is_set() and time.monotonic() < deadline:
                    ui._pump(0.02)
                self.assertTrue(started.is_set(), "no request after idle resize storm")
                storm(ui)
                ui.expect(b"busy")
            finally:
                release.set()
            self.idle_output(ui, b"Resized while waiting.")
            ui.send(b"Second resize prompt.\r")
            ui.expect(b"Resized follow-up.")
            first, second = self.bodies(requests, 2)
            self.assertEqual(first["messages"][-1]["content"], "First resize prompt.")
            self.assertEqual(second["messages"][-1]["content"], "Second resize prompt.")


if __name__ == "__main__":
    # socket_cases imports TUI from this same file.
    sys.modules.setdefault("test_tui", sys.modules[__name__])
    from socket_cases import SocketTests

    unittest.main()
