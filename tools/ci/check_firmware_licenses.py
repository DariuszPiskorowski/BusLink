"""Licence gate for publishing CI-built firmware images as test artifacts.

The images may leave the runner only if they were linked by the toolchain whose runtime
libraries were audited (THIRD_PARTY_NOTICES.md, "Firmware built by CI") and contain
exactly the audited third-party archive members. Anything else fails, so a changed
package or a new library dependency can never be uploaded unreviewed.

  python tools/ci/check_firmware_licenses.py --map build/fw/buslink.map \
      --packages packages.txt --gcc-version 13.2.1 \
      --elf build/fw/buslink.elf --bin build/fw/buslink.bin --hex build/fw/buslink.hex \
      --commit <sha> --json out/firmware/firmware-license-review.json

--packages is the output of
  dpkg-query -W -f='${Package} ${Version}\\n' gcc-arm-none-eabi libnewlib-arm-none-eabi binutils-arm-none-eabi
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import subprocess
import re
import sys

REVIEW_FILE = "firmware-license-review.json"

# Ubuntu 24.04 (Noble) packages whose linked runtime files were audited.
AUDITED_PACKAGES = {
    "gcc-arm-none-eabi": "15:13.2.rel1-2",          # upstream GCC 13.2.1
    "libnewlib-arm-none-eabi": "4.4.0.20231231-2",  # newlib 4.4.0.20231231
}
AUDITED_GCC_VERSION = "13.2.1"

# Third-party archive members the audited build links, with the licence of each source.
AUDITED_MEMBERS = {
    ("libgcc.a", "_aeabi_uldivmod.o"): "GPL-3.0-or-later WITH GCC-exception-3.1 (libgcc, lib1funcs.S/bpabi.S)",
    ("libgcc.a", "_udivmoddi4.o"): "GPL-3.0-or-later WITH GCC-exception-3.1 (libgcc, libgcc2.c)",
    ("libgcc.a", "_dvmd_tls.o"): "GPL-3.0-or-later WITH GCC-exception-3.1 (libgcc, lib1funcs.S)",
    ("libc_nano.a", "libc_a-memset.o"): "newlib COPYING.NEWLIB notice (1), Red Hat (newlib/libc/string/memset.c)",
    ("libc_nano.a", "libc_a-memcpy.o"): "BSD-3-Clause style, ARM Ltd (newlib/libc/machine/arm/memcpy-armv7m.S)",
}
# BusLink's own static library (MIT); any subset of these members may be linked.
ARCHIVE_PACKAGES = {"libgcc.a": "gcc-arm-none-eabi", "libc_nano.a": "libnewlib-arm-none-eabi"}
REPO_ARCHIVE = "libbl_protocol.a"
REPO_ARCHIVE_PATH = "protocol/libbl_protocol.a"
REPO_MEMBERS = {"crc16.c.obj", "cobs.c.obj", "proto.c.obj"}
REPO_OBJECT_DIR = "CMakeFiles/buslink.elf.dir/src/"

MEMBER_LINE = re.compile(r"^(\S+?\.a)\(([^)\s]+)\)")
LOAD_LINE = re.compile(r"^LOAD\s+(\S+)")


class GateError(Exception):
    pass


def parse_map(text: str) -> tuple[set[tuple[str, str, str]], list[str]]:
    """Return ({(archive_path, archive_name, member)}, [LOADed plain object files])."""
    members: set[tuple[str, str, str]] = set()
    objects: list[str] = []
    in_members = False
    saw_section = False
    for line in text.splitlines():
        if line.startswith("Archive member included"):
            in_members, saw_section = True, True
            continue
        if in_members and line and not line[0].isspace():
            m = MEMBER_LINE.match(line)
            if m:
                path = m.group(1).replace("\\", "/")
                members.add((path, path.rsplit("/", 1)[-1], m.group(2)))
            elif not line.startswith(("Archive member", " ")):
                in_members = False  # next top-level section
        m = LOAD_LINE.match(line)
        if m:
            path = m.group(1).replace("\\", "/")
            if not path.endswith(".a") and line.strip() != "LOAD linker stubs":
                objects.append(path)
    if not saw_section:
        raise GateError("linker map has no 'Archive member included' section (was -Map used?)")
    return members, objects


def parse_packages(text: str) -> dict[str, str]:
    packages = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 2:
            packages[parts[0]] = parts[1]
    return packages


def check(map_text: str, packages: dict[str, str], gcc_version: str,
          packaged_archives: dict[str, set[pathlib.Path]]) -> dict:
    errors = []
    for name, version in AUDITED_PACKAGES.items():
        if packages.get(name) != version:
            errors.append(f"package {name} is {packages.get(name)!r}, audited version is {version!r}")
    if gcc_version != AUDITED_GCC_VERSION:
        errors.append(f"arm-none-eabi-gcc {gcc_version!r} != audited {AUDITED_GCC_VERSION!r}")

    members, objects = parse_map(map_text)
    third_party = {(lib, member) for _path, lib, member in members if lib != REPO_ARCHIVE}
    repo = {member for _path, lib, member in members if lib == REPO_ARCHIVE}
    for item in sorted(third_party - set(AUDITED_MEMBERS)):
        errors.append(f"unaudited archive member linked: {item[0]}({item[1]})")
    for item in sorted(set(AUDITED_MEMBERS) - third_party):
        errors.append(f"audited member missing from the link (dependencies changed): {item[0]}({item[1]})")
    for member in sorted(repo - REPO_MEMBERS):
        errors.append(f"unexpected member in {REPO_ARCHIVE}: {member}")
    if not repo:
        errors.append(f"no {REPO_ARCHIVE} members linked")
    for path, lib, _member in members:
        if lib == REPO_ARCHIVE:
            if path != REPO_ARCHIVE_PATH:
                errors.append(f"{REPO_ARCHIVE} not taken from {REPO_ARCHIVE_PATH}: {path}")
        elif lib in ARCHIVE_PACKAGES:
            archive = pathlib.Path(path)
            if not archive.is_absolute() or archive.resolve() not in packaged_archives[lib]:
                errors.append(f"archive outside audited package {ARCHIVE_PACKAGES[lib]}: {path}")
    for obj in objects:
        if not obj.startswith(REPO_OBJECT_DIR) or ".." in pathlib.PurePosixPath(obj).parts:
            errors.append(f"plain object outside the repository build: {obj}")
    if not objects:
        errors.append("no repository object files LOADed")
    if errors:
        raise GateError("\n  ".join(["firmware licence gate failed:", *errors]))

    return {
        "packages": {name: packages[name] for name in sorted(packages)},
        "gcc_version": gcc_version,
        "runtime_archives": sorted({str(pathlib.Path(path).resolve()) for path, lib, _ in members
                                    if lib in ARCHIVE_PACKAGES}),
        "third_party_members": [
            {"archive": lib, "member": member, "licence": AUDITED_MEMBERS[(lib, member)]}
            for lib, member in sorted(third_party)],
        "repository_members": sorted(repo),
        "repository_objects": sorted(objects),
    }


def sha256(path: pathlib.Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--map", type=pathlib.Path, required=True)
    ap.add_argument("--packages", type=pathlib.Path, required=True)
    ap.add_argument("--gcc-version", required=True)
    ap.add_argument("--elf", type=pathlib.Path, required=True)
    ap.add_argument("--bin", type=pathlib.Path, required=True)
    ap.add_argument("--hex", type=pathlib.Path, required=True)
    ap.add_argument("--commit", required=True)
    ap.add_argument("--json", type=pathlib.Path, required=True)
    args = ap.parse_args(argv)
    try:
        packaged_archives = {}
        for archive, package in ARCHIVE_PACKAGES.items():
            package_files = subprocess.check_output(["dpkg-query", "-L", package], text=True)
            packaged_archives[archive] = {
                path.resolve() for line in package_files.splitlines()
                if (path := pathlib.Path(line)).name == archive and path.is_file()
            }
        result = check(args.map.read_text(encoding="utf-8", errors="replace"),
                       parse_packages(args.packages.read_text(encoding="utf-8")), args.gcc_version.strip(),
                       packaged_archives)
    except (GateError, OSError, subprocess.CalledProcessError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    record = {
        "status": "approved",
        "commit": args.commit,
        "basis": "THIRD_PARTY_NOTICES.md, section 'Firmware built by CI (Ubuntu 24.04 Noble)'",
        **result,
        "images": {p.name: sha256(p) for p in (args.elf, args.bin, args.hex)},
    }
    text = json.dumps(record, indent=2)
    print(text)
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
