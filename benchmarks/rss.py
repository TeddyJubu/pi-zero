#!/usr/bin/env python3
"""Measure Linux /proc VmHWM at the --version write, in KiB.

This is the target process's high-water mark through version output, not a
process-tree sum or a measurement of any allocations made during later exit.
"""

import argparse
import errno
import os
from pathlib import Path
import platform
import pty
import select
import shutil
import subprocess
import tempfile
import termios
import time
import tty


NODE = Path('/tmp/baseline/node_modules/.bin/pi')
ZERO = Path(__file__).resolve().parent.parent / 'bin/pi-zero'
TIMEOUT = 15
PATH = '/usr/local/bin:/usr/bin:/bin'
WRITE_SYSCALLS = {'x86_64': {'1', '20'}, 'aarch64': {'64', '66'}}  # write, writev


def time_left(deadline):
    left = deadline - time.monotonic()
    if left <= 0:
        raise RuntimeError(f'timed out after {TIMEOUT}s')
    return left


def sample_at_write(proc, executable, tty_name, write_calls, deadline):
    stat = Path(f'/proc/{proc.pid}')
    while proc.poll() is None:
        left = time_left(deadline)
        try:
            # In particular, don't count /usr/bin/env from Node Pi's shebang.
            if (stat / 'exe').readlink() == executable:
                call = (stat / 'syscall').read_text().split()
                if len(call) >= 2 and call[0] in write_calls:
                    # Node can write through a reopened tty fd, not just fd 1.
                    fd = int(call[1], 16)
                    if (stat / 'fd' / str(fd)).readlink() == tty_name:
                        status = dict(line.split(':', 1) for line in
                                      (stat / 'status').read_text().splitlines())
                        if status['State'].split()[0] == 'S' and 'VmHWM' in status:
                            return int(status['VmHWM'].split()[0])
        except (FileNotFoundError, ProcessLookupError):
            pass  # Exe or fd changed, or the process exited during the check.
        time.sleep(min(0.001, left))
    raise RuntimeError(f'exited {proc.returncode} before a blocked version write was observed')


def drain(master, deadline):
    output = bytearray()
    poll = select.poll()
    poll.register(master, select.POLLIN)
    while poll.poll(time_left(deadline) * 1000):
        try:
            chunk = os.read(master, 4096)
        except OSError as exc:
            if exc.errno == errno.EIO:  # Linux PTY EOF after the slave closes.
                break
            raise
        if not chunk:
            break
        output.extend(chunk)
    else:
        raise RuntimeError(f'timed out after {TIMEOUT}s draining version output')
    return output.decode('utf-8', errors='replace').strip()


def measure_version(binary, executable, env, cwd, write_calls):
    # A full pipe blocks native writes, but Node uses asynchronous pipe output
    # and can exit without flushing it. POSIX tty output is synchronous in Node.
    # Flow-stop a raw PTY before spawn to gate the first write without padding,
    # modifying the CLI, or attaching a tracer.
    with tempfile.TemporaryFile(dir=cwd) as stderr:
        master, slave = pty.openpty()
        try:
            tty.setraw(slave)
            termios.tcflow(slave, termios.TCOOFF)
            proc = subprocess.Popen([binary, '--version'], stdin=subprocess.DEVNULL,
                                    stdout=slave, stderr=stderr, cwd=cwd, env=env,
                                    start_new_session=True)
            try:
                deadline = time.monotonic() + TIMEOUT
                peak = sample_at_write(proc, executable, Path(os.ttyname(slave)),
                                       write_calls, deadline)
                termios.tcflow(slave, termios.TCOON)
                os.close(slave)
                slave = None
                output = drain(master, deadline)
                if proc.wait(timeout=time_left(deadline)):
                    raise RuntimeError(f'exited {proc.returncode}')
                if not output:
                    raise RuntimeError('no version output')
                return output, peak
            except (RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
                stderr.seek(0)
                detail = stderr.read(4096).decode('utf-8', errors='replace').strip()
                raise RuntimeError(f'{exc}\n{detail}' if detail else str(exc)) from exc
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
        finally:
            if slave is not None:
                os.close(slave)
            os.close(master)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--target', choices=['both', 'pi-zero', 'node'], default='both')
    parser.add_argument('--pi-zero', type=Path, default=ZERO, help='native executable to measure')
    parser.add_argument('--node', type=Path, default=NODE, help='Node Pi launcher to measure')
    args = parser.parse_args()
    write_calls = WRITE_SYSCALLS.get(platform.machine())
    if not write_calls or not Path('/proc/self/syscall').is_file():
        parser.error('requires Linux /proc on x86_64 or aarch64')

    for name, binary in [('pi-zero', args.pi_zero), ('node', args.node)]:
        if args.target not in ('both', name):
            continue
        binary = binary.absolute()
        if not binary.is_file() or not os.access(binary, os.X_OK):
            parser.error(f'{binary} is not an executable file')
        node = shutil.which('node', path=PATH) if name == 'node' else None
        if name == 'node' and node is None:
            parser.error('node is not on the benchmark PATH')
        executable = Path(node or binary).resolve()
        try:
            with tempfile.TemporaryDirectory(prefix='pi-rss-') as scratch:
                env = {'PATH': PATH, 'LC_ALL': 'C', 'HOME': scratch,
                       'PI_CODING_AGENT_DIR': str(Path(scratch) / 'agent'),
                       'PI_OFFLINE': '1', 'NODE_DISABLE_COMPILE_CACHE': '1'}
                version, peak = measure_version(binary, executable, env, scratch, write_calls)
        except (RuntimeError, OSError) as exc:
            parser.exit(1, f'{binary}: {exc}\n')
        print(f'{name} ({version.splitlines()[0]}): {peak} KiB peak VmHWM')


if __name__ == '__main__':
    main()
