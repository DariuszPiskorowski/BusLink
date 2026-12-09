"""Validate a freshly built BusLink firmware: ELF, raw BIN and Intel HEX.

Checks (standard library only, no toolchain needed):
  * ELF32, little-endian, ARM, executable; entry point == Reset_Handler (Thumb bit set)
  * .isr_vector is the first thing in flash (0x08000000): initial SP == _estack,
    reset vector == entry, every non-zero vector is a Thumb address inside the image
  * flash use (all loadable bytes at their load addresses) and RAM use (.data/.bss/.noinit)
    fit the linker MEMORY regions
  * every Intel HEX record has a valid checksum; record types and EOF are well-formed;
    start address record (if present) == entry
  * HEX contents equal the BIN at the same addresses, the BIN begins at the lowest HEX
    address, and BIN bytes not covered by HEX are gap fill (0x00)
  * BIN equals the image rebuilt from the ELF's loadable segments (physical addresses)

Usage: python tools/ci/verify_firmware.py --elf X.elf --bin X.bin --hex X.hex [--json out.json]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
from dataclasses import dataclass, field

FLASH_BASE, FLASH_SIZE = 0x08000000, 128 * 1024
RAM_BASE, RAM_SIZE = 0x20000000, 64 * 1024
EM_ARM, ET_EXEC, PT_LOAD = 40, 2, 1
SHT_SYMTAB, SHT_NOBITS, SHF_ALLOC = 2, 8, 0x2


class VerifyError(Exception):
    pass


@dataclass
class Section:
    name: str
    type: int
    flags: int
    addr: int
    offset: int
    size: int
    link: int
    entsize: int


@dataclass
class Segment:
    type: int
    offset: int
    vaddr: int
    paddr: int
    filesz: int
    memsz: int


@dataclass
class Elf:
    data: bytes
    entry: int
    machine: int
    etype: int
    sections: list[Section] = field(default_factory=list)
    segments: list[Segment] = field(default_factory=list)
    symbols: dict[str, int] = field(default_factory=dict)

    def section(self, name: str) -> Section:
        for s in self.sections:
            if s.name == name:
                return s
        raise VerifyError(f"ELF has no {name} section")


def parse_elf(data: bytes) -> Elf:
    if data[:4] != b"\x7fELF":
        raise VerifyError("not an ELF file")
    if data[4] != 1 or data[5] != 1:
        raise VerifyError("ELF is not 32-bit little-endian")
    (etype, machine, _ver, entry, phoff, shoff, _flags, _ehsize, phentsize, phnum,
     shentsize, shnum, shstrndx) = struct.unpack_from("<HHIIIIIHHHHHH", data, 16)
    elf = Elf(data, entry, machine, etype)
    for i in range(phnum):
        ptype, off, vaddr, paddr, filesz, memsz, _fl, _al = struct.unpack_from(
            "<IIIIIIII", data, phoff + i * phentsize)
        elf.segments.append(Segment(ptype, off, vaddr, paddr, filesz, memsz))
    raw = [struct.unpack_from("<IIIIIIIIII", data, shoff + i * shentsize) for i in range(shnum)]
    strtab = raw[shstrndx]

    def name_at(table_off: int, idx: int) -> str:
        end = data.index(b"\0", table_off + idx)
        return data[table_off + idx:end].decode()

    for name, stype, flags, addr, off, size, link, _info, _align, entsize in raw:
        elf.sections.append(Section(name_at(strtab[4], name), stype, flags, addr, off, size, link, entsize))
    for s in elf.sections:
        if s.type == SHT_SYMTAB:
            str_off = elf.sections[s.link].offset
            for i in range(s.size // s.entsize):
                st_name, st_value, _sz, _info, _other, _shndx = struct.unpack_from(
                    "<IIIBBH", data, s.offset + i * s.entsize)
                if st_name:
                    elf.symbols.setdefault(name_at(str_off, st_name), st_value)
    return elf


def elf_flash_image(elf: Elf) -> tuple[int, bytes]:
    """Rebuild what `objcopy -O binary` produces: loadable bytes at physical addresses, gaps = 0."""
    chunks = [(seg.paddr, elf.data[seg.offset:seg.offset + seg.filesz])
              for seg in elf.segments if seg.type == PT_LOAD and seg.filesz]
    if not chunks:
        raise VerifyError("ELF has no loadable contents")
    lo = min(a for a, _ in chunks)
    hi = max(a + len(b) for a, b in chunks)
    image = bytearray(hi - lo)
    for addr, blob in chunks:
        image[addr - lo:addr - lo + len(blob)] = blob
    return lo, bytes(image)


def parse_ihex(text: str) -> tuple[dict[int, int], int | None]:
    """Return ({address: byte}, start_linear_address) after checking every record."""
    memory: dict[int, int] = {}
    upper = 0
    start = None
    seen_eof = False
    for lineno, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        if seen_eof:
            raise VerifyError(f"HEX line {lineno}: data after EOF record")
        if not line.startswith(":"):
            raise VerifyError(f"HEX line {lineno}: missing ':'")
        try:
            rec = bytes.fromhex(line[1:])
        except ValueError as exc:
            raise VerifyError(f"HEX line {lineno}: bad hex digits") from exc
        if len(rec) < 5 or len(rec) != rec[0] + 5:
            raise VerifyError(f"HEX line {lineno}: length mismatch")
        if sum(rec) & 0xFF:
            raise VerifyError(f"HEX line {lineno}: checksum mismatch")
        count, offset, rtype, payload = rec[0], (rec[1] << 8) | rec[2], rec[3], rec[4:-1]
        if rtype == 0x00:
            for i, b in enumerate(payload):
                addr = upper + offset + i
                if addr in memory:
                    raise VerifyError(f"HEX line {lineno}: address 0x{addr:08x} written twice")
                memory[addr] = b
        elif rtype == 0x01:
            if count:
                raise VerifyError(f"HEX line {lineno}: EOF record with data")
            seen_eof = True
        elif rtype == 0x02 and count == 2:
            upper = ((payload[0] << 8) | payload[1]) << 4
        elif rtype == 0x04 and count == 2:
            upper = ((payload[0] << 8) | payload[1]) << 16
        elif rtype in (0x03, 0x05) and count == 4:
            start = int.from_bytes(payload, "big")
        else:
            raise VerifyError(f"HEX line {lineno}: unsupported record type {rtype:#04x}/len {count}")
    if not seen_eof:
        raise VerifyError("HEX has no EOF record")
    if not memory:
        raise VerifyError("HEX contains no data")
    return memory, start


def verify(elf_bytes: bytes, bin_bytes: bytes, hex_text: str) -> dict:
    elf = parse_elf(elf_bytes)
    if elf.machine != EM_ARM:
        raise VerifyError(f"ELF machine {elf.machine} is not ARM ({EM_ARM})")
    if elf.etype != ET_EXEC:
        raise VerifyError("ELF is not an executable")

    reset = elf.symbols.get("Reset_Handler")
    estack = elf.symbols.get("_estack")
    if reset is None or estack is None:
        raise VerifyError("Reset_Handler or _estack symbol missing")
    if elf.entry != (reset | 1) and elf.entry != reset:
        raise VerifyError(f"entry 0x{elf.entry:08x} != Reset_Handler 0x{reset:08x}")
    if not elf.entry & 1:
        raise VerifyError("entry point is not a Thumb address")
    if estack != RAM_BASE + RAM_SIZE:
        raise VerifyError(f"_estack 0x{estack:08x} is not the end of RAM")

    vec = elf.section(".isr_vector")
    if vec.addr != FLASH_BASE:
        raise VerifyError(f".isr_vector at 0x{vec.addr:08x}, expected 0x{FLASH_BASE:08x}")
    if vec.size < 16 * 4 or vec.size % 4:
        raise VerifyError(f".isr_vector size {vec.size} is not a vector table")

    base, image = elf_flash_image(elf)
    if base != FLASH_BASE:
        raise VerifyError(f"lowest load address 0x{base:08x} is not flash base")
    if len(image) > FLASH_SIZE:
        raise VerifyError(f"flash image {len(image)} B exceeds {FLASH_SIZE} B")
    vectors = struct.unpack_from(f"<{vec.size // 4}I", image, 0)
    if vectors[0] != estack:
        raise VerifyError(f"initial SP 0x{vectors[0]:08x} != _estack 0x{estack:08x}")
    if vectors[1] != elf.entry:
        raise VerifyError(f"reset vector 0x{vectors[1]:08x} != entry 0x{elf.entry:08x}")
    for i, v in enumerate(vectors[1:], 1):
        if v == 0:
            continue
        if not v & 1:
            raise VerifyError(f"vector {i} 0x{v:08x} is not a Thumb address")
        if not FLASH_BASE <= (v & ~1) < FLASH_BASE + len(image):
            raise VerifyError(f"vector {i} 0x{v:08x} points outside the image")

    ram_used = 0
    for s in elf.sections:
        if s.flags & SHF_ALLOC and RAM_BASE <= s.addr < RAM_BASE + RAM_SIZE:
            if s.addr + s.size > RAM_BASE + RAM_SIZE:
                raise VerifyError(f"{s.name} overflows RAM")
            ram_used = max(ram_used, s.addr + s.size - RAM_BASE)

    if bin_bytes != image:
        raise VerifyError(f"BIN ({len(bin_bytes)} B) differs from the ELF load image ({len(image)} B)")

    memory, start = parse_ihex(hex_text)
    lo, hi = min(memory), max(memory) + 1
    if lo != base:
        raise VerifyError(f"HEX starts at 0x{lo:08x}, BIN base is 0x{base:08x}")
    if hi != base + len(bin_bytes):
        raise VerifyError(f"HEX ends at 0x{hi:08x}, BIN ends at 0x{base + len(bin_bytes):08x}")
    for addr, b in memory.items():
        if bin_bytes[addr - base] != b:
            raise VerifyError(f"HEX/BIN mismatch at 0x{addr:08x}")
    for off, b in enumerate(bin_bytes):
        if b and base + off not in memory:
            raise VerifyError(f"BIN byte at 0x{base + off:08x} not present in HEX")
    if start is not None and start != elf.entry:
        raise VerifyError(f"HEX start address 0x{start:08x} != entry 0x{elf.entry:08x}")

    return {
        "entry": f"0x{elf.entry:08x}",
        "initial_sp": f"0x{vectors[0]:08x}",
        "vector_count": len(vectors),
        "flash_used": len(image),
        "flash_size": FLASH_SIZE,
        "ram_used": ram_used,
        "ram_size": RAM_SIZE,
        "hex_bytes": len(memory),
        "hex_start": None if start is None else f"0x{start:08x}",
        "sha256": {
            "elf": hashlib.sha256(elf_bytes).hexdigest(),
            "bin": hashlib.sha256(bin_bytes).hexdigest(),
            "hex": hashlib.sha256(hex_text.encode("ascii")).hexdigest(),
        },
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--elf", required=True)
    ap.add_argument("--bin", required=True)
    ap.add_argument("--hex", required=True)
    ap.add_argument("--json", help="write the report here")
    args = ap.parse_args(argv)
    with open(args.elf, "rb") as f:
        elf_bytes = f.read()
    with open(args.bin, "rb") as f:
        bin_bytes = f.read()
    with open(args.hex, encoding="ascii") as f:
        hex_text = f.read()
    try:
        report = verify(elf_bytes, bin_bytes, hex_text)
    except VerifyError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    text = json.dumps(report, indent=2)
    print(text)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            f.write(text + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
