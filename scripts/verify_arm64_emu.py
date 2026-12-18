#!/usr/bin/env python3
"""Validate and run the packed ARM64 Mach-O on a POSIX host with Unicorn.

This is a test bridge, not a sandbox: the trusted guest can access host files,
exec host programs and signal host processes with the wrapper's permissions.
The integration tests use loopback and synthetic credentials only.
"""

import argparse
from contextlib import redirect_stdout
import errno
import fcntl
import importlib.util
import io
import os
from pathlib import Path
import select
import shlex
import socket
import struct
import sys
import tempfile
import time
import unittest

from unicorn import (UC_ARCH_ARM64, UC_HOOK_INTR, UC_MODE_ARM, UC_PROT_ALL,
                     UC_PROT_READ, UC_PROT_WRITE, Uc, UcError)
from unicorn import arm64_const as arm


ROOT = Path(__file__).resolve().parents[1]
BINARY = ROOT / "bin" / "pi-zero-darwin-arm64"
MASK64 = (1 << 64) - 1
CARRY = 1 << 29
ARGS = (arm.UC_ARM64_REG_X0, arm.UC_ARM64_REG_X1, arm.UC_ARM64_REG_X2,
        arm.UC_ARM64_REG_X3, arm.UC_ARM64_REG_X4, arm.UC_ARM64_REG_X5)
STACK = 0x700000000000
STACK_SIZE = 16 << 20
RETURN = 0x700001000000

# Darwin and Linux errno numbers agree for the common low-numbered errors
# through ERANGE, except deadlock; translate the rest by symbolic name.
DARWIN_ERRNO = {getattr(errno, name): i for i, name in enumerate((
    "", "EPERM", "ENOENT", "ESRCH", "EINTR", "EIO", "ENXIO", "E2BIG",
    "ENOEXEC", "EBADF", "ECHILD", "EDEADLK", "ENOMEM", "EACCES", "EFAULT",
    "ENOTBLK", "EBUSY", "EEXIST", "EXDEV", "ENODEV", "ENOTDIR", "EISDIR",
    "EINVAL", "ENFILE", "EMFILE", "ENOTTY", "ETXTBSY", "EFBIG", "ENOSPC",
    "ESPIPE", "EROFS", "EMLINK", "EPIPE", "EDOM", "ERANGE", "EAGAIN",
    "EINPROGRESS", "EALREADY", "ENOTSOCK", "EDESTADDRREQ", "EMSGSIZE",
    "EPROTOTYPE", "ENOPROTOOPT", "EPROTONOSUPPORT", "ESOCKTNOSUPPORT",
    "ENOTSUP", "EPFNOSUPPORT", "EAFNOSUPPORT", "EADDRINUSE", "EADDRNOTAVAIL",
    "ENETDOWN", "ENETUNREACH", "ENETRESET", "ECONNABORTED", "ECONNRESET",
    "ENOBUFS", "EISCONN", "ENOTCONN", "ESHUTDOWN", "ETOOMANYREFS",
    "ETIMEDOUT", "ECONNREFUSED", "ELOOP", "ENAMETOOLONG", "EHOSTDOWN",
    "EHOSTUNREACH", "ENOTEMPTY", "EPROCLIM", "EUSERS", "EDQUOT", "ESTALE",
    "EREMOTE", "EBADRPC", "ERPCMISMATCH", "EPROGUNAVAIL", "EPROGMISMATCH",
    "EPROCUNAVAIL", "ENOLCK", "ENOSYS", "EFTYPE", "EAUTH", "ENEEDAUTH",
    "EPWROFF", "EDEVERR", "EOVERFLOW", "EBADEXEC", "EBADARCH", "ESHLIBVERS",
    "EBADMACHO", "ECANCELED", "EIDRM", "ENOMSG", "EILSEQ", "ENOATTR",
    "EBADMSG", "EMULTIHOP", "ENODATA", "ENOLINK", "ENOSR", "ENOSTR", "EPROTO",
    "ETIME", "EOPNOTSUPP", "ENOPOLICY", "ENOTRECOVERABLE", "EOWNERDEAD", "EQFULL",
)) if hasattr(errno, name)}
if errno.ENOTSUP == errno.EOPNOTSUPP:
    DARWIN_ERRNO[errno.ENOTSUP] = 45

OPEN_FLAGS = {bit: getattr(os, name) for bit, name in (
    (0x4, "O_NONBLOCK"), (0x8, "O_APPEND"), (0x80, "O_SYNC"),
    (0x100, "O_NOFOLLOW"), (0x200, "O_CREAT"), (0x400, "O_TRUNC"),
    (0x800, "O_EXCL"), (0x100000, "O_DIRECTORY"), (0x1000000, "O_CLOEXEC"),
)}
POLL_FLAGS = {bit: getattr(select, name) for bit, name in (
    (0x1, "POLLIN"), (0x2, "POLLPRI"), (0x4, "POLLOUT"), (0x8, "POLLERR"),
    (0x10, "POLLHUP"), (0x20, "POLLNVAL"), (0x40, "POLLRDNORM"),
    (0x80, "POLLRDBAND"), (0x100, "POLLWRBAND"),
) if hasattr(select, name)}


def signed(value, bits):
    return (value & ((1 << (bits - 1)) - 1)) - (value & (1 << (bits - 1)))


def translate(value, flags):
    result = 0
    for src, dst in flags.items():
        if value & src == src:
            result |= dst
    return result


def host_error(code):
    raise OSError(code, os.strerror(code))


def darwin_errno(code):
    return 0 if code == 0 else DARWIN_ERRNO.get(code, 5)


def timeval(sec, usec):
    return struct.pack("<qi4x", sec, usec)


class XNU:
    def __init__(self, uc):
        self.uc = uc
        self.status = None
        self.child = False
        self.calls = {
            1: self.exit, 2: self.fork, 3: self.read, 4: self.write,
            5: self.open, 6: os.close, 7: self.wait4, 10: self.unlink,
            20: os.getpid, 37: os.kill, 42: self.pipe, 59: self.execve,
            90: os.dup2, 92: self.fcntl, 97: self.socket, 98: self.connect,
            105: self.setsockopt, 116: self.gettimeofday, 118: self.getsockopt, 136: self.mkdir,
            199: os.lseek, 201: os.ftruncate, 230: self.poll, 339: self.fstat64,
        }
        self.nargs = {
            1: 1, 2: 0, 3: 3, 4: 3, 5: 3, 6: 1, 7: 4, 10: 1,
            20: 0, 37: 2, 42: 0, 59: 3, 90: 2, 92: 3, 97: 3, 98: 3,
            105: 5, 116: 2, 118: 5, 136: 2, 199: 3, 201: 2, 230: 3, 339: 2,
        }
        # Only these arguments are signed integers; pointers and counts are not.
        self.signed_args = {
            3: (0,), 4: (0,), 6: (0,), 7: (0,), 37: (0, 1),
            90: (0, 1), 92: (0,), 98: (0,), 105: (0,), 118: (0,),
            199: (0, 1), 201: (0, 1), 230: (2,), 339: (0,),
        }
        uc.hook_add(UC_HOOK_INTR, self.interrupt)

    def interrupt(self, uc, intno, _):
        pc = uc.reg_read(arm.UC_ARM64_REG_PC)
        if intno != 2 or uc.mem_read(pc - 4, 4) != b"\x01\x10\x00\xd4":
            raise RuntimeError(f"unexpected guest interrupt {intno} at pc={pc:#x}")
        number = uc.reg_read(arm.UC_ARM64_REG_X16)
        flags = uc.reg_read(arm.UC_ARM64_REG_NZCV)
        try:
            if number not in self.calls:
                host_error(errno.ENOSYS)
            args = [uc.reg_read(reg) for reg in ARGS[:self.nargs[number]]]
            for index in self.signed_args.get(number, ()):
                width = 64 if number in (199, 201) and index == 1 else 32
                args[index] = signed(args[index], width)
            ret = self.calls[number](*args)
            if isinstance(ret, tuple):
                ret, second = ret
                uc.reg_write(ARGS[1], second & MASK64)
            flags &= ~CARRY
        except OSError as exc:
            ret, flags = darwin_errno(exc.errno), flags | CARRY
        except UcError:
            ret, flags = darwin_errno(errno.EFAULT), flags | CARRY
        except (OverflowError, ValueError):
            ret, flags = darwin_errno(errno.EINVAL), flags | CARRY
        uc.reg_write(ARGS[0], (ret or 0) & MASK64)
        uc.reg_write(arm.UC_ARM64_REG_NZCV, flags)

    def cstr(self, address):
        if not address:
            host_error(errno.EFAULT)
        result = bytearray()
        while len(result) < 131072:
            # Do not read over a page boundary before checking for the NUL.
            block = self.uc.mem_read(address, min(256, 4096 - address % 4096))
            text, nul, _ = block.partition(b"\0")
            result.extend(text)
            if nul:
                return bytes(result)
            address += len(block)
        host_error(errno.ENAMETOOLONG)

    def strvec(self, address):
        if not address:
            return []
        result = []
        for i in range(65536):
            ptr, = struct.unpack("<Q", self.uc.mem_read(address + 8 * i, 8))
            if not ptr:
                return result
            result.append(self.cstr(ptr))
        host_error(errno.E2BIG)

    def exit(self, status):
        self.status = status & 255
        self.uc.emu_stop()

    def fork(self):
        parent = os.getpid()
        pid = os.fork()
        if pid:
            return pid, 0
        self.child = True
        return parent, 1

    def read(self, fd, address, count):
        data = os.read(fd, min(count, 1 << 20))
        if data:
            self.uc.mem_write(address, data)
        return len(data)

    def write(self, fd, address, count):
        data = self.uc.mem_read(address, min(count, 1 << 20)) if count else b""
        return os.write(fd, data)

    def open(self, path, flags, mode):
        fd = os.open(self.cstr(path), (flags & 3) | translate(flags, OPEN_FLAGS), mode & 0xffff)
        if not flags & 0x1000000:
            os.set_inheritable(fd, True)
        return fd

    def unlink(self, path):
        os.unlink(self.cstr(path))

    def mkdir(self, path, mode):
        os.mkdir(self.cstr(path), mode & 0xffff)

    def wait4(self, pid, status, options, usage):
        pid, code, rusage = os.wait4(pid, options)
        if pid:
            if status:
                self.uc.mem_write(status, struct.pack("<i", code))
            if usage:
                times = [int(t * 1_000_000) for t in rusage[:2]]
                self.uc.mem_write(usage, b"".join(timeval(*divmod(t, 1_000_000)) for t in times)
                                  + struct.pack("<14q", *rusage[2:]))
        return pid

    def pipe(self):
        ends = os.pipe()
        for fd in ends:
            os.set_inheritable(fd, True)
        return ends

    def execve(self, path, argv, envp):
        env = {}
        for entry in self.strvec(envp):
            key, sep, value = entry.partition(b"=")
            if key and sep:
                env[key] = value
        os.execve(self.cstr(path), self.strvec(argv), env)

    def fcntl(self, fd, cmd, arg):
        commands = {0: fcntl.F_DUPFD, 1: fcntl.F_GETFD, 2: fcntl.F_SETFD,
                    3: fcntl.F_GETFL, 4: fcntl.F_SETFL, 67: fcntl.F_DUPFD_CLOEXEC}
        if cmd not in commands:
            host_error(errno.EINVAL)
        arg = signed(arg, 32)
        if cmd == 4:
            arg = translate(arg, OPEN_FLAGS)
        result = fcntl.fcntl(fd, commands[cmd], arg)
        if cmd == 3:
            return (result & os.O_ACCMODE) | translate(result, {v: k for k, v in OPEN_FLAGS.items()})
        return result

    def socket(self, domain, kind, proto):
        if domain != 2:
            host_error(errno.EAFNOSUPPORT)
        with socket.socket(socket.AF_INET, kind, proto) as sock:
            sock.set_inheritable(True)
            return sock.detach()

    def connect(self, fd, address, length):
        if length < 16:
            host_error(errno.EINVAL)
        data = self.uc.mem_read(address, 16)
        if data[0] not in (0, 16) or data[1] != 2:
            host_error(errno.EAFNOSUPPORT)
        port, = struct.unpack_from("!H", data, 2)
        host = socket.inet_ntoa(data[4:8])
        # Borrow the guest FD without letting the Python socket close it.
        sock = socket.socket(fileno=fd)
        try:
            sock.connect((host, port))
        finally:
            sock.detach()

    def setsockopt(self, fd, level, option, value, length):
        # Python ignores SIGPIPE by default; a failed socket write raises EPIPE.
        if (level, option, length) != (0xffff, 0x1022, 4):
            host_error(errno.ENOPROTOOPT)
        if struct.unpack('<I', self.uc.mem_read(value, 4))[0] != 1:
            host_error(errno.EINVAL)
        os.fstat(fd)

    def getsockopt(self, fd, level, option, value, length):
        if (level, option) != (0xffff, 0x1007):
            host_error(errno.ENOPROTOOPT)
        size, = struct.unpack("<I", self.uc.mem_read(length, 4))
        sock = socket.socket(fileno=fd)
        try:
            code = sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
        finally:
            sock.detach()
        data = struct.pack("<i", darwin_errno(code))[:size]
        if data:
            self.uc.mem_write(value, data)
        self.uc.mem_write(length, struct.pack("<I", len(data)))

    def gettimeofday(self, tp, tzp):
        if tp:
            sec, usec = divmod(time.time_ns() // 1000, 1_000_000)
            self.uc.mem_write(tp, timeval(sec, usec))
        if tzp:
            self.uc.mem_write(tzp, bytes(8))

    def poll(self, address, count, timeout):
        if count > 65536:
            host_error(errno.EINVAL)
        data = self.uc.mem_read(address, count * 8) if count else b""
        entries = list(struct.iter_unpack("<iHH", data))
        poller = select.poll()
        interests = {}
        for fd, events, _ in entries:
            if fd >= 0:
                interests[fd] = interests.get(fd, 0) | translate(events, POLL_FLAGS)
        for fd, events in interests.items():
            poller.register(fd, events)
        results = dict(poller.poll(timeout))
        reverse = {v: k for k, v in POLL_FLAGS.items()}
        ready = 0
        for i, (fd, events, _) in enumerate(entries):
            revents = translate(results.get(fd, 0), reverse) & (events | 0x38)
            self.uc.mem_write(address + i * 8 + 6, struct.pack("<H", revents))
            ready += bool(revents)
        return ready

    def fstat64(self, fd, address):
        st = os.fstat(fd)
        data = bytearray(144)
        struct.pack_into("<IHHQIII", data, 0, st.st_dev & 0xffffffff, st.st_mode & 0xffff,
                         st.st_nlink & 0xffff, st.st_ino, st.st_uid, st.st_gid, st.st_rdev & 0xffffffff)
        for i, ns in enumerate((st.st_atime_ns, st.st_mtime_ns, st.st_ctime_ns)):
            struct.pack_into("<qq", data, 32 + 16 * i, *divmod(ns, 1_000_000_000))
        struct.pack_into("<qqi", data, 96, st.st_size, st.st_blocks, st.st_blksize)
        self.uc.mem_write(address, bytes(data))


def load(uc, image):
    """Map the validated file, leaving __PAGEZERO unmapped and BSS zeroed."""
    ncmds, = struct.unpack_from("<I", image, 16)
    pos = 32
    text = entryoff = None
    for _ in range(ncmds):
        cmd, size = struct.unpack_from("<II", image, pos)
        if cmd == 0x19:  # LC_SEGMENT_64
            name, addr, vmsize, off, filesize, _, prot = struct.unpack_from("<16sQQQQii", image, pos + 8)
            name = name.rstrip(b"\0")
            if name == b"__TEXT":
                text = addr
            if name != b"__PAGEZERO" and vmsize:
                uc.mem_map(addr, vmsize, UC_PROT_ALL)
                if filesize:
                    uc.mem_write(addr, image[off:off + filesize])
                uc.mem_protect(addr, vmsize, prot)  # VM_PROT_* and UC_PROT_* agree.
        elif cmd == 0x80000028:  # LC_MAIN
            entryoff, = struct.unpack_from("<Q", image, pos + 8)
        pos += size
    if text is None or entryoff is None:
        raise ValueError("missing __TEXT or LC_MAIN")
    return text + entryoff


def dyld_entry(uc, argv, env, executable):
    uc.mem_map(STACK, STACK_SIZE, UC_PROT_READ | UC_PROT_WRITE)
    sp = STACK + STACK_SIZE

    def push(data, align=1):
        nonlocal sp
        sp = (sp - len(data)) & -align
        uc.mem_write(sp, data)
        return sp

    def vector(strings):
        ptrs = [push(s + b"\0") for s in strings] + [0]
        return push(struct.pack(f"<{len(ptrs)}Q", *ptrs), 8)

    argv_ptr = vector([os.fsencode(s) for s in argv])
    envp = vector([k + b"=" + v for k, v in env.items()])
    apple = vector([b"executable_path=" + os.fsencode(executable)])
    for reg, value in zip(ARGS, (len(argv), argv_ptr, envp, apple)):
        uc.reg_write(reg, value)
    uc.reg_write(arm.UC_ARM64_REG_SP, sp & -16)
    uc.reg_write(arm.UC_ARM64_REG_LR, RETURN)


def run(binary, args):
    uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    entry = load(uc, binary.read_bytes())
    dyld_entry(uc, [str(binary), *args], os.environb, binary)
    bridge = XNU(uc)
    try:
        uc.emu_start(entry, RETURN)
    except UcError as exc:
        pc = uc.reg_read(arm.UC_ARM64_REG_PC)
        raise RuntimeError(f"guest execution failed at pc={pc:#x}: {exc}") from exc
    status = bridge.status
    if status is None:
        status = uc.reg_read(ARGS[0]) & 255
    if bridge.child:
        os._exit(status)
    return status


def test(binary, names):
    path = ROOT / "tests" / "test_integration.py"
    spec = importlib.util.spec_from_file_location("pi_zero_integration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with tempfile.TemporaryDirectory(prefix="pi-zero-emu-") as temp:
        wrapper = Path(temp) / "pi-zero"
        # The suite replaces PATH and HOME. Keep the absolute interpreter
        # (including a possible venv symlink), and recover user-site packages
        # without adding anything to the guest's environment.
        script = Path(__file__).resolve()
        search = [str(script.parent)]
        for name in ("unicorn", "capstone"):
            package = importlib.util.find_spec(name)
            search.append(str(Path(package.origin).resolve().parents[1]))
        bootstrap = (f"import runpy,sys; sys.path[:0] = {search!r}; "
                     f"runpy.run_path({str(script)!r}, run_name='__main__')")
        argv = [os.path.abspath(sys.executable), "-c", bootstrap, "--bin", str(binary), "--run"]
        wrapper.write_text("#!/bin/sh\nexec " + shlex.join(argv) + ' "$@"\n')
        wrapper.chmod(0o755)
        module.BIN = wrapper
        loader = unittest.TestLoader()
        suite = (loader.loadTestsFromNames(names, module) if names
                 else loader.loadTestsFromModule(module))
        return 0 if unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful() else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin", type=Path, default=BINARY, help="packed ARM64 Mach-O")
    parser.add_argument("--run", nargs=argparse.REMAINDER, metavar="ARG",
                        help="run one guest invocation; all following arguments are guest arguments")
    parser.add_argument("tests", nargs="*", help="optional unittest names, e.g. Integration.test_help_and_version")
    args = parser.parse_args()
    if args.run is not None and args.tests:
        parser.error("--run cannot be combined with test names")
    binary = args.bin.resolve()
    from validate import validate

    try:
        if args.run is not None:
            # Guest stdout/stderr belong entirely to the program under test.
            with redirect_stdout(io.StringIO()):
                if validate(binary) is False:
                    return 1
            return run(binary, args.run[1:] if args.run[:1] == ["--"] else args.run)
        if validate(binary) is False:
            return 1
        sys.stdout.flush()
        return test(binary, args.tests)
    except (OSError, ValueError, RuntimeError) as exc:
        parser.exit(1, f"{binary}: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
