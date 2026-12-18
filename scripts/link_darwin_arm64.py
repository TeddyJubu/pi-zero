#!/usr/bin/env python3
"""Link authored ARM64 hex into a macOS Mach-O image for zero pack."""

import json
from pathlib import Path
import re
import struct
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


def main():
    try:
        output = render(graph_sources(ROOT))
        path = ROOT / "bin" / "pi-zero-darwin-arm64.hex"
        path.parent.mkdir(exist_ok=True)
        path.write_text(output, encoding="utf-8")
    except (OSError, ValueError) as exc:
        print(f"link_darwin_arm64.py: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
