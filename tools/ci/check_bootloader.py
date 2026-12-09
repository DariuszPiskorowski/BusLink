"""Check that the installed PyInstaller ships a native bootloader for this interpreter.

Usage: python tools/ci/check_bootloader.py --expect {x64,arm64}
"""
from __future__ import annotations

import argparse
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from verify_windows_bundle import pe_machine  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--expect", required=True, choices=["x64", "arm64"])
    args = ap.parse_args(argv)

    import PyInstaller
    from PyInstaller import compat

    folder = pathlib.Path(PyInstaller.__file__).parent / "bootloader" / compat.PLATFORM
    print(f"PyInstaller {PyInstaller.__version__}, platform {compat.PLATFORM}, bootloader {folder}")
    loaders = [folder / name for name in ("run.exe", "runw.exe")]
    bad = []
    for loader in loaders:
        if not loader.is_file():
            bad.append(f"{loader.name} missing")
            continue
        machine = pe_machine(loader.read_bytes())
        print(f"  {loader.name}: {machine}")
        if machine != args.expect:
            bad.append(f"{loader.name} is {machine}, expected {args.expect}")
    for item in bad:
        print(f"ERROR: {item}", file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
