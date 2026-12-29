"""Refuse to upload anything that is not cleared for publication.

Windows application binaries (Qt/PySide6 bundles) must not be uploaded as public artifacts
until an LGPL-compliant bundle has been approved (see docs/ci.md, "Windows binaries policy").
The distinct owner-only unpublished draft workflow has its own strict checks and never uses
this public artifact guard to approve binary uploads.
This guard runs right before every upload step and fails if the directory to be uploaded
contains executables, libraries, archives or installers.

Usage: python tools/ci/check_upload_policy.py DIR [--allow-firmware]
  --allow-firmware  also accept firmware images (.elf/.bin/.hex), but only when every image
                    is listed with its SHA-256 in an approved firmware-license-review.json
                    (written by tools/ci/check_firmware_licenses.py) in the same directory
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import sys

ALLOWED = {".json", ".txt", ".md", ".sha256", ".log", ".xml"}
FIRMWARE = {".elf", ".bin", ".hex"}
REVIEW_FILE = "firmware-license-review.json"
ALLOWED_NAMES = {"LICENSE"}
MAGIC = {b"MZ": "PE executable", b"PK": "ZIP archive", b"\x7fE": "ELF (checked separately)"}


def problems(root: pathlib.Path, allow_firmware: bool) -> list[str]:
    allowed = ALLOWED | (FIRMWARE if allow_firmware else set())
    found = []
    files = [p for p in root.rglob("*") if p.is_file()]
    if not files:
        found.append(f"{root}: nothing to upload")
    for path in files:
        rel = path.relative_to(root)
        suffix = path.suffix.lower()
        if suffix not in allowed and path.name not in ALLOWED_NAMES:
            found.append(f"{rel}: file type {suffix or '(none)'} is not cleared for upload")
            continue
        with open(path, "rb") as f:
            head = f.read(2)
        kind = MAGIC.get(head)
        if kind and not (allow_firmware and suffix == ".elf" and head == b"\x7fE"):
            found.append(f"{rel}: content is a {kind}")
        if allow_firmware and suffix in FIRMWARE:
            found.extend(firmware_review_problems(path, rel))
    return found


def firmware_review_problems(image: pathlib.Path, rel: pathlib.Path) -> list[str]:
    review = image.parent / REVIEW_FILE
    try:
        record = json.loads(review.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return [f"{rel}: no readable {REVIEW_FILE} next to the firmware image"]
    if record.get("status") != "approved":
        return [f"{rel}: {REVIEW_FILE} is not approved"]
    expected = record.get("images", {}).get(image.name)
    if expected is None:
        return [f"{rel}: not listed in {REVIEW_FILE}"]
    if hashlib.sha256(image.read_bytes()).hexdigest() != expected:
        return [f"{rel}: SHA-256 differs from {REVIEW_FILE}"]
    return []


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("directory", type=pathlib.Path)
    ap.add_argument("--allow-firmware", action="store_true")
    args = ap.parse_args(argv)
    found = problems(args.directory, args.allow_firmware)
    for item in found:
        print(f"ERROR: {item}", file=sys.stderr)
    if not found:
        print(f"upload policy OK: {args.directory}")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
