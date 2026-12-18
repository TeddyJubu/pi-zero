# Optional persistent HTTPS transport for Darwin arm64

The main Mach-O remains dependency-free. Build the separate libcurl helper on
Apple Silicon with the Xcode command-line tools:

```sh
cc -std=c11 -O2 -Wall -Wextra -o bin/pi-zero-https src/darwin-arm64/https_worker.c -lcurl
sudo install -d -m 755 /usr/local/libexec
sudo install -m 755 bin/pi-zero-https /usr/local/libexec/pi-zero-https
```

Install only a trusted binary at that fixed path, in a directory controlled by
its installer. The CLI never searches `PATH` for the worker. The worker uses
libcurl's default certificate trust and negotiates HTTP/2 over TLS when the
linked libcurl supports it. Its easy handle survives requests, allowing reuse
of connections, DNS cache, and TLS sessions. Requests are sequential, not
multiplexed. No worker starts for plain HTTP, `--help`, or `--version`.

If the worker is not installed or cannot accept a frame, `/usr/bin/curl` is the
one-shot fallback (`--tcp-nodelay`, plus `--http2` for HTTPS only). Neither
transport follows redirects or uses proxies. The parent only sends an
`OPENAI_API_KEY` for an exact `OPENAI_BASE_URL` match or a URL under its path
boundary on the same origin. Ambiguous paths (percent escapes, semicolons, or
`.`/`..` path segments) are not eligible for a bearer. Query strings may
contain escapes. No key is passed through argv or child environment; for the
worker it travels through the anonymous socket, and for one-shot curl through
its existing private unlinked header FD.

## Private process API (v1)

- Execute with empty environment, no extra arguments, and an anonymous
  connected Unix stream socket duplicated to fd 0. All protocol I/O is on
  fd 0, in both directions. The CLI endpoint is close-on-exec.
- The worker sends a little-endian `u32` value `1` when ready.
- For each request the CLI sends three little-endian `u32` sizes in order:
  URL bytes (1–65,536), JSON body bytes (1–2,097,152), and bearer key bytes
  (0–16,384). No size includes a NUL terminator.
- For a valid header the worker sends little-endian `u32` value `2`. Only
  then does the CLI send URL, bearer bytes (if any), and JSON body, in that
  order. No fallback or replay is allowed by the CLI after this ACK. The
  worker trusts the parent to make the origin/path authorization decision;
  this is not a public endpoint for untrusted clients.
- The worker replies with a little-endian `u32` length and that many response
  bytes. TLS, transfer, invalid response, non-2xx and size failures return
  length zero. The response cap is 2 MiB; network transfers have a 120-second
  timeout.
- No shutdown frame is needed. Closing the parent descriptor (including on
  CLI exit) causes the worker to exit; the transfer progress callback also
  checks for parent disconnect. The worker exits by itself after 30 seconds
  without protocol input. The next HTTPS request lazily replaces an expired
  worker; a disconnect racing with the frame handshake can instead use curl
  for that request. The CLI reaps the old child before replacing it.

## Local test

```sh
python3 tests/test_https_worker.py -v
```

The test needs a C compiler, libcurl development files and `openssl`. It uses
loopback TLS and a generated test certificate with a build-time test trust
root and shortened idle timeout; the production build above sets neither
`PI_HTTPS_TEST_CA_FILE` nor `PI_HTTPS_IDLE_MS`.
