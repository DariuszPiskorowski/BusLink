"""Probe the installed `buslink` CLI against the built-in simulator (sim://).

Runs the real console script found on PATH (not the source tree) and checks its output.
Usage: python tools/ci/sim_probe.py [--exe buslink]
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys


def run(exe: str, *args: str) -> str:
    cmd = [exe, *args]
    print("+", " ".join(cmd), flush=True)
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    out = proc.stdout + proc.stderr
    print(out, flush=True)
    if proc.returncode != 0:
        raise SystemExit(f"ERROR: {' '.join(cmd)} exited with {proc.returncode}")
    return out


def expect(text: str, needle: str, what: str) -> None:
    if needle not in text:
        raise SystemExit(f"ERROR: {what}: {needle!r} not found in output")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--exe", default="buslink")
    args = ap.parse_args(argv)
    exe = shutil.which(args.exe)
    if exe is None:
        raise SystemExit(f"ERROR: {args.exe!r} is not on PATH; install the host package first")

    out = run(exe, "ports")
    expect(out, "sim://", "ports lists the simulator")

    out = run(exe, "info")
    expect(out, "BusLink Simulator", "info name")
    expect(out, "protocol   v1", "info protocol version")

    out = run(exe, "dump", "-b", "500k", "-n", "5", "-t", "10")
    expect(out, "5 frames", "dump frame count")

    # --wait is in seconds: listen briefly for the simulated ECU reply
    out = run(exe, "send", "7DF#02010C0000000000", "-w", "0.5")
    expect(out, "TX       7DF", "send echoes the transmitted frame")
    expect(out, "RX       7E8  [8]  04 41 0C", "simulated ECU answers the OBD-II request")

    run(exe, "stats")
    print("simulator probe OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
