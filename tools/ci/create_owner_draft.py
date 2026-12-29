"""Create an unpublished GitHub Release for this owner's local Windows bench test.

The ordinary public artifact/release policy is unchanged. This narrowly scoped
manual workflow is an explicit exception for an internal draft; never publish it.
Only verified, native x64 onefile output and its evidence leave the runner.
"""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile

REPOSITORY = "DariuszPiskorowski/BusLink"
OWNER = "DariuszPiskorowski"
WORKFLOW_REF = f"{REPOSITORY}/.github/workflows/build-owner-portable.yml@refs/heads/main"
EXE_NAME = "BusLink-Portable-x64.exe"
REPORT_NAME = "portable-validation.json"


def owner_context(env: dict) -> tuple[str, str, str]:
    """Fail closed outside the owner's manual workflow on protected main."""
    required = {
        "GITHUB_ACTIONS": "true", "RUNNER_OS": "Windows",
        "GITHUB_REPOSITORY": REPOSITORY, "GITHUB_REF": "refs/heads/main",
        "GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF_PROTECTED": "true",
        "GITHUB_ACTOR": OWNER, "GITHUB_TRIGGERING_ACTOR": OWNER,
        "GITHUB_WORKFLOW_REF": WORKFLOW_REF,
    }
    for key, value in required.items():
        if env.get(key, "").casefold() != value.casefold():
            raise ValueError(f"owner-draft context rejected: {key}")
    sha = env.get("GITHUB_SHA", "")
    run_id = env.get("GITHUB_RUN_ID", "")
    attempt = env.get("GITHUB_RUN_ATTEMPT", "")
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("invalid checkout SHA")
    if not re.fullmatch(r"[1-9][0-9]*", run_id) or not re.fullmatch(r"[1-9][0-9]*", attempt):
        raise ValueError("invalid workflow run ID or attempt")
    return sha, run_id, attempt


def hash_file(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verified_files(exe: pathlib.Path, report: pathlib.Path) -> list[pathlib.Path]:
    """Bind the exact output to the successful native onefile validation report."""
    if exe.name != EXE_NAME or report.name != REPORT_NAME:
        raise ValueError("unexpected owner-draft filenames")
    data = json.loads(report.read_text(encoding="utf-8"))
    digest = hash_file(exe)
    machines = data.get("pe_machines", {})
    if (data.get("artifact") != EXE_NAME or data.get("form") != "onefile"
            or data.get("expected_machine") != "x64" or set(machines) != {"x64"}
            or not isinstance(machines["x64"], int) or machines["x64"] <= 1
            or data.get("gui_smoke", {}).get("result") != "passed"
            or data.get("sha256") != digest or data.get("size") != exe.stat().st_size
            or not data.get("onefile_binaries")):
        raise ValueError("missing or mismatched native portable validation")
    sums = report.parent / "SHA256SUMS.txt"
    sums.write_text(f"{digest}  {exe.name}\n{hash_file(report)}  {report.name}\n", encoding="ascii")
    return [exe.resolve(), report.resolve(), sums.resolve()]


def gh(*args: str) -> str:
    return subprocess.run(["gh", *args], check=True, stdout=subprocess.PIPE,
                          text=True, encoding="utf-8").stdout.strip()


def check_draft(info: dict, tag: str, sha: str, files: list[pathlib.Path]) -> str:
    if (info.get("isDraft") is not True or info.get("tagName") != tag
            or info.get("targetCommitish") != sha):
        raise ValueError("release is not the expected unpublished draft")
    expected = {p.name: p.stat().st_size for p in files}
    assets = info.get("assets", [])
    actual = {asset["name"]: asset["size"] for asset in assets}
    if actual != expected or len(assets) != len(expected):
        raise ValueError("draft assets do not match the verified files")
    url = info.get("url", "")
    if not url.startswith(f"https://github.com/{REPOSITORY}/releases/"):
        raise ValueError("unexpected release URL")
    return url


def create_draft(sha: str, run_id: str, attempt: str, files: list[pathlib.Path],
                 invoke=gh) -> str:
    tag = f"owner-test-{sha[:12]}-{run_id}-{attempt}"
    notes = (
        "OWNER BENCH TEST ONLY. DO NOT PUBLISH OR SHARE. "
        "Windows binary distribution is not yet LGPL-approved. "
        f"Built from protected main commit {sha}; workflow run {run_id}, attempt {attempt}. "
        "Download the portable EXE from this unpublished draft for your own tests. "
        "The validation report and SHA256SUMS.txt describe the exact build."
    )
    # --draft is deliberately unconditional. No publish flag, edit, existing-asset
    # replacement, tag push or public Actions upload is available in this helper.
    invoke("release", "create", tag, *(str(p) for p in files),
           "--repo", REPOSITORY, "--draft", "--target", sha,
           "--title", f"DO NOT PUBLISH - BusLink owner test {sha[:12]}",
           "--notes", notes)
    view = ("release", "view", tag, "--repo", REPOSITORY, "--json",
            "isDraft,tagName,targetCommitish,assets,url")
    url = check_draft(json.loads(invoke(*view)), tag, sha, files)
    # Verify the actual uploaded bytes, not just the runner's local output or a file name.
    with tempfile.TemporaryDirectory() as downloaded:
        invoke("release", "download", tag, "--repo", REPOSITORY, "--dir", downloaded,
               "--pattern", "*")
        folder = pathlib.Path(downloaded)
        for path in files:
            if hash_file(folder / path.name) != hash_file(path):
                raise ValueError(f"downloaded asset hash mismatch: {path.name}")
    check_draft(json.loads(invoke(*view)), tag, sha, files)
    return url


def main() -> int:
    try:
        sha, run_id, attempt = owner_context(os.environ)
        files = verified_files(pathlib.Path("dist") / EXE_NAME,
                               pathlib.Path("out/owner-draft") / REPORT_NAME)
        url = create_draft(sha, run_id, attempt, files)
        summary = os.environ.get("GITHUB_STEP_SUMMARY")
        message = f"Verified private test draft: {url}"
        print(message)
        if summary:
            with open(summary, "a", encoding="utf-8") as fh:
                fh.write(f"## Portable EXE (owner-only draft)\n\n"
                         f"[Download {EXE_NAME}]({url}) from the unpublished release.\n\n"
                         "Do not publish this draft before the LGPL distribution review.\n")
        return 0
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as exc:
        print(f"ERROR: owner-draft operation failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
