"""A stand-in for GNU dlltool, only as much of it as rustc uses (Python standard library only).

The `windows` crates import Windows functions with `raw-dylib`. On the x86_64-pc-windows-gnu toolchain rustc then
makes an import library by running `dlltool -d <def> -D <dll> -l <out> ...`. The dlltool in rustup's MinGW
component needs binutils' assembler (`as`) for that, which rustup does not ship, so the build fails with
"dlltool.exe: CreateProcess". This script writes the kind of import library GNU dlltool writes (the "long" format:
a head object with the import descriptor, one object per function, a tail object with the list terminators and
the DLL's name), with no assembler. tools/gnu.py points rustc at it, for windows-gnu builds only
(CARGO_ENCODED_RUSTFLAGS=-Cdlltool=<this folder>/dlltool.cmd, a .cmd because rustc runs dlltool as a program).
A plain `cargo` command, MSVC builds and builds for other systems do not use it.

    python app-rs/tools/dlltool.py -d kernel32.def -D kernel32.dll -l libkernel32.a -m i386:x86-64

Only x86-64 is supported.
"""
from __future__ import annotations

import hashlib
import struct
import sys

MACHINE_AMD64 = 0x8664
REL_ADDR32NB, REL_REL32 = 3, 4
EXTERNAL, STATIC = 2, 3
TEXT = 0x6030_0020   # code, 4-byte aligned, execute + read
DATA2 = 0xC020_0040  # initialized data, 2-byte aligned, read + write
DATA4 = 0xC030_0040
DATA8 = 0xC040_0040


class Obj:
    """A COFF object file: sections (name, flags, data, relocations) and symbols."""

    def __init__(self):
        self.sections: list[list] = []   # [name, flags, data, [(offset, symbol, type)]]
        self.symbols: list[tuple] = []   # (name, section (1-based, 0 = undefined), class, is_function)

    def section(self, name: str, flags: int, data: bytes) -> int:
        self.sections.append([name, flags, data, []])
        return len(self.sections)

    def symbol(self, name: str, section: int, cls: int, func: bool = False) -> int:
        self.symbols.append((name, section, cls, func))
        return len(self.symbols) - 1

    def reloc(self, section: int, offset: int, symbol: int, kind: int) -> None:
        self.sections[section - 1][3].append((offset, symbol, kind))

    def globals(self) -> list[str]:
        return [s[0] for s in self.symbols if s[1] > 0 and s[2] == EXTERNAL]

    def to_bytes(self) -> bytes:
        pos = 20 + 40 * len(self.sections)
        layout = []
        for _, _, data, relocs in self.sections:
            data_at = pos if data else 0
            pos += len(data)
            rel_at = pos if relocs else 0
            pos += 10 * len(relocs)
            layout.append((data_at, rel_at))
        out = bytearray(struct.pack("<HHIIIHH", MACHINE_AMD64, len(self.sections), 0, pos, len(self.symbols), 0, 0))
        for (name, flags, data, relocs), (data_at, rel_at) in zip(self.sections, layout):
            out += struct.pack("<8sIIIIIIHHI", name.encode(), 0, 0, len(data), data_at, rel_at, 0, len(relocs), 0, flags)
        for _, _, data, relocs in self.sections:
            out += data
            for offset, symbol, kind in relocs:
                out += struct.pack("<IIH", offset, symbol, kind)
        strings = bytearray()
        for name, section, cls, func in self.symbols:
            raw = name.encode()
            if len(raw) <= 8:
                head = raw.ljust(8, b"\0")
            else:
                head = struct.pack("<II", 0, 4 + len(strings))
                strings += raw + b"\0"
            out += head + struct.pack("<IhHBB", 0, section, 0x20 if func else 0, cls, 0)
        out += struct.pack("<I", 4 + len(strings)) + strings
        return bytes(out)


def parse_def(text: str) -> list[dict]:
    exports = []
    for line in text.splitlines():
        line = line.split(";")[0].strip()
        if not line or line == "EXPORTS" or line.startswith(("LIBRARY", "NAME ")):
            continue
        words = line.split()
        e = {"name": words[0].split("=")[0], "ordinal": None, "noname": False, "data": False}
        rest = iter(words[1:])
        for w in rest:
            if w.startswith("@"):
                n = w[1:] or next(rest, "")
                e["ordinal"] = int(n) if n.isdigit() else None
            elif w == "NONAME":
                e["noname"] = True
            elif w in ("DATA", "CONSTANT"):
                e["data"] = True
        if e["name"]:
            exports.append(e)
    return exports


def head(label: str) -> Obj:
    o = Obj()
    idata2 = o.section(".idata$2", DATA4, bytes(20))
    idata5 = o.section(".idata$5", DATA8, b"")
    idata4 = o.section(".idata$4", DATA8, b"")
    o.symbol(f"_head_{label}", idata2, EXTERNAL)
    hname = o.symbol("hname", idata4, STATIC)
    fthunk = o.symbol("fthunk", idata5, STATIC)
    iname = o.symbol(f"__{label}_iname", 0, EXTERNAL)
    o.reloc(idata2, 0, hname, REL_ADDR32NB)    # the import lookup table
    o.reloc(idata2, 12, iname, REL_ADDR32NB)   # the DLL's name
    o.reloc(idata2, 16, fthunk, REL_ADDR32NB)  # the import address table
    return o


def tail(label: str, dll: str) -> Obj:
    o = Obj()
    o.section(".idata$4", DATA8, bytes(8))
    o.section(".idata$5", DATA8, bytes(8))
    idata7 = o.section(".idata$7", DATA4, dll.encode() + b"\0")
    o.symbol(f"__{label}_iname", idata7, EXTERNAL)
    return o


def member(label: str, e: dict) -> Obj:
    o = Obj()
    text = 0 if e["data"] else o.section(".text", TEXT, b"\xff\x25\0\0\0\0\x90\x90")  # jmp *__imp_name(%rip)
    idata7 = o.section(".idata$7", DATA4, bytes(4))
    by_name = not (e["noname"] and e["ordinal"] is not None)
    thunk = bytes(8) if by_name else struct.pack("<Q", (1 << 63) | e["ordinal"])
    idata5 = o.section(".idata$5", DATA8, thunk)
    idata4 = o.section(".idata$4", DATA8, thunk)
    if text:
        o.symbol(e["name"], text, EXTERNAL, func=True)
    imp = o.symbol(f"__imp_{e['name']}", idata5, EXTERNAL)
    headsym = o.symbol(f"_head_{label}", 0, EXTERNAL)
    if text:
        o.reloc(text, 2, imp, REL_REL32)
    o.reloc(idata7, 0, headsym, REL_ADDR32NB)  # pulls in the import descriptor
    if by_name:
        hint_name = struct.pack("<H", e["ordinal"] or 0) + e["name"].encode() + b"\0"
        if len(hint_name) % 2:
            hint_name += b"\0"
        idata6 = o.section(".idata$6", DATA2, hint_name)
        sym6 = o.symbol(".idata$6", idata6, STATIC)
        o.reloc(idata5, 0, sym6, REL_ADDR32NB)
        o.reloc(idata4, 0, sym6, REL_ADDR32NB)
    return o


def ar_header(name: str, size: int, mode: str) -> bytes:
    return f"{name:<16}{'0':<12}{'0':<6}{'0':<6}{mode:<8}{size:<10}`\n".encode()


def archive(objects: list[tuple[str, Obj]]) -> bytes:
    """A GNU archive with a symbol index. Member names are at most 15 characters (no long-name table)."""
    members = [(name, o.to_bytes(), o.globals()) for name, o in objects]
    nsyms = sum(len(m[2]) for m in members)
    names = b"".join(s.encode() + b"\0" for m in members for s in m[2])
    map_size = 4 + 4 * nsyms + len(names)
    offset = 8 + 60 + map_size + map_size % 2
    offsets = []
    for _, data, _ in members:
        offsets.append(offset)
        offset += 60 + len(data) + len(data) % 2
    out = bytearray(b"!<arch>\n") + ar_header("/", map_size, "0") + struct.pack(">I", nsyms)
    for (_, _, syms), at in zip(members, offsets):
        out += struct.pack(">I", at) * len(syms)
    out += names + (b"\n" if map_size % 2 else b"")
    for name, data, _ in members:
        out += ar_header(name + "/", len(data), "644") + data + (b"\n" if len(data) % 2 else b"")
    return bytes(out)


def build(def_text: str, dll: str, out_name: str) -> bytes:
    # a label of its own per library: several crates each bring an import library for the same DLL
    clean = "".join(c if c.isascii() and c.isalnum() else "_" for c in dll)
    digest = hashlib.sha256(out_name.encode()).hexdigest()
    label = f"{clean}_{digest[:16]}"
    # GNU ld sorts the .idata$ sections by archive, then by member name, and rustc may pack the import libraries
    # of several DLLs into one archive (the crate's rlib). So every library's members get a prefix of their own and
    # sort as head, functions, tail: <p>h.o < <p>s000001.o < <p>t.o.
    p = digest[:6]
    objects = [(f"{p}h.o", head(label))]
    objects += [(f"{p}s{n:06d}.o", member(label, e)) for n, e in enumerate(parse_def(def_text), 1)]
    objects.append((f"{p}t.o", tail(label, dll)))
    return archive(objects)


def main(argv: list[str]) -> int:
    opts: dict[str, str] = {}
    takes = {"-d": "def", "--input-def": "def", "-D": "dll", "--dllname": "dll", "-l": "lib", "--output-lib": "lib",
             "-m": "machine", "--machine": "machine", "-f": "", "--as-flags": "", "--temp-prefix": "", "-S": "", "--as": ""}
    i = 0
    while i < len(argv):
        key = takes.get(argv[i])
        if key is not None and i + 1 < len(argv):
            if key:
                opts[key] = argv[i + 1]
            i += 1
        i += 1
    if opts.get("machine", "i386:x86-64") != "i386:x86-64":
        print(f"dlltool.py: only i386:x86-64 is supported, not {opts['machine']}", file=sys.stderr)
        return 1
    missing = [k for k in ("def", "dll", "lib") if k not in opts]
    if missing:
        print(f"dlltool.py: missing {', '.join(missing)}", file=sys.stderr)
        return 1
    with open(opts["def"], encoding="utf-8") as f:
        text = f.read()
    with open(opts["lib"], "wb") as f:
        f.write(build(text, opts["dll"], opts["lib"]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
