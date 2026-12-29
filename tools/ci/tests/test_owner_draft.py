import json
import pathlib
import tempfile
import unittest

import _paths  # noqa: F401
import create_owner_draft as owner


class OwnerDraftTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        self.sha = "a" * 40
        self.tag = f"owner-test-{self.sha[:12]}-123-1"
        self.url = f"https://github.com/{owner.REPOSITORY}/releases/tag/{self.tag}"
        self.env = {
            "GITHUB_ACTIONS": "true", "RUNNER_OS": "Windows",
            "GITHUB_REPOSITORY": owner.REPOSITORY, "GITHUB_REF": "refs/heads/main",
            "GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF_PROTECTED": "true",
            "GITHUB_ACTOR": owner.OWNER, "GITHUB_TRIGGERING_ACTOR": owner.OWNER,
            "GITHUB_WORKFLOW_REF": owner.WORKFLOW_REF, "GITHUB_SHA": self.sha,
            "GITHUB_RUN_ID": "123", "GITHUB_RUN_ATTEMPT": "1",
        }
        self.exe = self.root / owner.EXE_NAME
        self.exe.write_bytes(b"MZ test fixture")
        self.report = self.root / owner.REPORT_NAME
        self.data = {"artifact": owner.EXE_NAME, "form": "onefile", "expected_machine": "x64",
                     "pe_machines": {"x64": 2}, "onefile_binaries": [{"path": "Qt6Core.dll"}],
                     "gui_smoke": {"result": "passed"}, "sha256": owner.hash_file(self.exe),
                     "size": self.exe.stat().st_size}
        self.report.write_text(json.dumps(self.data), encoding="utf-8")

    def test_owner_protected_manual_context(self):
        self.assertEqual(owner.owner_context(self.env), (self.sha, "123", "1"))

    def test_reject_other_contexts(self):
        for key, value in (
            ("GITHUB_ACTIONS", "false"), ("RUNNER_OS", "Linux"),
            ("GITHUB_REPOSITORY", "someone/BusLink"), ("GITHUB_REF", "refs/heads/dev"),
            ("GITHUB_EVENT_NAME", "pull_request"), ("GITHUB_REF_PROTECTED", "false"),
            ("GITHUB_ACTOR", "other"), ("GITHUB_TRIGGERING_ACTOR", "other"),
            ("GITHUB_WORKFLOW_REF", "other.yml"), ("GITHUB_SHA", "main"),
            ("GITHUB_RUN_ID", "bad"), ("GITHUB_RUN_ATTEMPT", "0"),
        ):
            with self.subTest(key=key):
                with self.assertRaises(ValueError):
                    owner.owner_context(dict(self.env, **{key: value}))

    def test_verify_files_and_write_checksums(self):
        files = owner.verified_files(self.exe, self.report)
        self.assertEqual([p.name for p in files], [owner.EXE_NAME, owner.REPORT_NAME, "SHA256SUMS.txt"])
        self.assertIn(owner.hash_file(self.exe), files[2].read_text())
        self.assertIn(owner.hash_file(self.report), files[2].read_text())

    def test_reject_invalid_validation(self):
        for key, value in (("sha256", "bad"), ("size", 0), ("form", "onedir"),
                           ("expected_machine", "arm64"), ("pe_machines", {"x64": 1}),
                           ("gui_smoke", {"result": "failed"}), ("onefile_binaries", [])):
            with self.subTest(key=key):
                self.report.write_text(json.dumps(dict(self.data, **{key: value})))
                with self.assertRaises(ValueError):
                    owner.verified_files(self.exe, self.report)

    def test_reject_changed_exe(self):
        self.exe.write_bytes(b"different bytes")
        with self.assertRaises(ValueError):
            owner.verified_files(self.exe, self.report)

    def test_create_draft_and_redownload(self):
        files = owner.verified_files(self.exe, self.report)
        calls = []
        info = {"isDraft": True, "tagName": self.tag, "targetCommitish": self.sha, "url": self.url,
                "assets": [{"name": p.name, "size": p.stat().st_size} for p in files]}

        def invoke(*args):
            calls.append(args)
            if args[:2] == ("release", "create"):
                self.assertIn("--draft", args)
                self.assertIn("--target", args)
                self.assertEqual(args[2], self.tag)
            elif args[:2] == ("release", "view"):
                return json.dumps(info)
            elif args[:2] == ("release", "download"):
                dest = pathlib.Path(args[args.index("--dir") + 1])
                for path in files:
                    (dest / path.name).write_bytes(path.read_bytes())
            else:
                self.fail(f"unexpected call {args}")
            return ""

        self.assertEqual(owner.create_draft(self.sha, "123", "1", files, invoke), self.url)
        self.assertEqual([c[:2] for c in calls],
                         [("release", "create"), ("release", "view"),
                          ("release", "download"), ("release", "view")])

    def test_reject_non_draft_or_wrong_assets(self):
        files = owner.verified_files(self.exe, self.report)
        info = {"isDraft": True, "tagName": self.tag, "targetCommitish": self.sha, "url": self.url,
                "assets": [{"name": p.name, "size": p.stat().st_size} for p in files]}
        for key, value in (("isDraft", False), ("targetCommitish", "b" * 40),
                           ("assets", []), ("url", "https://example.com/")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                owner.check_draft(dict(info, **{key: value}), self.tag, self.sha, files)

    def test_reject_redownloaded_bytes_mismatch(self):
        files = owner.verified_files(self.exe, self.report)
        info = {"isDraft": True, "tagName": self.tag, "targetCommitish": self.sha, "url": self.url,
                "assets": [{"name": p.name, "size": p.stat().st_size} for p in files]}

        def invoke(*args):
            if args[:2] == ("release", "view"):
                return json.dumps(info)
            if args[:2] == ("release", "download"):
                dest = pathlib.Path(args[args.index("--dir") + 1])
                for path in files:
                    (dest / path.name).write_bytes(b"bad")
            return ""

        with self.assertRaisesRegex(ValueError, "downloaded asset hash mismatch"):
            owner.create_draft(self.sha, "123", "1", files, invoke)


if __name__ == "__main__":
    unittest.main()
