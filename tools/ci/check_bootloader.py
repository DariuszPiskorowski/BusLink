"""Check that the installed PyInstaller ships a native bootloader for this interpreter.

Usage: python tools/ci/check_bootloader.py --expect {x64,arm64}

PyInstaller selects its bootloader from PyInstaller/bootloader/<PLATFORM>/, where PLATFORM
is the top-level `PyInstaller.PLATFORM` (e.g. "Windows-64bit-intel", "Windows-64bit-arm").
The windowed bootloader runw.exe (used for the GUI bundles) must exist there and be a PE
image for the expected machine; run.exe is checked too when it is shipped.
"""
from __future__ import annotations

import argparse
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from verify_windows_bundle import pe_machine  # noqa: E402

REQUIRED = ("runw.exe",)
OPTIONAL = ("run.exe",)


def pyinstaller_platform(package) -> str:
    """Return the platform name PyInstaller itself uses to select the bootloader."""
    platform = getattr(package, "PLATFORM", None)
    if not platform:
        raise RuntimeError("PyInstaller.PLATFORM is not defined; unsupported PyInstaller version")
    return platform


def check_loaders(folder: pathlib.Path, expect: str) -> tuple[dict[str, str], list[str]]:
    """Return ({loader: machine}, [problems]) for the bootloaders in `folder`."""
    machines: dict[str, str] = {}
    bad: list[str] = []
    if not folder.is_dir():
        return machines, [f"bootloader directory {folder} does not exist"]
    for name in REQUIRED + OPTIONAL:
        loader = folder / name
        if not loader.is_file():
            if name in REQUIRED:
                bad.append(f"{name} missing in {folder}")
            continue
        machine = pe_machine(loader.read_bytes())
        machines[name] = str(machine)
        if machine != expect:
            bad.append(f"{name} is {machine}, expected {expect}")
    return machines, bad


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--expect", required=True, choices=["x64", "arm64"])
    args = ap.parse_args(argv)

    import PyInstaller

    try:
        platform = pyinstaller_platform(PyInstaller)
    except RuntimeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    folder = pathlib.Path(PyInstaller.__file__).parent / "bootloader" / platform
    print(f"PyInstaller {PyInstaller.__version__}, platform {platform}, bootloader {folder}")
    machines, bad = check_loaders(folder, args.expect)
    for name, machine in machines.items():
        print(f"  {name}: {machine}")
    for item in bad:
        print(f"ERROR: {item}", file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
