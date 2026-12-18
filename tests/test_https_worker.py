#!/usr/bin/env python3
"""Local protocol and TLS reuse smoke test for the optional libcurl helper."""
import contextlib
import http.server
import os
import sys
import json
from pathlib import Path
import shlex
import shutil
import socket
import ssl
import struct
import subprocess
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
WORD = struct.Struct('<I')
SIZES = struct.Struct('<III')


class HTTPSWorker(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cc = shlex.split(os.environ.get('CC', 'cc'))
        if not cc or not shutil.which(cc[0]) or not shutil.which('openssl'):
            raise unittest.SkipTest('C compiler and openssl required')
        temp = tempfile.TemporaryDirectory(prefix='pi-https-test-')
        cls.addClassCleanup(temp.cleanup)
        root = Path(temp.name)
        cls.cert = root / 'cert.pem'
        cls.key = root / 'key.pem'
        cls.worker = root / 'pi-zero-https'
        conf = root / 'openssl.cnf'
        conf.write_text('[req]\nprompt = no\ndistinguished_name = name\nx509_extensions = cert\n'
                        '[name]\nCN = 127.0.0.1\n[cert]\nsubjectAltName = IP:127.0.0.1\n'
                        'basicConstraints = critical,CA:TRUE\n')
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes',
                        '-keyout', cls.key, '-out', cls.cert, '-config', conf, '-days', '1'],
                       check=True, capture_output=True)
        probe = root / 'curl-check.c'
        probe.write_text('#include <curl/curl.h>\nint main(void) {return !curl_easy_init();}\n')
        if subprocess.run([*cc, probe, '-lcurl', '-o', root / 'curl-check'],
                          capture_output=True).returncode:
            raise unittest.SkipTest('libcurl development files required')
        subprocess.run([*cc, '-std=c11', '-Wall', '-Wextra', '-O2',
                        '-DPI_HTTPS_IDLE_MS=1000', f'-DPI_HTTPS_TEST_CA_FILE="{cls.cert}"',
                        ROOT / 'src/darwin-arm64/https_worker.c', '-lcurl', '-o', cls.worker],
                       check=True)

    @contextlib.contextmanager
    def launched(self):
        parent, child = socket.socketpair()
        with parent, child:
            parent.settimeout(5)
            with subprocess.Popen([self.worker], stdin=child.fileno(), env={}) as proc:
                child.close()
                try:
                    self.assertEqual(self.word(parent), 1)
                    yield parent, proc
                finally:
                    parent.close()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
                        raise

    @staticmethod
    def read(sock, n):
        buf = bytearray()
        while len(buf) < n:
            chunk = sock.recv(n - len(buf))
            if not chunk:
                raise EOFError('worker closed a partial frame')
            buf.extend(chunk)
        return bytes(buf)

    def word(self, sock):
        return WORD.unpack(self.read(sock, 4))[0]

    def post(self, sock, url, key=b'', body=b'{"test":true}'):
        sock.sendall(SIZES.pack(len(url), len(body), len(key)))
        self.assertEqual(self.word(sock), 2)
        sock.sendall(url + key + body)
        return self.read(sock, self.word(sock))

    @contextlib.contextmanager
    def server(self):
        seen = []

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def handle(self):
                try:
                    super().handle()
                except (BrokenPipeError, ConnectionResetError):
                    pass  # Deliberate 2 MiB cap abort.

            def do_POST(self):
                body = self.rfile.read(int(self.headers['Content-Length']))
                seen.append((self.client_address, self.path, self.headers.get('Authorization'), body))
                redirect = self.path == '/redirect'
                bad = self.path == '/bad'
                payload = b'OK' if not bad else b'x' * (2 * 1024 * 1024 + 1)
                if self.path.startswith('/v1'):
                    payload = json.dumps({'choices': [{'message': {
                        'role': 'assistant', 'content': 'served'}}]}).encode()
                self.send_response(302 if redirect else 200)
                if redirect:
                    self.send_header('Location', '/unexpected')
                self.send_header('Content-Length', str(len(payload)))
                self.end_headers()
                try:
                    self.wfile.write(payload)
                except (OSError, ssl.SSLError):
                    pass  # The response cap may abort this connection.

            def log_message(self, *args):
                pass

        with http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
            tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            tls.load_cert_chain(self.cert, self.key)
            server.socket = tls.wrap_socket(server.socket, server_side=True)
            thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.02})
            thread.start()
            try:
                yield f'https://127.0.0.1:{server.server_port}'.encode(), seen
            finally:
                server.shutdown()
                thread.join()

    def test_tls_reuse_auth_reset_redirect_and_cap(self):
        with self.server() as (origin, seen), self.launched() as (sock, _):
            self.assertEqual(self.post(sock, origin + b'/one', b'test-only'), b'OK')
            self.assertEqual(self.post(sock, origin + b'/two'), b'OK')
            self.assertEqual(self.post(sock, origin + b'/redirect'), b'')
            self.assertEqual(self.post(sock, origin + b'/bad'), b'')
            self.assertEqual(self.post(sock, origin.replace(b'127.0.0.1', b'localhost') + b'/mismatch'), b'')
            self.assertEqual([row[1] for row in seen], ['/one', '/two', '/redirect', '/bad'])
            self.assertEqual(seen[0][0], seen[1][0])
            self.assertEqual([row[2] for row in seen], ['Bearer test-only', None, None, None])
            self.assertTrue(all(row[3] == b'{"test":true}' for row in seen))

    def test_arm64_guest_to_tls(self):
        # Relocate only the fixed worker path in a private unsigned *copy*;
        # never install test trust material or modify the release binary.
        image = (ROOT / 'bin/pi-zero-darwin-arm64').read_bytes()
        if struct.unpack_from('<I', image, 16)[0] != 12:
            self.skipTest('fixture relocation requires the unsigned zero pack image')
        with tempfile.TemporaryDirectory(dir='/tmp') as td, self.server() as (origin, seen):
            worker = Path(td) / 'worker'
            worker.symlink_to(self.worker)
            original = b'/usr/local/libexec/pi-zero-https'
            self.assertEqual(image.count(original), 1)
            test_bin = Path(td) / 'guest'
            test_bin.write_bytes(image.replace(original, bytes(worker).ljust(len(original), b'\0')))
            for path in ['/v1/chat', '/v10/chat']:
                env = {'PATH': os.defpath, 'PYTHONPATH': os.pathsep.join(sys.path),
                       'OPENAI_API_KEY': 'test-only', 'OPENAI_BASE_URL': origin.decode() + '/v1'}
                result = subprocess.run([sys.executable, ROOT / 'scripts/verify_arm64_emu.py',
                    '--bin', test_bin, '--run', '--api-url', origin.decode() + path],
                    env=env, text=True, input='first\nsecond\n', timeout=15, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, 'served\nserved\n')
            self.assertEqual(len(seen), 4)
            self.assertEqual(seen[0][0], seen[1][0])
            self.assertEqual(seen[2][0], seen[3][0])
            self.assertEqual([r[2] for r in seen], ['Bearer test-only'] * 2 + [None] * 2)

            # Daemon: warm across separate clients, then recover after idle exit.
            uds = Path(td) / 'agent.sock'
            with subprocess.Popen([sys.executable, ROOT / 'scripts/verify_arm64_emu.py',
                    '--bin', test_bin, '--trace-syscalls', '--run', '--daemon', '--socket', uds,
                    '--api-url', origin.decode() + '/v1/chat'], env=env, stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE) as daemon:
                try:
                    deadline = time.monotonic() + 5
                    while not uds.exists() and time.monotonic() < deadline and daemon.poll() is None:
                        time.sleep(.01)
                    for delay in (0, 0, 1.5):
                        time.sleep(delay)
                        with socket.socket(socket.AF_UNIX) as peer:
                            peer.settimeout(5)
                            peer.connect(str(uds))
                            peer.sendall(b'hello\n')
                            with peer.makefile('rb') as reply:
                                self.assertEqual(reply.read(), b'served\n')
                finally:
                    daemon.terminate()
                    daemon.communicate(timeout=5)
            self.assertEqual(len(seen), 7)
            self.assertEqual(seen[4][0], seen[5][0])
            self.assertNotEqual(seen[5][0], seen[6][0])
            self.assertEqual([r[2] for r in seen[4:]], ['Bearer test-only'] * 3)

    def test_idle_exit_and_eof(self):
        with self.launched() as (sock, proc):
            self.assertEqual(sock.recv(1), b'')  # Idle worker closes without a request.
            self.assertEqual(proc.wait(timeout=3), 0)
        with self.launched() as (sock, proc):
            sock.close()
            self.assertEqual(proc.wait(timeout=3), 0)


if __name__ == '__main__':
    unittest.main()
