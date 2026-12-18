"""Real PTY + AF_UNIX protocol and interaction tests, shared by test_tui.py."""
import contextlib
import json
import os
import platform
import re
import select
import socket
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from test_tui import TUI


UP, DOWN, RIGHT, LEFT = (b"\x1b[" + key for key in (b"A", b"B", b"C", b"D"))
HOME, END, DELETE = b"\x1b[H", b"\x1b[F", b"\x1b[3~"
PGUP, PGDN = b"\x1b[5~", b"\x1b[6~"
WHEEL_UP, WHEEL_DOWN = b"\x1b[<64;8;6M", b"\x1b[<65;8;6M"


def event(content=None, calls=None, *, ensure_ascii=False):
    # --json emits Chat Completions assistant message objects, not SSE envelopes
    # or tool result objects. The function arguments are themselves JSON text.
    message = {"role": "assistant", "content": content}
    if calls is not None:
        message["tool_calls"] = calls
    return json.dumps(message, ensure_ascii=ensure_ascii, separators=(",", ":")).encode("utf-8") + b"\n"


def read_event(path="notes.txt"):
    return event(calls=[{
        "id": "call_read",
        "type": "function",
        "function": {"name": "read", "arguments": json.dumps({"path": path})},
    }])


@unittest.skipUnless(hasattr(socket, "AF_UNIX"), "requires Unix sockets")
class SocketTests(unittest.TestCase):
    def setUp(self):
        # Use a short private path; Darwin sun_path holds only 104 bytes and its
        # default TMPDIR can already account for much of that limit.
        temp = tempfile.TemporaryDirectory(prefix="pzt-", dir="/tmp")
        self.addCleanup(temp.cleanup)
        self.cwd = temp.name
        self.path = os.path.join(self.cwd, "s")

    @contextlib.contextmanager
    def listener(self):
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
            server.settimeout(5)
            server.bind(self.path)
            try:
                server.listen(4)
                yield server
            finally:
                os.unlink(self.path)

    def start(self):
        tui = TUI("--socket", self.path, "--model", "socket-model", cwd=self.cwd)
        self._active_tui = tui
        self.addCleanup(tui.close)
        return tui

    def _pump_active(self, timeout=0.0):
        tui = getattr(self, "_active_tui", None)
        if tui is not None:
            tui._pump(timeout)

    @contextlib.contextmanager
    def request(self, server, expected):
        deadline = time.monotonic() + 5
        while True:
            r, _, _ = select.select([server], [], [], 0.02)
            if r:
                conn, _ = server.accept()
                break
            self._pump_active(0)
            if time.monotonic() >= deadline:
                raise TimeoutError("timed out waiting for daemon socket connection")
        with conn:
            conn.setblocking(False)
            received = bytearray()
            while True:
                r, _, _ = select.select([conn], [], [], 0.02)
                if r:
                    chunk = conn.recv(8192)
                    if not chunk:
                        break
                    received.extend(chunk)
                    self.assertLessEqual(len(received), len(expected) + 1)
                else:
                    self._pump_active(0)
                    if time.monotonic() >= deadline:
                        raise TimeoutError("timed out reading prompt from TUI")
            conn.setblocking(True)
            conn.settimeout(5)
            self.assertEqual(received, expected + b"\n")
            yield conn

    def exchange(self, tui, server, prompt, reply):
        tui.send(prompt + b"\r")
        with self.request(server, prompt) as conn:
            conn.sendall(reply)

    def redraw(self, tui, *tokens, pattern=None):
        """Wait for a full frame, not a token left over from a prior redraw."""
        deadline = time.monotonic() + 5
        while True:
            frame = tui.expect(b"\x1b[?25h", timeout=max(0, deadline - time.monotonic()))
            if all(token in frame for token in tokens) and (pattern is None or re.search(pattern, frame)):
                return frame
            if time.monotonic() >= deadline:
                self.fail(f"No frame containing {tokens!r} / {pattern!r}; last frame: {frame!r}")

    def quit(self, tui):
        tui.send(b"/quit\r")
        tui.expect(b"\x1b[?1049l")
        self.assertEqual(tui.proc.wait(timeout=5), 0)

    def assert_no_request(self, server):
        readable, _, _ = select.select([server], [], [], 0.15)
        self.assertFalse(readable, "local-only action opened a daemon connection")

    def test_plain_and_jsonl_on_successive_connections(self):
        with self.listener() as server:
            tui = self.start()
            header = self.redraw(tui, b"idle")
            self.assertIn(b"daemon", header)
            self.assertIn(b"socket-model", header)
            self.assertIn(b"turns:0", header)
            self.assertIn(b"tools:0", header)
            self.assertIn(b"scroll:0", header)
            self.assertRegex(header, rb"\b\d+ms\b")

            tui.send(b"first prompt\r")
            with self.request(server, b"first prompt") as conn:
                tui.expect(b"busy")
                # Check streaming, and flush the unterminated last line on EOF.
                conn.sendall(b"Plain streaming reply\n")
                tui.expect(b"Plain streaming reply")
                conn.sendall(b"Plain tail without newline")
            self.redraw(tui, b"Plain tail without newline", b"turns:1", b"idle")

            tui.send(b"second prompt\r")
            with self.request(server, b"second prompt") as conn:
                conn.sendall(read_event()[:19])
                conn.sendall(read_event()[19:])
                tui.expect(b"[read]")
                conn.sendall(event("Structured final answer"))
            self.redraw(tui, b"Structured final answer", b"turns:2", b"tools:1", b"idle")
            self.quit(tui)

    def test_offline_midtool_eof_and_restart(self):
        tui = self.start()
        tui.send(b"before daemon\r")
        self.redraw(tui, b"Error", b"idle")
        self.assertIsNone(tui.proc.poll())

        with self.listener() as server:
            tui.send(b"interrupted tool\r")
            with self.request(server, b"interrupted tool") as conn:
                conn.sendall(read_event())
                self.redraw(tui, b"[read]", b"busy")
                # EOF with tool calls but no final assistant response. The
                # earlier offline error remains on screen; require a new one.
            self.redraw(tui, b"[read]", b"idle", pattern=rb"(?s)Error.*Error")
        self.assertIsNone(tui.proc.poll())

        with self.listener() as server:
            self.exchange(tui, server, b"after restart", b"New listener recovered\n")
            self.redraw(tui, b"New listener recovered", b"idle")
            self.quit(tui)

    def test_cancel_slow_turn_and_send_another(self):
        with self.listener() as server:
            tui = self.start()
            tui.send(b"slow prompt\r")
            with self.request(server, b"slow prompt") as conn:
                tui.expect(b"busy")
                tui.send(b"\x03")
                tui.expect(b"Cancelled")
                # We already saw write-side EOF: only a server write can tell
                # whether the client closed the remaining read half as well.
                with self.assertRaises((BrokenPipeError, ConnectionResetError)):
                    conn.sendall(b"A reply from a cancelled request\n")
            self.exchange(tui, server, b"fresh prompt", b"Responsive after cancellation\n")
            self.redraw(tui, b"Responsive after cancellation", b"idle")
            self.quit(tui)

    def test_resize_while_idle_and_busy(self):
        sizes = [(40, 12), (80, 24), (160, 50), (240, 60), (40, 12)]
        with self.listener() as server:
            tui = self.start()
            self.redraw(tui, b"idle")
            for cols, rows in sizes:
                tui.resize(cols, rows)
                cursor = f"\x1b[{rows};3H\x1b[?25h".encode()
                self.redraw(tui, b"pi-zero-tui", cursor)
            for _ in range(4):
                for cols, rows in sizes:
                    tui.resize(cols, rows)
            tui.resize(81, 25)
            self.redraw(tui, b"idle", b"\x1b[25;3H\x1b[?25h")
            tui.send(b"resize in flight\r")
            with self.request(server, b"resize in flight") as conn:
                self.redraw(tui, b"resize in flight")
                for cols, rows in reversed(sizes[:-1]):
                    tui.resize(cols, rows)
                    cursor = f"\x1b[{rows};3H\x1b[?25h".encode()
                    tokens = [b"pi-zero-tui", cursor, b"resize in flight"]
                    if cols >= 80:
                        tokens.append(b"busy")
                    self.redraw(tui, *tokens)
                for _ in range(4):
                    for cols, rows in sizes:
                        tui.resize(cols, rows)
                # Return to a width where the full status fits before EOF.
                tui.resize(82, 26)
                self.redraw(tui, b"busy", b"\x1b[26;3H\x1b[?25h")
                conn.sendall(b"Reply survived resize\n")
            self.redraw(tui, b"Reply survived resize", b"idle")
            self.exchange(tui, server, b"after resize", b"Input survived resize\n")
            self.redraw(tui, b"Input survived resize", b"idle")
            self.quit(tui)

    def test_terminal_escape_injection_and_unicode(self):
        # Ordinary cursor hiding / clearing is allowed for the TUI itself;
        # the sentinels detect those sequences specifically in backend output.
        payload = ("\x1b]0;PWNED\x07\x1b[2JCSIend\x1b[?25lHIDEend"
                   "\x1b[99;99H\x1bPtest-dcs\x1b\\\x01\x7f\u009b31m")
        forbidden = (b"\x1b]0;PWNED", b"\x07", b"\x1b[2JCSIend", b"\x1b[?25lHIDEend",
                     b"\x1b[99;99H", b"\x1bPtest-dcs", b"\x1b\\", b"\x00", b"\x01",
                     b"\x7f", b"\xc2\x9b", b"\x9b77m")
        with self.listener() as server:
            tui = self.start()
            # Plain bytes, then JSON-escaped controls (including UTF-16
            # surrogate pairs from ensure_ascii) and tool-call arguments.
            text = "模型 café 🐙"
            plain = payload.encode() + b"\x9b77m\n" + text.encode() + b"\n"
            self.exchange(tui, server, b"plain sanitizer", plain)
            output = self.redraw(tui, text.encode(), b"idle")
            tui.send(b"json sanitizer\r")
            with self.request(server, b"json sanitizer") as conn:
                conn.sendall(read_event(payload))
                self.redraw(tui, b"[read]", b"busy")
                conn.sendall(event(payload + "\x00\n漢字 🐱 safe-json", ensure_ascii=True))
            output += self.redraw(tui, "漢字 🐱 safe-json".encode(), b"[read]", b"idle")
            for token in forbidden:
                with self.subTest(token=token):
                    self.assertNotIn(token, output)
            self.quit(tui)

    def test_line_editor_and_large_bracketed_paste(self):
        with self.listener() as server:
            tui = self.start()
            tui.send(b"\r")
            self.assert_no_request(server)
            edits = [
                (b"ac" + LEFT + b"b" + RIGHT + b"d", b"abcd"),
                (b"Xabc" + HOME + DELETE + END + b"Z", b"abcZ"),
                (b"middle\x01pre-\x05-post", b"pre-middle-post"),
                (b"wrong-right" + LEFT * 6 + b"\x15", b"-right"),
                (b"keepDROP" + LEFT * 4 + b"\x0b", b"keep"),
                (b"one two three\x17X\x7f!", b"one two !"),
                (UP + LEFT + b"X", b"one two X!"),
                (UP + UP + DOWN, b"one two X!"),
            ]
            for index, (keys, expected) in enumerate(edits):
                with self.subTest(keys=keys):
                    marker = ("Editor reply %d" % index).encode()
                    tui.send(keys + b"\r")
                    with self.request(server, expected) as conn:
                        conn.sendall(marker + b"\n")
                    self.redraw(tui, marker, b"idle")
            # Up then Down returns to the new-entry slot, not another turn.
            tui.send(UP + DOWN + b"\r")
            self.assert_no_request(server)
            prompt = b"paste:" + b"0123456789" * 541 + " 中文 🐙 :end".encode()
            tui.send(b"\x1b[200~" + prompt + b"\x1b[201~")
            self.assert_no_request(server)
            tui.send(b"\r")
            with self.request(server, prompt) as conn:
                conn.sendall(b"Long prompt intact\n")
            self.redraw(tui, b"Long prompt intact", b"idle")
            self.quit(tui)

    def test_local_commands_and_retroactive_raw_toggle(self):
        with self.listener() as server:
            tui = self.start()
            tui.send(b"/help\r")
            tui.expect(b"/quit")
            tui.send(b"/status\r")
            tui.expect(b"Status")
            self.assert_no_request(server)
            self.exchange(tui, server, b"old prompt", event("Old structured reply"))
            formatted = self.redraw(tui, b"Old structured reply", b"idle")
            self.assertNotIn(b'{"role":', formatted)
            tui.send(b"/raw\r")
            self.redraw(tui, b'{"role":', b"Old structured reply")
            tui.send(b"/raw\r")
            formatted = self.redraw(tui, b"Old structured reply", b"idle\x1b")
            self.assertNotIn(b'{"role":', formatted)
            tui.send(b"/clear\r")
            self.assertNotIn(b"Old structured reply", self.redraw(tui, b"Cleared"))
            self.assert_no_request(server)
            self.exchange(tui, server, b"post clear", b"New transcript\n")
            self.assertNotIn(b"Old structured reply", self.redraw(tui, b"New transcript", b"idle"))
            self.quit(tui)

    def test_scrollback_page_control_mouse_and_new_prompt(self):
        with self.listener() as server:
            tui = self.start()
            tui.resize(80, 24)
            transcript = b"".join(("history-line-%03d\n" % i).encode() for i in range(120))
            self.exchange(tui, server, b"fill scrollback", transcript)
            bottom = self.redraw(tui, b"history-line-119", b"scroll:0", b"idle")
            line_pattern = rb"history-line-(\d{3})"
            baseline = re.findall(line_pattern, bottom)
            self.assertGreater(len(baseline), 1)
            for up, down in [(PGUP, PGDN), (b"\x02", b"\x06"), (WHEEL_UP, WHEEL_DOWN)]:
                with self.subTest(up=up):
                    tui.send(up)
                    frame = self.redraw(tui, pattern=rb"scroll:[1-9]\d*")
                    lines = re.findall(line_pattern, frame)
                    self.assertTrue(lines)
                    self.assertLess(lines[0], baseline[0])
                    self.assertNotIn(b"119", lines)
                    tui.send(down)
                    frame = self.redraw(tui, b"scroll:0", b"history-line-119")
                    self.assertEqual(re.findall(line_pattern, frame), baseline)
            tui.send(PGUP)
            self.redraw(tui, pattern=rb"scroll:[1-9]\d*")
            tui.send(b"return to bottom\r")
            with self.request(server, b"return to bottom") as conn:
                self.redraw(tui, b"scroll:0", b"busy", b"history-line-119")
                conn.sendall(b"Newest bottom reply\n")
            self.redraw(tui, b"Newest bottom reply", b"idle")
            self.quit(tui)

    def test_live_inetd_socket_with_real_pi_zero(self):
        # Mirror the upstream launchd/inetd variant on Linux, without launchd:
        # pass the accepted stream directly as the CLI's stdin and stdout.
        from test_tui import PI_BIN, assistant, clean_env, mock_http
        with self.listener() as server, mock_http(assistant("Inetd plain answer"),
                assistant("Inetd JSON answer")) as (url, requests):
            tui = self.start()
            for mode in ("plain", "JSON"):
                prompt = "inetd " + mode
                tui.send(prompt.encode() + b"\r")
                conn, _ = server.accept()
                with conn:
                    cmd = [PI_BIN, "-p", "--api-url", url]
                    if mode == "JSON":
                        cmd.append("--json")
                    result = subprocess.run(cmd, cwd=self.cwd, stdin=conn, stdout=conn,
                                            stderr=subprocess.PIPE, env=clean_env(self.cwd), timeout=5)
                    self.assertEqual(result.returncode, 0, result.stderr)
                frame = self.redraw(tui, ("Inetd " + mode + " answer").encode(), b"idle")
                self.assertNotIn(b'"role"', frame)
                self.assertEqual(requests[-1][1]["messages"][-1]["content"].rstrip("\n"), prompt)
            self.quit(tui)

    def test_empty_and_truncated_reply_then_reconnect(self):
        with self.listener() as server:
            tui = self.start()
            for reply in (b"", b'{"role":"assistant","content":"broken'):
                tui.send(b"/clear\r")
                self.redraw(tui, b"Cleared")
                self.exchange(tui, server, b"incomplete", reply)
                self.redraw(tui, b"Error", b"idle")
            self.exchange(tui, server, b"retry", event("Retry succeeded"))
            self.redraw(tui, b"Retry succeeded", b"idle")
            self.quit(tui)

    def test_unicode_editor_ctrl_c_draft_and_paste_newlines(self):
        with self.listener() as server:
            tui = self.start()
            tui.send(b"discard me\x03" + "語🐱".encode() + LEFT + b"x" + RIGHT + b"\x7f\r")
            with self.request(server, "語x".encode()) as conn:
                conn.sendall(b"Unicode edit done\n")
            self.redraw(tui, b"Unicode edit done", b"idle")
            tui.send(b"draft" + LEFT + UP + DOWN + b"!\x05\x1b[200~one\ntwo\x1b[201~\r")
            with self.request(server, b"draf!tone two") as conn:
                conn.sendall(b"Draft restored\n")
            self.redraw(tui, b"Draft restored", b"idle")
            self.quit(tui)

    def test_input_limit_rejects_overflow_then_recovers(self):
        with self.listener() as server:
            tui = self.start()
            tui.send(b"\x1b[200~" + b"x" * 65536 + b"\x1b[201~\r")
            self.redraw(tui, b"exceeds 65535", b"idle")
            self.assert_no_request(server)
            tui.send(b"\x15")
            self.exchange(tui, server, b"short", b"short response\n")
            self.redraw(tui, b"short response", b"idle")
            self.quit(tui)

    @unittest.skipUnless(platform.system() == "Darwin" and platform.machine() == "arm64",
                         "native daemon requires Apple Silicon macOS")
    def test_native_macos_daemon(self):
        from test_tui import PI_BIN, assistant, clean_env, mock_http
        binary = os.environ.get("PI_ZERO_NATIVE_DAEMON", PI_BIN)

        replies = [assistant("Native reply: " + prompt) for prompt in ("native first", "native second")]
        with mock_http(*replies) as (url, requests), subprocess.Popen([
            os.path.abspath(binary), "--daemon", "--json", "--socket", self.path,
            "--api-url", url, "--model", "socket-model",
        ], cwd=self.cwd, env=clean_env(self.cwd), stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as daemon:
            try:
                deadline = time.monotonic() + 5
                while not Path(self.path).is_socket():
                    self.assertIsNone(daemon.poll(), "pi-zero daemon exited before bind")
                    self.assertLess(time.monotonic(), deadline, "daemon did not bind")
                    time.sleep(0.02)
                tui = self.start()
                for prompt in (b"native first", b"native second"):
                    tui.send(prompt + b"\r")
                    self.redraw(tui, b"Native reply: " + prompt, b"idle")
                self.assertEqual([body["messages"][-1]["content"] for _, body, _auth in requests],
                                 ["native first", "native second"])
                self.quit(tui)
            finally:
                if daemon.poll() is None:
                    daemon.terminate()
                    try:
                        daemon.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        daemon.kill()
                        daemon.wait(timeout=5)
