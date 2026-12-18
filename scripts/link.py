#!/usr/bin/env python3
"""Link zero.graph's authored hex into bin/pi-zero.hex for zero pack."""

import json
from pathlib import Path
import re
import struct
import sys
from dataclasses import dataclass


ROOT = Path(__file__).resolve().parent.parent
PAGE = 0x1000
ELF_HEADER = struct.Struct("<16sHHIQQQIHHHHHH")
PROGRAM_HEADER = struct.Struct("<IIQQQQQQ")
SYMBOL = r"[A-Za-z_][A-Za-z_0-9]*"
LABEL = re.compile(rf"({SYMBOL}):")
TOKEN_FIXUP = re.compile(rf"([@%])({SYMBOL})")
HEX = re.compile(r"(?:[0-9a-fA-F]{2})+")
SECTIONS = ("text", "rodata", "bss")


class LinkError(ValueError):
    pass


@dataclass
class Row:
    offset: int
    where: str
    labels: list[str]  # Rendered as comments, never as zero syntax.
    data: bytes = b""
    fixups: tuple[tuple[int, int, str], ...] = ()
    size: int = 0  # BSS reservation, not emitted.


def align(value, boundary):
    return (value + boundary - 1) & -boundary


def graph_sources(root):
    graph = json.loads((root / "zero.graph").read_text(encoding="utf-8"))
    if not isinstance(graph, list) or not graph:
        raise LinkError("zero.graph must be a nonempty JSON list of relative paths")
    paths = []
    for name in graph:
        if not isinstance(name, str) or not name or Path(name).is_absolute():
            raise LinkError(f"invalid source path in zero.graph: {name!r}")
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

    for filename, source in sources:
        labels = []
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
                if words[0] == ".buf":
                    if len(words) != 2 or not re.fullmatch(r"[0-9]+", words[1]):
                        raise LinkError(f"{where}: expected .buf followed by a decimal byte count")
                    section = "bss"
                    add(section, where, labels, size=int(words[1]))
                else:
                    data = bytearray()
                    fixups = []
                    for token in words:
                        fixup = TOKEN_FIXUP.fullmatch(token)
                        if fixup:
                            width = 4 if fixup[1] == "@" else 1
                            fixups.append((len(data), width, fixup[2]))
                            data.extend(bytes(width))
                        elif HEX.fullmatch(token):
                            data.extend(bytes.fromhex(token))
                        else:
                            raise LinkError(f"{where}: invalid token {token!r}")
                    section = "text"
                    add(section, where, labels, data=bytes(data), fixups=fixups)
            labels = []
        if labels:
            add(section, labels[-1][1], labels)
    return sections, sizes, symbols


def render(sources):
    sections, sizes, symbols = parse(sources)
    entry = symbols.get("start")
    if entry is None or entry[0] != "text" or entry[1] >= sizes["text"]:
        raise LinkError("entry label 'start' must point into text")

    # A static ET_DYN image: link virtual addresses equal to file offsets
    # before rebasing. There is no interpreter or dynamic relocation table.
    phnum = 2 + bool(sizes["bss"])
    text_base = ELF_HEADER.size + phnum * PROGRAM_HEADER.size
    text_end = text_base + sizes["text"]
    ro_base = text_end
    image_end = ro_base + sizes["rodata"]
    bss_base = align(ro_base + sizes["rodata"], PAGE)
    if bss_base + sizes["bss"] >= 1 << 63:
        raise LinkError("image is too large")
    bases = dict(zip(SECTIONS, (text_base, ro_base, bss_base)))

    def segment(kind, flags, offset, filesz, memsz, alignment=PAGE):
        return PROGRAM_HEADER.pack(kind, flags, offset, offset, offset,
                                   filesz, memsz, alignment)

    headers = [("ELF64 static PIE (x86-64)", ELF_HEADER.pack(
        b"\x7fELF\x02\x01\x01".ljust(16, b"\0"), 3, 62, 1,
        text_base + entry[1], ELF_HEADER.size, 0, 0, ELF_HEADER.size,
        PROGRAM_HEADER.size, phnum, 64, 0, 0,
    )), ("PT_LOAD R-X: headers, code and constants", segment(1, 5, 0, image_end, image_end))]
    if sizes["bss"]:
        headers.append(("PT_LOAD RW-: BSS (no file bytes)",
                        segment(1, 6, bss_base, 0, sizes["bss"])))
    headers.append(("PT_GNU_STACK RW-: non-executable stack", segment(0x6474E551, 6, 0, 0, 0, 16)))

    lines = ["; Generated from zero.graph by link.py"]

    def emit(offset, data, comment):
        for i in range(0, len(data), 16):
            note = f" ; {comment}" if i == 0 else ""
            lines.append(f"{offset + i:04x}: {data[i:i + 16].hex(' ')}{note}")

    offset = 0
    for comment, header in headers:
        emit(offset, header, comment)
        offset += len(header)
    for section in SECTIONS:
        lines.append(f"\n; .{section}")
        for row in sections[section]:
            address = bases[section] + row.offset
            for label in row.labels:
                lines.append(f"; {label}: (vaddr 0x{address:x})")
            if section == "bss":
                if row.size:
                    lines.append(f"; {row.where}: {row.size} zero-filled bytes at 0x{address:x}")
                continue
            data = bytearray(row.data)
            comment = row.where
            for offset, width, name in row.fixups:
                if name not in symbols:
                    raise LinkError(f"{row.where}: undefined symbol {name!r}")
                target_section, target_offset, _ = symbols[name]
                displacement = bases[target_section] + target_offset - (address + offset + width)
                try:
                    data[offset:offset + width] = displacement.to_bytes(width, "little", signed=True)
                except OverflowError:
                    raise LinkError(f"{row.where}: rel{width * 8} to {name!r} "
                                    f"out of range ({displacement:+d})") from None
                comment += f" {'@' if width == 4 else '%'}{name}"
            emit(address, data, comment)
    return "\n".join(lines) + "\n"


def main():
    try:
        output = render(graph_sources(ROOT))
        path = ROOT / "bin" / "pi-zero.hex"
        path.parent.mkdir(exist_ok=True)
        path.write_text(output, encoding="utf-8")
    except (OSError, ValueError) as exc:
        print(f"link.py: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
