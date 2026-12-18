#!/usr/bin/env python3
"""Local CLI integration tests. Run `python3 tests/test_integration.py` or `python3 tests/test_integration.py bench`."""

import contextlib
import http.server
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest


import platform
_default_bin = "pi-zero-darwin-arm64" if (platform.system() == "Darwin" and platform.machine() == "arm64") else "pi-zero"
BIN = Path(os.environ.get("PI_ZERO_BIN", str(Path(__file__).resolve().parent.parent / "bin" / _default_bin)))
ENDPOINT = "/mock/v1/chat/completions"
TIMEOUT = 15


def assistant(content=None, calls=()):
    message = {"role": "assistant", "content": content}
    if calls:
        message["tool_calls"] = list(calls)
    return message


def call(call_id, name, **arguments):
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments)},
    }


def completion(message):
    return {
        "id": "chatcmpl-local",
        "object": "chat.completion",
        "created": 0,
        "model": "mock-model",
        "choices": [{
            "index": 0,
            "message": message,
            "finish_reason": "tool_calls" if message.get("tool_calls") else "stop",
        }],
    }


@contextlib.contextmanager
def mock_server(*responses, expect_auth=None):
    """Yield (full endpoint URL, requests). Responses can be messages or (status, bytes)."""
    requests = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(5)
            super().setup()

        def do_POST(self):
            try:
                if expect_auth is not None:
                    expected = 'Bearer local-test' if expect_auth else None
                    if self.headers.get('Authorization') != expected:
                        raise ValueError('wrong authorization scope')
                size = int(self.headers["Content-Length"])
                if not 0 < size <= 1024 * 1024:
                    raise ValueError(f"unexpected Content-Length: {size}")
                body = json.loads(self.rfile.read(size))
            except (TypeError, ValueError, OSError) as exc:
                requests.append((self.path, self.headers.get_content_type(), exc))
                self.reply(400, b'{"error":{"message":"invalid request"}}')
                return
            index = len(requests)
            requests.append((self.path, self.headers.get_content_type(), body))
            if self.path != ENDPOINT or index >= len(responses):
                self.reply(404, b'{"error":{"message":"unexpected request"}}')
                return
            response = responses[index]
            if isinstance(response, tuple):
                self.reply(*response)
            else:
                self.reply(200, json.dumps(completion(response), ensure_ascii=True).encode())

        def reply(self, status, data):
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Connection", "close")
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, *args):
            pass

    with http.server.HTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}{ENDPOINT}", requests
        finally:
            server.shutdown()
            worker.join()


def invoke(cwd, *args, stdin=""):
    # Do not depend on user config, proxies, or real API credentials.
    env = {"PATH": os.defpath, "HOME": str(cwd), "LC_ALL": "C", "OPENAI_API_KEY": "local-test"}
    return subprocess.run(
        [str(BIN), *args], cwd=cwd, env=env, input=stdin,
        capture_output=True, text=True, encoding="utf-8", timeout=TIMEOUT,
    )


class Integration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="pi-zero-test-")
        self.addCleanup(tmp.cleanup)
        self.cwd = Path(tmp.name)

    def run_cli(self, *args, stdin=""):
        return invoke(self.cwd, *args, stdin=stdin)

    def success(self, result):
        self.assertEqual(result.returncode, 0, f"stdout: {result.stdout!r}\nstderr: {result.stderr!r}")

    def request_bodies(self, requests, count):
        self.assertEqual(len(requests), count, requests)
        bodies = []
        for path, content_type, body in requests:
            self.assertEqual(path, ENDPOINT)
            self.assertEqual(content_type, "application/json")
            self.assertIsInstance(body, dict)
            self.assertFalse(body.get("stream", False))
            self.assertIsInstance(body.get("messages"), list)
            bodies.append(body)
        return bodies

    def roles(self, body):
        return [message["role"] for message in body["messages"]]

    def tool_results(self, body, *expected_calls):
        """Assert that the latest assistant call batch and all its results reached the API."""
        messages = body["messages"]
        size = len(expected_calls)
        batch = messages[-size - 1]
        self.assertEqual(batch["role"], "assistant")
        actual_calls = batch["tool_calls"]
        self.assertEqual(len(actual_calls), size)
        for actual, expected in zip(actual_calls, expected_calls):
            self.assertEqual(actual["id"], expected["id"])
            self.assertEqual(actual["type"], "function")
            self.assertEqual(actual["function"]["name"], expected["function"]["name"])
            self.assertEqual(json.loads(actual["function"]["arguments"]),
                             json.loads(expected["function"]["arguments"]))
        results = messages[-size:]
        self.assertEqual([m["role"] for m in results], ["tool"] * size)
        self.assertEqual([m["tool_call_id"] for m in results], [c["id"] for c in expected_calls])
        self.assertTrue(all(isinstance(m["content"], str) for m in results), results)
        return [m["content"] for m in results]

    def json_messages(self, result):
        self.success(result)
        messages = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertTrue(messages, result.stdout)
        self.assertTrue(all(m.get("role") == "assistant" for m in messages), messages)
        return messages

    def test_help_and_version(self):
        help_result = self.run_cli("--help")
        self.success(help_result)
        for flag in ("--print", "--model", "--api-url", "--system", "--max-turns", "--json", "--version", "--help"):
            self.assertIn(flag, help_result.stdout)
        version = self.run_cli("--version")
        self.success(version)
        self.assertEqual(len(version.stdout.strip().splitlines()), 1)
        self.assertRegex(version.stdout, r"\d+\.\d+\.\d+")

    def test_print_model_system_and_escaped_json(self):
        system = 'System with a "quote", a backslash \\ and a newline\nnext line'
        prompt = 'Check "quotes", slash \\, tab\t and snowman ☃'
        answer = 'Answer "quoted" \\ folder\twith snowman ☃ and rocket 🚀\non two lines'
        with mock_server(assistant(answer)) as (url, requests):
            result = self.run_cli("--api-url", url, "--model", "mock/model-v2", "--system", system, "-p", prompt)
        self.success(result)
        self.assertEqual(result.stdout, answer + "\n")
        body, = self.request_bodies(requests, 1)
        self.assertEqual(body["model"], "mock/model-v2")
        self.assertEqual(self.roles(body), ["system", "user"])
        self.assertEqual(body["messages"][0]["content"], system)
        self.assertEqual(body["messages"][1]["content"], prompt)
        tools = {item["function"]["name"]: item["function"]["parameters"] for item in body["tools"]
                 if item["type"] == "function"}
        self.assertEqual(set(tools), {"read", "write", "edit", "bash"})
        for name, properties in {"read": {"path", "offset", "limit"}, "write": {"path", "content"},
                                 "edit": {"path", "edits"}, "bash": {"command"}}.items():
            self.assertEqual(tools[name]["type"], "object")
            self.assertLessEqual(properties, set(tools[name]["properties"]))
        edits = tools["edit"]["properties"]["edits"]
        self.assertEqual(edits["type"], "array")
        self.assertLessEqual({"oldText", "newText"}, set(edits["items"]["properties"]))

    def test_print_jsonl(self):
        answer = 'line 1: "quoted"\nline 2: \\ end'
        with mock_server(assistant(answer)) as (url, requests):
            result = self.run_cli("--print", "--json", "--api-url", url, "hello")
        messages = self.json_messages(result)
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0]["content"], answer)
        body, = self.request_bodies(requests, 1)
        self.assertEqual(body["messages"][-1]["content"], "hello")

    def test_repl_retains_history_and_exits_at_eof(self):
        with mock_server(assistant("first reply"), assistant("second reply")) as (url, requests):
            result = self.run_cli("--api-url", url, stdin="first prompt\nsecond prompt\n")
        self.success(result)
        self.assertIn("first reply", result.stdout)
        self.assertIn("second reply", result.stdout)
        self.assertLess(result.stdout.index("first reply"), result.stdout.index("second reply"))
        first, second = self.request_bodies(requests, 2)
        self.assertEqual(self.roles(first), ["system", "user"])
        self.assertEqual(self.roles(second), ["system", "user", "assistant", "user"])
        self.assertEqual([m["content"] for m in second["messages"][1:]],
                         ["first prompt", "first reply", "second prompt"])

    def test_multi_call_multi_turn_all_tools(self):
        path = 'notes "draft".txt'
        original = 'line one\nold "value"\nline three\nline four\n'
        updated = 'line one\nnew \\ value\nline three\nline four\n'
        write = call("call-write", "write", path=path, content=original)
        read = call("call-read", "read", path=path, offset=2, limit=2)
        edit = call("call-edit", "edit", path=path, edits=[{"oldText": 'old "value"', "newText": "new \\ value"}])
        bash = call("call-bash", "bash", command="printf 'bash completed\\n'; cat 'notes \"draft\".txt'")
        with mock_server(assistant(calls=[write, read]), assistant(calls=[edit, bash]),
                         assistant("All tools complete.")) as (url, requests):
            result = self.run_cli("--print", "--json", "--api-url", url, "Write, read, edit, and inspect the notes.")
        messages = self.json_messages(result)
        self.assertEqual(messages[-1]["content"], "All tools complete.")
        first, second, third = self.request_bodies(requests, 3)
        self.assertEqual(self.roles(first), ["system", "user"])
        self.assertEqual(second["messages"][:2], first["messages"])
        self.assertEqual(third["messages"][:5], second["messages"])
        _, range_text = self.tool_results(second, write, read)
        self.assertIn('old "value"\nline three', range_text)
        self.assertNotIn("line one", range_text)
        self.assertNotIn("line four", range_text)
        _, shell_text = self.tool_results(third, edit, bash)
        self.assertIn("bash completed\n" + updated, shell_text)
        self.assertEqual((self.cwd / path).read_bytes(), updated.encode())

    def test_tool_failures_are_reported_and_loop_continues(self):
        path = self.cwd / "example.txt"
        original = b"repeat\nrepeat\nkeep\n"
        path.write_bytes(original)
        missing = call("call-missing", "read", path="missing.txt")
        no_match = call("call-no-match", "edit", path=path.name,
                        edits=[{"oldText": "absent", "newText": "oops"}])
        ambiguous = call("call-ambiguous", "edit", path=path.name,
                         edits=[{"oldText": "repeat", "newText": "oops"}])
        bad_args = call("call-bad-args", "write", path="must-not-be-created.txt")
        unknown = call("call-unknown", "not_a_tool")
        bash = call("call-exit", "bash", command="printf 'stderr marker\\n' >&2; exit 7")
        calls = [missing, no_match, ambiguous, bad_args, unknown, bash]
        with mock_server(assistant(calls=calls), assistant("Recovered.")) as (url, requests):
            result = self.run_cli("-p", "--api-url", url, "Try failing tools.")
        self.success(result)
        self.assertIn("Recovered.", result.stdout)
        _, second = self.request_bodies(requests, 2)
        errors = self.tool_results(second, *calls)
        for error in errors[:-1]:
            self.assertRegex(error.lower(), r"error|missing|invalid|unknown|not found|more than once")
        self.assertIn("stderr marker", errors[-1])
        self.assertEqual(path.read_bytes(), original)
        self.assertFalse((self.cwd / "must-not-be-created.txt").exists())

    def test_empty_write_and_bounded_read(self):
        (self.cwd / "big.txt").write_bytes(b"head\n" + b"x" * 60000 + b"\ntail marker\n")
        path = "nested/empty.txt"
        write = call("call-empty", "write", path=path, content="")
        read_empty = call("call-empty-read", "read", path=path)
        read_big = call("call-big-read", "read", path="big.txt")
        calls = [write, read_empty, read_big]
        with mock_server(assistant(calls=calls), assistant("Checked boundaries.")) as (url, requests):
            result = self.run_cli("-p", "--api-url", url, "Create an empty file and check the reads.")
        self.success(result)
        _, second = self.request_bodies(requests, 2)
        _, empty, large = self.tool_results(second, *calls)
        self.assertEqual((self.cwd / path).read_bytes(), b"")
        self.assertEqual(empty, "")
        self.assertTrue(large.startswith("head\n"), large[:100])
        self.assertIn("truncated", large.lower()[-100:])
        self.assertNotIn("tail marker", large)

    def test_max_turns_bounds_requests(self):
        cmd = call("call-loop", "bash", command="printf 'still working'")
        with mock_server(assistant(calls=[cmd]), assistant("must not be requested")) as (url, requests):
            result = self.run_cli("-p", "--max-turns", "1", "--api-url", url, "Keep working.")
        self.assertGreaterEqual(result.returncode, 0, result)
        self.request_bodies(requests, 1)
        self.assertNotIn("must not be requested", result.stdout)

    def test_bad_cli_arguments(self):
        for args in [("--no-such-pi-zero-option",), ("--model",), ("--api-url",),
                     ("--system",), ("--max-turns",)]:
            with self.subTest(args=args):
                with mock_server() as (url, requests):
                    result = self.run_cli("--api-url", url, *args)
                self.assertGreater(result.returncode, 0, result)
                self.assertTrue((result.stdout + result.stderr).strip(), result)
                self.assertEqual(requests, [])

    def test_bad_api_responses(self):
        for reply in [(500, b'{"error":{"message":"mock failure"}}'),
                      (200, b'not JSON'), (200, b'{"choices":[]}')]:
            with self.subTest(reply=reply):
                with mock_server(reply) as (url, requests):
                    result = self.run_cli("-p", "--api-url", url, "Fail cleanly.")
                self.request_bodies(requests, 1)
                self.assertGreater(result.returncode, 0, result)
                self.assertTrue((result.stderr + result.stdout).strip(), result)

    def test_curl_adapter_and_auth_scope(self):
        for match in (True, False):
            with mock_server(assistant('adapter answer'), expect_auth=match) as (url, requests):
                env = {'OPENAI_BASE_URL': url if match else url + '/other',
                       'OPENAI_API_KEY': 'local-test', 'PATH': os.defpath}
                result = subprocess.run([BIN, '-p', '--api-url', url, 'adapter'], cwd=self.cwd,
                                        env=env, timeout=TIMEOUT, capture_output=True, text=True)
            self.success(result)
            self.request_bodies(requests, 1)
            self.assertEqual(result.stdout, 'adapter answer\n')

    def test_stdin_print_and_invalid_options(self):
        with mock_server(assistant('stdin')) as (url, requests):
            result = self.run_cli('-p', '--api-url', url, stdin='abc\nxyz')
        self.success(result)
        self.assertEqual(requests[0][2]['messages'][-1]['content'], 'abc\nxyz')
        for value in ('0', '-1', '123x', '2147483648'):
            self.assertGreater(self.run_cli('--max-turns', value).returncode, 0)
        for bad in ('', 'ab\0cd', 'x'*65536):
            self.assertGreater(self.run_cli('-p', stdin=bad).returncode, 0)

    def test_pretty_json_and_raw_utf8(self):
        answer = 'café 🌱\nsecond line'
        data = json.dumps(completion(assistant(answer)), ensure_ascii=False, indent=2).encode()
        with mock_server((200, data)) as (url, requests):
            result = self.run_cli('-p', '--json', '--api-url', url, 'hi')
        self.assertEqual(self.json_messages(result), [assistant(answer)])

    def test_reject_invalid_json_and_roles(self):
        invalid = [b'['*65 + b']'*65, b'{"x":1,}', b'{"choices":["\\ud800"]}',
                   b'"\xff"', json.dumps(completion(assistant('hello'))).encode()+b' false',
                   json.dumps(completion(dict(role='user',content='bad'))).encode()]
        for data in invalid:
            with mock_server((200, data)) as (url, requests):
                result = self.run_cli('-p', '--api-url', url, 'hi')
            self.assertGreater(result.returncode, 0, data)

    def test_bounded_file_and_edit_edges(self):
        large = self.cwd / 'large'
        with large.open('wb') as f:
            f.write(b'begin\n')
            f.seek(16*1024*1024)
            f.write(b'\nend\n')
        (self.cwd / 'small').write_text('aaa xyz')
        batch = [call('large','edit',path='large',oldText='begin',newText='other'),
                 call('range','read',path='large',offset=3,limit=1),
                 call('overlap','edit',path='small',oldText='aa',newText='a'),
                 call('remove','edit',path='small',oldText=' xyz',newText=''),
                 call('invalid','write',path='invalid\0tail',content='no')]
        with mock_server(assistant(calls=batch),assistant('done')) as (url,requests):
            result=self.run_cli('-p','--api-url',url,'test')
        self.success(result)
        errors=self.tool_results(requests[1][2],*batch)
        self.assertIn('1 MiB',errors[0]); self.assertEqual(errors[1],'end\n')
        self.assertIn('more than once',errors[2]); self.assertIn('Error',errors[4])
        self.assertFalse((self.cwd / 'invalid').exists())
        self.assertEqual((self.cwd / 'small').read_text(),'aaa')
        self.assertEqual(large.stat().st_size,16*1024*1024+5)

    def test_shell_timeout_truncation_and_nonzero(self):
        batch = [call('timeout','bash',command='sleep 4',timeout=1),
                 call('long','bash',command="printf '%080000d' 1"),
                 call('exit','bash',command='exit 8')]
        with mock_server(assistant(calls=batch),assistant('done')) as (url,requests):
            result=self.run_cli('-p','--api-url',url,'test')
        self.success(result)
        timeout,large,failed=self.tool_results(requests[1][2],*batch)
        self.assertIn('timed out', timeout)
        self.assertIn('truncated', large[-100:]); self.assertLess(len(large),51300)
        self.assertIn('failed',failed)

    def run_read_edit_session(self):
        """Benchmark workload: three HTTP requests and two tools in one CLI process."""
        path = self.cwd / "bench.txt"
        path.write_bytes(b"before\n")
        read = call("bench-read", "read", path=path.name)
        edit = call("bench-edit", "edit", path=path.name, edits=[{"oldText": "before", "newText": "after"}])
        with mock_server(assistant(calls=[read]), assistant(calls=[edit]),
                         assistant("Done.")) as (url, requests):
            start = time.perf_counter()
            result = self.run_cli("-p", "--api-url", url, "Read bench.txt, then replace before with after.")
            elapsed = time.perf_counter() - start
        self.success(result)
        self.assertIn("Done.", result.stdout)
        _, second, third = self.request_bodies(requests, 3)
        read_result, = self.tool_results(second, read)
        self.assertIn("before", read_result)
        self.tool_results(third, edit)
        self.assertEqual(path.read_bytes(), b"after\n")
        return elapsed

    def test_read_edit_session(self):
        self.run_read_edit_session()

    def bench(self):
        elapsed = self.run_read_edit_session()
        print(f"read/edit session: {elapsed * 1000:.2f} ms; use benchmark.py for /proc VmHWM")


if __name__ == "__main__":
    if sys.argv[1:] == ["bench"]:
        suite = unittest.TestSuite([Integration("bench")])
        sys.exit(not unittest.TextTestRunner().run(suite).wasSuccessful())
    unittest.main()
