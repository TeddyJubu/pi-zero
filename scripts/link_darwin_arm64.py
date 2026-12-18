#!/usr/bin/env python3
"""Link authored ARM64 hex into a macOS Mach-O image for zero pack."""

import json
from pathlib import Path
import re
import struct
import subprocess
import sys
from dataclasses import dataclass


ROOT = Path(__file__).resolve().parent.parent
GRAPH = "zero.darwin-arm64.graph"
PAGE = 0x4000
TEXT_VM = 0x100000000
CODE_OFF = 0x400
WORD = struct.Struct("<I")
SYMBOL = r"[A-Za-z_][A-Za-z_0-9]*"
LABEL = re.compile(rf"({SYMBOL}):")
TOKEN_FIXUP = re.compile(rf"@({SYMBOL})")
HEX = re.compile(r"(?:[0-9a-fA-F]{8})+")
SECTIONS = ("text", "rodata", "bss")


class LinkError(ValueError):
    pass


@dataclass
class Row:
    offset: int
    where: str
    labels: list[str]  # Rendered as comments, never as zero syntax.
    data: bytes = b""
    fixups: tuple[tuple[int, str], ...] = ()
    size: int = 0  # BSS reservation, not emitted.


def align(value, boundary):
    return (value + boundary - 1) & -boundary


def graph_sources(root):
    graph = json.loads((root / GRAPH).read_text(encoding="utf-8"))
    if not isinstance(graph, list) or not graph:
        raise LinkError(f"{GRAPH} must be a nonempty JSON list of relative paths")
    paths = []
    for name in graph:
        if not isinstance(name, str) or not name or Path(name).is_absolute():
            raise LinkError(f"invalid source path in {GRAPH}: {name!r}")
        path = (root / name).resolve()
        if not path.is_relative_to(root):
            raise LinkError(f"source path leaves the project: {name!r}")
        paths.append((name, path))
    missing = [name for name, path in paths if not path.is_file()]
    if missing:
        raise LinkError("missing source files: " + ", ".join(missing))
    return [(name, path.read_text(encoding="utf-8")) for name, path in paths]


def parse(sources):
    sections = {section: [] for section in SECTIONS}
    sizes = dict.fromkeys(SECTIONS, 0)
    symbols = {}
    decoder = json.JSONDecoder()

    def add(section, where, labels, data=b"", fixups=(), size=0):
        offset = sizes[section]
        for name, defined_at in labels:
            if name in symbols:
                raise LinkError(f"{defined_at}: duplicate label {name!r} "
                                f"(first defined at {symbols[name][2]})")
            symbols[name] = section, offset, defined_at
        sections[section].append(Row(offset, where, [name for name, _ in labels],
                                     data, tuple(fixups), size))
        sizes[section] += len(data) + size

    cold = []
    for filename, source in sources:
        labels = []
        page_aligned = False
        section = "text"
        for line_number, line in enumerate(source.split("\n"), 1):
            where = f"{filename}:{line_number}"
            line = line.strip()
            # JSON strings can contain literal semicolons; parse them before
            # recognizing a trailing comment.
            head = line.split(maxsplit=1)
            if head and head[0] == ".str":
                try:
                    value, end = decoder.raw_decode(head[1] if len(head) == 2 else "")
                    tail = head[1][end:].lstrip()
                    if not isinstance(value, str) or (tail and not tail.startswith(";")):
                        raise ValueError
                    data = value.encode("utf-8") + b"\0"
                except ValueError:
                    raise LinkError(f"{where}: expected .str followed by one JSON string") from None
                section = "rodata"
                add(section, where, labels, data=data)
            else:
                line = line.split(";", 1)[0].strip()
                if not line:
                    continue
                label = LABEL.fullmatch(line)
                if label:
                    labels.append((label[1], where))
                    continue
                words = line.split()
                if words[0] == '.align':
                    if words != ['.align', str(PAGE)] or page_aligned:
                        raise LinkError(f'{where}: expected .align {PAGE} before a cold .buf')
                    page_aligned = True
                    continue
                if page_aligned and words[0] != '.buf':
                    raise LinkError(f'{where}: expected .buf after .align')
                if words[0] == ".buf":
                    if len(words) != 2 or not re.fullmatch(r"[0-9]+", words[1]):
                        raise LinkError(f"{where}: expected .buf followed by a decimal byte count")
                    section = "bss"
                    if page_aligned:
                        cold.append((where, labels, int(words[1])))
                        page_aligned = False
                    else:
                        add(section, where, labels, size=int(words[1]))
                else:
                    data = bytearray()
                    fixups = []
                    can_patch = False
                    for token in words:
                        fixup = TOKEN_FIXUP.fullmatch(token)
                        if fixup:
                            if not can_patch:
                                raise LinkError(f"{where}: {token} must follow an instruction word")
                            fixups.append((len(data) - WORD.size, fixup[1]))
                            can_patch = False
                        elif HEX.fullmatch(token):
                            data.extend(bytes.fromhex(token))
                            can_patch = True
                        else:
                            raise LinkError(f"{where}: invalid token {token!r}")
                    section = "text"
                    add(section, where, labels, data=bytes(data), fixups=fixups)
            labels = []
        if page_aligned:
            raise LinkError(f'{filename}: dangling .align')
        if labels:
            add(section, labels[-1][1], labels)
    # Stable partition: hot globals are reachable with ADR; the discardable
    # arenas follow in graph order. Padding is virtual and costs no file bytes.
    if sizes['bss'] > PAGE:
        raise LinkError('hot BSS exceeds page zero')
    sizes['bss'] = PAGE
    add('bss', GRAPH, [('bss_cold_start', GRAPH)])
    for where, names, n in cold:
        add('bss', where, names, size=n)
        sizes['bss'] = align(sizes['bss'], PAGE)
    add('bss', GRAPH, [('bss_cold_end', GRAPH)])
    return sections, sizes, symbols


def patch_instruction(word, pc, target, where, name):
    def scaled_signed(delta, scale, bits):
        value, remainder = divmod(delta, scale)
        if remainder or not -(1 << (bits - 1)) <= value < (1 << (bits - 1)):
            raise LinkError(f"{where}: displacement to {name!r} out of range or unaligned ({delta:+d})")
        return value & ((1 << bits) - 1)

    def insert(value, bits, shift):
        return (word & ~(((1 << bits) - 1) << shift)) | (value << shift)

    delta = target - pc
    if word & 0x7C000000 == 0x14000000:  # B / BL
        return insert(scaled_signed(delta, 4, 26), 26, 0)
    if (word & 0xFF000010 == 0x54000000  # B.cond
            or word & 0x7E000000 == 0x34000000):  # CBZ / CBNZ
        return insert(scaled_signed(delta, 4, 19), 19, 5)
    if word & 0x1F000000 == 0x10000000:  # ADR / ADRP
        if word & 0x80000000:
            # ADRP always uses architectural 4 KiB pages, not Mach-O pages.
            delta = (target & ~0xFFF) - (pc & ~0xFFF)
            imm = scaled_signed(delta, 0x1000, 21)
        else:
            imm = scaled_signed(delta, 1, 21)
        return (word & ~0x60FFFFE0) | ((imm & 3) << 29) | ((imm >> 2) << 5)
    if word & 0x7FC00000 == 0x11000000:  # ADD (immediate), unshifted
        return insert(target & 0xFFF, 12, 10)
    raise LinkError(f"{where}: unsupported instruction 0x{word:08x} for @{name}")


def section(name, segment, addr, size, offset, alignment, flags):
    return struct.pack("<16s16sQQ8I", name, segment, addr, size, offset,
                       alignment, 0, 0, flags, 0, 0, 0)


def segment(name, addr, size, offset, filesize, prot, content=b""):
    return struct.pack("<II16sQQQQIIII", 0x19, 72 + len(content), name, addr,
                       size, offset, filesize, prot, prot, bool(content), 0) + content


def path_command(command, path, *fields):
    name_offset = 12 + 4 * len(fields)
    size = align(name_offset + len(path) + 1, 8)
    return (struct.pack("<" + "I" * (3 + len(fields)), command, size,
                        name_offset, *fields) + path).ljust(size, b"\0")


def render(sources):
    sections, sizes, symbols = parse(sources)
    if symbols['body'][1] != symbols['http_io'][1] + PAGE:
        raise LinkError('HTTP staging must immediately precede body')
    entry = symbols.get("start")
    if not entry or entry[:2] != ("text", 0) or not sizes["text"]:
        raise LinkError("entry label 'start' must point to the first instruction")

    ro_off = CODE_OFF + sizes["text"]
    text_len = align(ro_off + sizes["rodata"], PAGE)
    data_addr = TEXT_VM + text_len
    data_len = align(sizes["bss"], PAGE)
    link_addr = data_addr + data_len
    bases = dict(zip(SECTIONS, (TEXT_VM + CODE_OFF, TEXT_VM + ro_off, data_addr)))

    fixups = (struct.pack("<7I", 0, 32, 56, 56, 0, 1, 0).ljust(32, b"\0")
              + struct.pack("<5I", 4, 0, 0, 0, 0) + bytes(4))
    exports = bytes(8)
    end_file = text_len + len(fixups) + len(exports)
    if end_file >= 1 << 32 or link_addr + PAGE >= 1 << 64:
        raise LinkError("image is too large")

    commands = [
        ("LC_SEGMENT_64 __PAGEZERO", segment(b"__PAGEZERO", 0, TEXT_VM, 0, 0, 0)),
        ("LC_SEGMENT_64 __TEXT", segment(b"__TEXT", TEXT_VM, text_len, 0, text_len, 5,
            section(b"__text", b"__TEXT", bases["text"], sizes["text"], CODE_OFF, 2, 0x80000400))),
        ("LC_SEGMENT_64 __DATA", segment(b"__DATA", data_addr, data_len, 0, 0, 3,
            section(b"__bss", b"__DATA", data_addr, sizes["bss"], 0, 14, 1))),
        ("LC_SEGMENT_64 __LINKEDIT", segment(b"__LINKEDIT", link_addr, PAGE, text_len,
                                             len(fixups) + len(exports), 1)),
        ("LC_DYLD_CHAINED_FIXUPS", struct.pack("<4I", 0x80000034, 16, text_len, len(fixups))),
        ("LC_DYLD_EXPORTS_TRIE", struct.pack("<4I", 0x80000033, 16,
                                            text_len + len(fixups), len(exports))),
        ("LC_LOAD_DYLINKER", path_command(0xE, b"/usr/lib/dyld")),
        ("LC_LOAD_DYLIB", path_command(0xC, b"/usr/lib/libSystem.B.dylib", 2, 0x054F0000, 0x10000)),
        ("LC_BUILD_VERSION", struct.pack("<6I", 0x32, 24, 1, 0xE0000, 0xE0000, 0)),
        ("LC_MAIN", struct.pack("<IIQQ", 0x80000028, 24, CODE_OFF, 0)),
        ("LC_SYMTAB", struct.pack("<6I", 2, 24, end_file, 0, end_file, 0)),
        ("LC_DYSYMTAB", struct.pack("<20I", 0xB, 80, *([0] * 18))),
    ]
    header = struct.pack("<8I", 0xFEEDFACF, 0x0100000C, 0, 2, len(commands),
                         sum(len(data) for _, data in commands), 0x00200085, 0)
    lines = [f"; Generated from {GRAPH} by link_darwin_arm64.py"]
    offset = 0

    def emit(data, comment):
        nonlocal offset
        for i in range(0, len(data), 16):
            note = f" ; {comment}" if i == 0 else ""
            lines.append(f"{offset + i:04x}: {data[i:i + 16].hex(' ')}{note}")
        offset += len(data)

    emit(header, "Mach-O 64-bit ARM64 executable")
    for comment, data in commands:
        emit(data, comment)
    emit(bytes(CODE_OFF - offset), "Padding to __text")
    for name in SECTIONS:
        lines.append(f"\n; .{name}")
        for row in sections[name]:
            addr = bases[name] + row.offset
            for label in row.labels:
                lines.append(f"; {label}: (vaddr 0x{addr:x})")
            if name == "bss":
                if row.size:
                    lines.append(f"; {row.where}: {row.size} zero-filled bytes at 0x{addr:x}")
                continue
            data = bytearray(row.data)
            comment = row.where
            for pos, symbol in row.fixups:
                if symbol not in symbols:
                    raise LinkError(f"{row.where}: undefined symbol {symbol!r}")
                target_section, target_offset, _ = symbols[symbol]
                target = bases[target_section] + target_offset
                word, = WORD.unpack_from(data, pos)
                WORD.pack_into(data, pos, patch_instruction(word, addr + pos, target, row.where, symbol))
                comment += f" @{symbol}"
            emit(data, comment)
    emit(bytes(text_len - offset), "Padding to __LINKEDIT")
    emit(fixups, "Chained fixups")
    emit(exports, "Exports trie")
    return "\n".join(lines) + "\n"


CHUNK = 1 << 22  # ARM64_RELOC_ADDEND is a signed 24-bit field; anchor BSS every 4 MiB.
ADR, ADRP, ADD = 0x10000000, 0x90000000, 0x91000000


def checked(sources):
    sections, sizes, symbols = parse(sources)
    if symbols['body'][1] != symbols['http_io'][1] + PAGE:
        raise LinkError('HTTP staging must immediately precede body')
    if symbols.get("start", ())[:2] != ("text", 0) or not sizes["text"]:
        raise LinkError("entry label 'start' must point to the first instruction")
    return sections, sizes, symbols


def blob_fixups(sections, sizes, symbols):
    """Yield (row, pos, word, symbol, section, offset-in-blob-or-bss) for text."""
    for row in sections["text"]:
        for pos, name in row.fixups:
            if name not in symbols:
                raise LinkError(f"{row.where}: undefined symbol {name!r}")
            sec, off, _ = symbols[name]
            word, = WORD.unpack_from(row.data, pos)
            yield row, pos, word, name, sec, off + (sizes["text"] if sec == "rodata" else 0)


def is_adr(word):
    return word & 0x9F000000 == ADR


def render_asm(sources):
    """Relocatable core for the unified binary: text+rodata as one __text blob.

    Blob-internal branches and ADRs are pre-patched (same section, fixed
    distance). ADRP/ADD become @PAGE/@PAGEOFF relocations. Apple's assembler
    cannot relocate ADR across sections, so each ADR->bss becomes a branch to
    an ADRP+ADD veneer that branches back (B clobbers neither LR nor flags).
    """
    sections, sizes, symbols = checked(sources)
    chunks = -(-sizes["bss"] // CHUNK)
    fix = {(id(row), pos): rest for row, pos, *rest in blob_fixups(sections, sizes, symbols)}
    out = [f"; Generated from {GRAPH} by link_darwin_arm64.py --emit-asm",
           ".section __TEXT,__text,regular,pure_instructions", ".p2align 2",
           ".globl _pi_zero_core_main", "_pi_zero_core_main:"]
    veneers = []
    for row in sections["text"]:
        out += [f"Lpz_{label}:" for label in row.labels]
        for pos in range(0, len(row.data), 4):
            word, = WORD.unpack_from(row.data, pos)
            if (id(row), pos) not in fix:
                out.append(f".long 0x{word:08x}")
                continue
            _, name, sec, off = fix[id(row), pos]
            rd, rn = word & 31, word >> 5 & 31
            if sec == "bss":
                k = min(off // CHUNK, chunks - 1)
                ref = f"_pz_bss{k}+{off - k * CHUNK}"
            else:
                ref = f"Lpz_{name}"
            if word & 0x9F000000 == ADRP:
                out.append(f"adrp x{rd}, {ref}@PAGE")
            elif word & 0xFFC00000 == ADD:
                out.append(f"add x{rd}, x{rn}, {ref}@PAGEOFF")
            elif sec != "bss":
                out.append(f".long 0x{patch_instruction(word, row.offset + pos, off, row.where, name):08x}")
            elif is_adr(word):
                n = len(veneers)
                veneers.append(f"Lpz_v{n}:\nadrp x{rd}, {ref}@PAGE\nadd x{rd}, x{rd}, {ref}@PAGEOFF\nb Lpz_r{n}")
                out += [f"b Lpz_v{n}", f"Lpz_r{n}:"]
            else:
                raise LinkError(f"{row.where}: cannot relocate 0x{word:08x} to bss @{name}")
    for row in sections["rodata"]:
        out += [f"Lpz_{label}:" for label in row.labels]
        out += [".byte " + ",".join(map(str, row.data[i:i + 16])) for i in range(0, len(row.data), 16)]
    out += [".p2align 2", *veneers]
    # 16 KiB alignment keeps the cold arenas page-aligned for MADV_FREE_REUSABLE.
    out += [f".zerofill __DATA,__pz_bss,_pz_bss{k},{min(CHUNK, sizes['bss'] - k * CHUNK)},14"
            for k in range(chunks)]
    return "\n".join(out) + "\n"


def verify(sources, binary):
    """Check every core byte and fixup in an unstripped unified Mach-O."""
    sections, sizes, symbols = checked(sources)
    image = Path(binary).read_bytes()
    addr = {}
    for line in subprocess.run(["nm", binary], check=True, capture_output=True, text=True).stdout.splitlines():
        parts = line.split()
        if len(parts) == 3:
            addr[parts[2]] = int(parts[0], 16)
    segments, offset = [], 32
    for _ in range(struct.unpack_from("<I", image, 16)[0]):
        cmd, size = struct.unpack_from("<II", image, offset)
        if cmd == 0x19:
            segments.append(struct.unpack_from("<QQQQ", image, offset + 24))
        offset += size

    def read(vm, n):
        for vmaddr, _, fileoff, filesize in segments:
            if vmaddr <= vm and vm + n <= vmaddr + filesize:
                return image[vm - vmaddr + fileoff:vm - vmaddr + fileoff + n]
        raise LinkError(f"0x{vm:x} is not file-backed")

    def word_at(vm):
        return WORD.unpack(read(vm, 4))[0]

    def expect(vm, want, what):
        if word_at(vm) != want:
            raise LinkError(f"{what}: 0x{vm:x} holds 0x{word_at(vm):08x}, expected 0x{want:08x}")

    blob, bss = addr["_pi_zero_core_main"], addr["_pz_bss0"]
    for k in range(-(-sizes["bss"] // CHUNK)):
        if addr[f"_pz_bss{k}"] != bss + k * CHUNK:
            raise LinkError("BSS chunks are not contiguous")
    if bss % PAGE:
        raise LinkError("BSS is not 16 KiB aligned")
    expected = bytearray(b"".join(row.data for name in ("text", "rodata") for row in sections[name]))
    actual = bytearray(read(blob, len(expected)))
    count = 0
    for row, pos, word, name, sec, off in blob_fixups(sections, sizes, symbols):
        at = row.offset + pos
        target = (bss if sec == "bss" else blob) + off
        what = f"{row.where} @{name}"
        if sec == "bss" and is_adr(word):
            delta = word_at(blob + at) & 0x3FFFFFF
            veneer = blob + at + 4 * (delta - (delta >> 25 << 26))
            rd = word & 31
            expect(blob + at, patch_instruction(0x14000000, blob + at, veneer, what, name), what)
            expect(veneer, patch_instruction(ADRP | rd, veneer, target, what, name), what)
            expect(veneer + 4, patch_instruction(ADD | rd << 5 | rd, veneer + 4, target, what, name), what)
            expect(veneer + 8, patch_instruction(0x14000000, veneer + 8, blob + at + 4, what, name), what)
        else:
            expect(blob + at, patch_instruction(word, blob + at, target, what, name), what)
        expected[at:at + 4] = actual[at:at + 4]
        count += 1
    if actual != expected:
        raise LinkError("core bytes outside fixups differ from the authored image")
    print(f"verified {len(expected)} core bytes and {count} fixups in {binary}")


def main():
    try:
        sources = graph_sources(ROOT)
        if sys.argv[1:2] == ["--emit-asm"] and len(sys.argv) == 3:
            Path(sys.argv[2]).write_text(render_asm(sources), encoding="utf-8")
        elif sys.argv[1:2] == ["--verify"] and len(sys.argv) == 3:
            verify(sources, sys.argv[2])
        elif len(sys.argv) > 1:
            raise LinkError("usage: link_darwin_arm64.py [--emit-asm OUT.s | --verify BINARY]")
        else:
            path = ROOT / "bin" / "pi-zero-darwin-arm64.hex"
            path.parent.mkdir(exist_ok=True)
            path.write_text(render(sources), encoding="utf-8")
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print(f"link_darwin_arm64.py: {exc!r}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
