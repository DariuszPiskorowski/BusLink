"""Verify a Windows BusLink bundle and write validation metadata (no binaries).

  python tools/ci/verify_windows_bundle.py --machine arm64 --onedir dist/BusLink-arm64 \
      --artifact dist/BusLink-Windows-ARM64.zip --smoke --json out/meta.json
  python tools/ci/verify_windows_bundle.py --machine x64 --onefile dist/BusLink-Portable-x64.exe \
      --artifact dist/BusLink-Portable-x64.exe --smoke --json out/meta.json

Checks:
  * every PE file (EXE/DLL/PYD, also files starting with "MZ") has the expected COFF machine
    (onefile: the embedded binaries are read from the PyInstaller archive)
  * the Qt platform plugin for Windows is bundled
  * --smoke: run the packaged application offscreen and require successful simulator
    connection, frame reception and clean shutdown
  * SHA-256 and size of the artifact, plus a per-file manifest for onedir bundles
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import struct
import subprocess
import sys
import tempfile
import zipfile

MACHINES = {0x014C: "x86", 0x8664: "x64", 0xAA64: "arm64", 0x01C4: "arm"}
PE_SUFFIXES = (".exe", ".dll", ".pyd")


class VerifyError(Exception):
    pass


def pe_machine(data: bytes) -> str | None:
    """Return the COFF machine of a PE image, or None if `data` is not a PE image."""
    if len(data) < 0x40 or data[:2] != b"MZ":
        return None
    (pe_off,) = struct.unpack_from("<I", data, 0x3C)
    if pe_off + 6 > len(data) or data[pe_off:pe_off + 4] != b"PE\0\0":
        return None
    (machine,) = struct.unpack_from("<H", data, pe_off + 4)
    return MACHINES.get(machine, hex(machine))


def sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_binaries(items, expected: str) -> dict:
    """items: iterable of (name, bytes). Returns counts per machine; raises on mismatch."""
    counts: dict[str, int] = {}
    wrong = []
    for name, data in items:
        machine = pe_machine(data)
        if machine is None:
            if name.lower().endswith(PE_SUFFIXES):
                wrong.append(f"{name}: not a PE image")
            continue
        counts[machine] = counts.get(machine, 0) + 1
        if machine != expected:
            wrong.append(f"{name}: {machine}")
    if wrong:
        raise VerifyError(f"binaries not built for {expected}:\n  " + "\n  ".join(wrong))
    if not counts:
        raise VerifyError("no PE binaries found")
    return counts


def onedir_items(root: pathlib.Path):
    for path in sorted(root.rglob("*")):
        if path.is_file():
            with open(path, "rb") as f:
                head = f.read(2)
            if head == b"MZ" or path.suffix.lower() in PE_SUFFIXES:
                yield str(path.relative_to(root)), path.read_bytes()


def onefile_items(exe: pathlib.Path):
    from PyInstaller.archive.readers import CArchiveReader

    reader = CArchiveReader(str(exe))
    toc = reader.toc
    names = list(toc.keys()) if isinstance(toc, dict) else [entry[-1] for entry in toc]
    yield exe.name, exe.read_bytes()
    found = 0
    for name in names:
        if name.lower().endswith((".dll", ".pyd")):
            found += 1
            yield name, reader.extract(name)
    if not found:
        raise VerifyError("onefile archive lists no DLL/PYD entries")


def onefile_names(exe: pathlib.Path) -> list[str]:
    from PyInstaller.archive.readers import CArchiveReader

    toc = CArchiveReader(str(exe)).toc
    return sorted(toc.keys()) if isinstance(toc, dict) else sorted(entry[-1] for entry in toc)


def gui_smoke(exe: pathlib.Path, timeout: float) -> dict:
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    result = subprocess.run(
        [str(exe.resolve()), "--ci-gui-smoke"], env=env, timeout=timeout, check=False
    )
    if result.returncode:
        raise VerifyError(f"{exe.name} GUI smoke exited with code {result.returncode}")
    return {"platform": "offscreen", "result": "passed"}


def smoke_zip(artifact: pathlib.Path, timeout: float) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        with zipfile.ZipFile(artifact) as archive:
            archive.extractall(tmp)
        return gui_smoke(pathlib.Path(tmp) / "BusLink" / "BusLink.exe", timeout)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--machine", required=True, choices=["x64", "arm64"])
    form = ap.add_mutually_exclusive_group(required=True)
    form.add_argument("--onedir", type=pathlib.Path)
    form.add_argument("--onefile", type=pathlib.Path)
    ap.add_argument("--artifact", type=pathlib.Path, required=True, help="ZIP or EXE to hash")
    ap.add_argument("--smoke", action="store_true")
    ap.add_argument("--smoke-timeout", type=float, default=90.0)
    ap.add_argument("--json", type=pathlib.Path)
    args = ap.parse_args(argv)

    meta: dict = {"form": "onedir" if args.onedir else "onefile", "expected_machine": args.machine,
                  "artifact": args.artifact.name, "size": args.artifact.stat().st_size,
                  "sha256": sha256_file(args.artifact)}
    try:
        if args.onedir:
            meta["pe_machines"] = check_binaries(onedir_items(args.onedir), args.machine)
            files = sorted(p for p in args.onedir.rglob("*") if p.is_file())
            meta["files"] = [{"path": str(p.relative_to(args.onedir)).replace("\\", "/"),
                              "size": p.stat().st_size, "sha256": sha256_file(p)} for p in files]
            names = [f["path"].lower() for f in meta["files"]]
        else:
            exe = args.onefile
            meta["pe_machines"] = check_binaries(onefile_items(args.onefile), args.machine)
            meta["archive_entries"] = onefile_names(args.onefile)
            names = [n.replace("\\", "/").lower() for n in meta["archive_entries"]]
        if not any(n.endswith("platforms/qwindows.dll") for n in names):
            raise VerifyError("Qt platform plugin platforms/qwindows.dll is not bundled")
        for doc in ("license", "third_party_notices.md"):
            if not any(n.endswith(doc) for n in names):
                raise VerifyError(f"{doc} is not bundled")
        if args.smoke:
            meta["gui_smoke"] = (smoke_zip(args.artifact, args.smoke_timeout) if args.onedir
                                 else gui_smoke(exe, args.smoke_timeout))
    except (VerifyError, subprocess.TimeoutExpired) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    text = json.dumps(meta, indent=2)
    print(json.dumps({k: v for k, v in meta.items() if k not in ("files", "archive_entries")}, indent=2))
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
