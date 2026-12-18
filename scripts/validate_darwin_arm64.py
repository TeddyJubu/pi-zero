#!/usr/bin/env python3
"""Validate the exact unsigned ARM64 Mach-O layout emitted by the linker."""

import argparse
from pathlib import Path
import struct


PAGE = 0x4000
TEXT_BASE = 0x100000000
ENTRY = 0x400
LINKEDIT_SIZE = 64
HEADER = struct.Struct("<8I")
COMMAND = struct.Struct("<2I")
SEGMENT = struct.Struct("<16s4Q4I")
SECTION = struct.Struct("<16s16s2Q8I")


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _round_page(size):
    return (size + PAGE - 1) & -PAGE


def _segment(name, addr, vm_size, file_offset, file_size, prot, sections=0):
    return SEGMENT.pack(name, addr, vm_size, file_offset, file_size,
                        prot, prot, sections, 0)


def _section(name, segment, addr, size, offset, align, flags):
    return SECTION.pack(name, segment, addr, size, offset, align,
                        0, 0, flags, 0, 0, 0)


def _layout(image):
    _require(len(image) >= HEADER.size, "truncated Mach-O header")
    magic, cpu, subtype, filetype, ncmds, cmd_bytes, flags, reserved = (
        HEADER.unpack_from(image)
    )
    _require((magic, cpu, subtype, filetype, ncmds, flags, reserved) ==
             (0xFEEDFACF, 0x0100000C, 0, 2, 12, 0x00200085, 0),
             "unexpected Mach-O header")
    pos = HEADER.size
    commands_end = pos + cmd_bytes
    _require(commands_end <= min(len(image), ENTRY),
             "load commands exceed the file or overlap __text")

    def take(cmd, payload_size, name):
        nonlocal pos
        size = COMMAND.size + payload_size
        _require(pos + size <= commands_end, f"truncated {name} command")
        _require(COMMAND.unpack_from(image, pos) == (cmd, size),
                 f"expected {name} command of size {size} at {pos:#x}")
        body = image[pos + COMMAND.size:pos + size]
        pos += size
        return body

    def expect(cmd, payload, name):
        _require(take(cmd, len(payload), name) == payload,
                 f"unexpected {name} fields")

    expect(0x19, _segment(b"__PAGEZERO", 0, TEXT_BASE, 0, 0, 0), "__PAGEZERO")

    text = take(0x19, SEGMENT.size + SECTION.size, "__TEXT")
    text_vm_size = SEGMENT.unpack_from(text)[2]
    code_size = SECTION.unpack_from(text, SEGMENT.size)[3]
    file_end = text_vm_size + LINKEDIT_SIZE
    _require(file_end == len(image), "file must end immediately after __LINKEDIT")
    _require(file_end <= 0xFFFFFFFF, "end-of-file offset cannot fit in LC_SYMTAB")
    _require(text_vm_size >= PAGE and text_vm_size % PAGE == 0,
             "__TEXT size must be a positive multiple of 16 KiB")
    _require(code_size > 0 and code_size % 4 == 0 and ENTRY + code_size <= text_vm_size,
             "__text must contain whole ARM64 instructions and fit in __TEXT")
    # __TEXT may also hold unsectioned rodata, so __text does not tell us
    # where the last used byte of the segment is.
    code_addr = TEXT_BASE + ENTRY
    _require(text == _segment(b"__TEXT", TEXT_BASE, text_vm_size,
                              0, text_vm_size, 5, 1) +
             _section(b"__text", b"__TEXT", code_addr, code_size, ENTRY, 2, 0x80000400),
             "unexpected __TEXT or __text fields")

    data = take(0x19, SEGMENT.size + SECTION.size, "__DATA")
    bss_size = SECTION.unpack_from(data, SEGMENT.size)[3]
    data_addr = TEXT_BASE + text_vm_size
    data_vm_size = _round_page(bss_size)
    linkedit_addr = data_addr + data_vm_size
    _require(linkedit_addr + PAGE <= 1 << 64, "segment VM range overflows")
    _require(data == _segment(b"__DATA", data_addr, data_vm_size, 0, 0, 3, 1) +
             _section(b"__bss", b"__DATA", data_addr, bss_size, 0, 14, 1),
             "unexpected __DATA or __bss fields")

    expect(0x19, _segment(b"__LINKEDIT", linkedit_addr, PAGE, text_vm_size,
                          LINKEDIT_SIZE, 1), "__LINKEDIT")
    expect(0x80000034, struct.pack("<2I", text_vm_size, 56), "LC_DYLD_CHAINED_FIXUPS")
    expect(0x80000033, struct.pack("<2I", text_vm_size + 56, 8), "LC_DYLD_EXPORTS_TRIE")
    expect(0xE, struct.pack("<I20s", 12, b"/usr/lib/dyld"), "LC_LOAD_DYLINKER")
    expect(0xC, struct.pack("<4I32s", 24, 2, 0x054F0000, 0x10000,
                            b"/usr/lib/libSystem.B.dylib"), "LC_LOAD_DYLIB")
    expect(0x32, struct.pack("<4I", 1, 0xE0000, 0xE0000, 0), "LC_BUILD_VERSION")
    expect(0x80000028, struct.pack("<2Q", ENTRY, 0), "LC_MAIN")
    expect(0x2, struct.pack("<4I", file_end, 0, file_end, 0), "LC_SYMTAB")
    expect(0xB, bytes(72), "LC_DYSYMTAB")
    _require(pos == commands_end, "sizeofcmds does not match the 12 commands")

    fixups = (struct.pack("<7I", 0, 32, 56, 56, 0, 1, 0).ljust(32, b"\0") +
              struct.pack("<5I", 4, 0, 0, 0, 0) + bytes(4))
    _require(image[text_vm_size:text_vm_size + 56] == fixups,
             "unexpected chained fixups payload")
    _require(image[text_vm_size + 56:] == bytes(8), "exports trie must be eight zero bytes")
    return code_addr, code_size, text_vm_size, bss_size


def _validate_code(image, code_addr, code_size):
    from capstone import (CS_ARCH_ARM64, CS_GRP_BRANCH_RELATIVE, CS_GRP_CALL,
                          CS_GRP_JUMP, CS_MODE_LITTLE_ENDIAN, Cs)
    from capstone.arm64_const import ARM64_OP_IMM

    decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
    decoder.detail = True
    code_end = code_addr + code_size
    branches = 0
    # Disassemble in aligned chunks to bound Capstone's allocation. With
    # skipdata off, it stops at the first undecodable word in each chunk.
    for off in range(0, code_size, PAGE):
        size = min(PAGE, code_size - off)
        addr = code_addr + off
        next_addr = addr
        for insn in decoder.disasm(image[ENTRY + off:ENTRY + off + size], addr):
            _require(insn.address == next_addr and insn.size == 4 and
                     insn.id != 0 and insn.mnemonic != "udf",
                     f"invalid or undefined ARM64 instruction at {next_addr:#x}")
            next_addr += 4
            # Capstone 5 does not tag BC.cond as a branch in its groups.
            if (insn.mnemonic.startswith("bc.") or
                    any(group in insn.groups for group in
                        (CS_GRP_BRANCH_RELATIVE, CS_GRP_JUMP, CS_GRP_CALL))):
                operands = insn.operands
                # TBZ/TBNZ have both a bit-number immediate and a target;
                # only the last operand is the branch destination.
                if operands and operands[-1].type == ARM64_OP_IMM:
                    target = operands[-1].imm
                    _require(code_addr <= target < code_end and (target - code_addr) % 4 == 0,
                             f"direct branch at {insn.address:#x} targets {target:#x}, "
                             "outside __text or unaligned")
                    branches += 1
        _require(next_addr == addr + size, f"undecodable ARM64 instruction at {next_addr:#x}")
    return branches


def validate(path):
    """Read a packed Mach-O, raise ValueError if invalid, and print a success summary."""
    image = Path(path).read_bytes()
    code_addr, code_size, text_size, bss_size = _layout(image)
    branches = _validate_code(image, code_addr, code_size)
    print(f"{path}: valid ARM64 Mach-O ({len(image):,} bytes, 12 load commands, 16 KiB pages)")
    print(f"  LC_MAIN entryoff={ENTRY:#x}; sole LC_LOAD_DYLIB: /usr/lib/libSystem.B.dylib")
    print(f"  __TEXT: {text_size:,} bytes; __bss: {bss_size:,} bytes; __LINKEDIT: 64 bytes")
    print(f"  Capstone: {code_size // 4:,} instructions, {branches:,} direct branches; "
          "no invalid instructions or bad direct branch targets")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", help="packed, unsigned ARM64 Mach-O binary")
    args = parser.parse_args()
    try:
        validate(args.path)
    except (OSError, ValueError, ImportError) as exc:
        parser.exit(1, f"{args.path}: {exc}\n")
