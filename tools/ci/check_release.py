"""Validate a release request: SemVer, commit binding and version consistency.

  python tools/ci/check_release.py --version 0.1.0 --sha <40-hex> [--head <40-hex>]

* --version must be a SemVer 2.0.0 version (no leading "v").
* --sha must be a full 40-character lowercase commit SHA; --head (the checked-out
  commit) must be identical to it.
* host/pyproject.toml [project].version and buslink.__version__ must equal --version
  (build metadata after "+" is not allowed there).
* CHANGELOG.md must have a "## [<version>]" section.
"""
from __future__ import annotations

import argparse
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
# Official SemVer 2.0.0 regular expression (semver.org).
SEMVER = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-((?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*)(?:\.(?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*))*))?"
    r"(?:\+([0-9a-zA-Z-]+(?:\.[0-9a-zA-Z-]+)*))?$")
SHA = re.compile(r"^[0-9a-f]{40}$")


def pyproject_version(root: pathlib.Path) -> str:
    try:
        import tomllib
    except ModuleNotFoundError:  # Python 3.10
        m = re.search(r'^version\s*=\s*"([^"]+)"', (root / "host" / "pyproject.toml").read_text(), re.M)
        if not m:
            raise ValueError("version not found in host/pyproject.toml")
        return m.group(1)
    with open(root / "host" / "pyproject.toml", "rb") as f:
        return tomllib.load(f)["project"]["version"]


def package_version(root: pathlib.Path) -> str:
    m = re.search(r'^__version__\s*=\s*"([^"]+)"', (root / "host" / "buslink" / "__init__.py").read_text(), re.M)
    if not m:
        raise ValueError("__version__ not found in host/buslink/__init__.py")
    return m.group(1)


def check(version: str, sha: str, head: str | None, root: pathlib.Path = ROOT) -> list[str]:
    errors = []
    if not SEMVER.match(version):
        errors.append(f"{version!r} is not a SemVer 2.0.0 version (use e.g. 1.2.3 or 1.2.3-rc.1)")
    if not SHA.match(sha):
        errors.append(f"{sha!r} is not a full 40-character lowercase commit SHA")
    if head is not None and head != sha:
        errors.append(f"checked-out commit {head} != requested {sha}")
    if "+" in version:
        errors.append("build metadata (+...) is not used for BusLink releases")
    for label, found in (("host/pyproject.toml", pyproject_version(root)),
                         ("buslink.__version__", package_version(root))):
        if found != version:
            errors.append(f"{label} is {found!r}, release is {version!r}")
    changelog = root / "CHANGELOG.md"
    if not changelog.exists() or not re.search(rf"^## \[{re.escape(version)}\]", changelog.read_text(encoding="utf-8"), re.M):
        errors.append(f"CHANGELOG.md has no '## [{version}]' section")
    return errors


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", required=True)
    ap.add_argument("--sha", required=True)
    ap.add_argument("--head")
    args = ap.parse_args(argv)
    errors = check(args.version, args.sha, args.head)
    for e in errors:
        print(f"ERROR: {e}", file=sys.stderr)
    if not errors:
        print(f"release {args.version} bound to {args.sha}: OK")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
