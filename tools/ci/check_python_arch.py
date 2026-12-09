"""Fail unless the running Python interpreter is native for the expected machine.

Usage: python tools/ci/check_python_arch.py --expect {x64,arm64}

On Windows this also asks the kernel (IsWow64Process2) for the native machine and
for the machine the current process runs as, so an x64 Python emulated on an
ARM64 host is rejected.
"""
from __future__ import annotations

import argparse
import json
import platform
import struct
import sys
import sysconfig

IMAGE_FILE_MACHINE = {0x0000: "unknown", 0x014C: "x86", 0x8664: "x64", 0xAA64: "arm64"}
MACHINE_ALIASES = {"amd64": "x64", "x86_64": "x64", "arm64": "arm64", "aarch64": "arm64"}
SYSCONFIG_PLATFORM = {"x64": {"win-amd64", "linux-x86_64"}, "arm64": {"win-arm64", "linux-aarch64"}}


def windows_machines() -> tuple[str, str]:
    """Return (process_machine, native_machine) using IsWow64Process2."""
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    fn = kernel32.IsWow64Process2
    fn.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.USHORT), ctypes.POINTER(wintypes.USHORT)]
    fn.restype = wintypes.BOOL
    process, native = wintypes.USHORT(), wintypes.USHORT()
    if not fn(kernel32.GetCurrentProcess(), ctypes.byref(process), ctypes.byref(native)):
        raise OSError(ctypes.get_last_error(), "IsWow64Process2 failed")
    native_name = IMAGE_FILE_MACHINE.get(native.value, hex(native.value))
    # process == IMAGE_FILE_MACHINE_UNKNOWN means "not WOW64". That alone does not rule out
    # x64-on-ARM64 emulation, so the interpreter's own build platform decides the process machine.
    if process.value != 0:
        process_name = IMAGE_FILE_MACHINE.get(process.value, hex(process.value))
    else:
        process_name = {"win-amd64": "x64", "win-arm64": "arm64", "win32": "x86"}.get(
            sysconfig.get_platform(), sysconfig.get_platform())
    return process_name, native_name


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--expect", required=True, choices=sorted(SYSCONFIG_PLATFORM))
    args = ap.parse_args(argv)

    report = {
        "python": sys.version,
        "executable": sys.executable,
        "pointer_bits": struct.calcsize("P") * 8,
        "platform_machine": platform.machine(),
        "sysconfig_platform": sysconfig.get_platform(),
    }
    problems = []
    if report["pointer_bits"] != 64:
        problems.append("interpreter is not 64-bit")
    if report["sysconfig_platform"] not in SYSCONFIG_PLATFORM[args.expect]:
        problems.append(f"sysconfig platform {report['sysconfig_platform']!r} is not {args.expect}")
    if sys.platform == "win32":
        process, native = windows_machines()
        report["process_machine"], report["native_machine"] = process, native
        if process != args.expect:
            problems.append(f"process machine {process} != {args.expect}")
        if native != args.expect:
            problems.append(f"native OS machine {native} != {args.expect}")
    else:
        machine = MACHINE_ALIASES.get(platform.machine().lower(), platform.machine())
        if machine != args.expect:
            problems.append(f"platform.machine() {platform.machine()!r} is not {args.expect}")

    print(json.dumps(report, indent=2))
    for problem in problems:
        print(f"ERROR: {problem}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
