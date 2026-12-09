"""Build the BusLink desktop app for Windows with PyInstaller.

  python tools/ci/build_windows.py --arch x64   --onedir   -> dist/BusLink-Windows-x64.zip
  python tools/ci/build_windows.py --arch arm64 --onedir   -> dist/BusLink-Windows-ARM64.zip
  python tools/ci/build_windows.py --arch x64   --onefile  -> dist/BusLink-Portable-x64.exe

The pinned build environment (packaging/windows/requirements-build.txt) and the BusLink
package must already be installed into the running, native interpreter.
"""
from __future__ import annotations

import argparse
import os
import pathlib
import shutil
import subprocess
import sys
import zipfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
ENTRY = ROOT / "packaging" / "windows" / "buslink_gui.py"
ARCH_LABEL = {"x64": "x64", "arm64": "ARM64"}
DOCS = ("LICENSE", "THIRD_PARTY_NOTICES.md")


def pyinstaller(*args: str) -> None:
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--log-level", "WARN", *args]
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True, cwd=ROOT)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--arch", required=True, choices=sorted(ARCH_LABEL))
    form = ap.add_mutually_exclusive_group(required=True)
    form.add_argument("--onedir", action="store_true")
    form.add_argument("--onefile", action="store_true")
    ap.add_argument("--out", default=str(ROOT / "dist"))
    args = ap.parse_args(argv)
    if sys.platform != "win32":
        raise SystemExit("ERROR: Windows bundles are built on Windows runners only")

    out = pathlib.Path(args.out)
    work = ROOT / "build" / f"pyinstaller-{args.arch}-{'onefile' if args.onefile else 'onedir'}"
    shutil.rmtree(work, ignore_errors=True)
    out.mkdir(parents=True, exist_ok=True)
    data = [f"--add-data={ROOT / d}{os.pathsep}." for d in DOCS]
    common = ["--windowed", "--paths", str(ROOT / "tools" / "ci"), "--distpath", str(work / "dist"), "--workpath", str(work / "build"),
              "--specpath", str(work), *data, str(ENTRY)]

    if args.onefile:
        if args.arch != "x64":
            raise SystemExit("ERROR: only the x64 portable onefile is defined")
        name = "BusLink-Portable-x64"
        pyinstaller("--onefile", "--name", name, *common)
        target = out / f"{name}.exe"
        shutil.copy2(work / "dist" / f"{name}.exe", target)
    else:
        pyinstaller("--onedir", "--name", "BusLink", *common)
        bundle = work / "dist" / "BusLink"
        target = out / f"BusLink-Windows-{ARCH_LABEL[args.arch]}.zip"
        if target.exists():
            target.unlink()
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as zf:
            for path in sorted(bundle.rglob("*")):
                if path.is_file():
                    zf.write(path, pathlib.Path("BusLink") / path.relative_to(bundle))
        shutil.rmtree(out / f"BusLink-{args.arch}", ignore_errors=True)
        shutil.copytree(bundle, out / f"BusLink-{args.arch}")  # unpacked copy for verification
    print(f"built {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
