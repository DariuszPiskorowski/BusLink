import pathlib
import struct
import tempfile
import unittest

from _paths import ROOT

import check_release
import check_upload_policy
import verify_windows_bundle as vwb


def fake_pe(machine: int) -> bytes:
    data = bytearray(0x100)
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 0x3C, 0x80)
    data[0x80:0x84] = b"PE\0\0"
    struct.pack_into("<H", data, 0x84, machine)
    return bytes(data)


class PeMachineTest(unittest.TestCase):
    def test_machines(self):
        self.assertEqual(vwb.pe_machine(fake_pe(0x8664)), "x64")
        self.assertEqual(vwb.pe_machine(fake_pe(0xAA64)), "arm64")
        self.assertIsNone(vwb.pe_machine(b"\x7fELF" + bytes(100)))

    def test_mixed_architecture_is_rejected(self):
        items = [("a.dll", fake_pe(0xAA64)), ("b.pyd", fake_pe(0x8664))]
        with self.assertRaisesRegex(vwb.VerifyError, "b.pyd: x64"):
            vwb.check_binaries(items, "arm64")

    def test_non_pe_dll_is_rejected(self):
        with self.assertRaisesRegex(vwb.VerifyError, "not a PE"):
            vwb.check_binaries([("fake.dll", b"text")], "x64")

    def test_counts(self):
        counts = vwb.check_binaries([("a.exe", fake_pe(0x8664)), ("x.txt", b"hello")], "x64")
        self.assertEqual(counts, {"x64": 1})


class UploadPolicyTest(unittest.TestCase):
    def run_policy(self, files: dict[str, bytes], allow_firmware=False) -> list[str]:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            for name, data in files.items():
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_bytes(data)
            return check_upload_policy.problems(root, allow_firmware)

    def test_metadata_is_allowed(self):
        self.assertEqual(self.run_policy({"meta.json": b"{}", "a/sha256.txt": b"x", "LICENSE": b"MIT"}), [])

    def test_windows_binaries_are_refused(self):
        for name in ("BusLink-Windows-x64.zip", "BusLink-Portable-x64.exe", "Qt6Core.dll", "x.pyd"):
            with self.subTest(name=name):
                self.assertTrue(self.run_policy({name: b"MZ..."}))

    def test_disguised_binary_is_refused(self):
        self.assertTrue(self.run_policy({"meta.json": fake_pe(0x8664)}))
        self.assertTrue(self.run_policy({"notes.txt": b"PK\x03\x04"}))

    def test_firmware_needs_explicit_allowance(self):
        import hashlib
        import json
        files = {"buslink.elf": b"\x7fELF", "buslink.bin": b"\0\0\1\x20", "buslink.hex": b":00000001FF"}
        review = {"status": "approved", "images": {n: hashlib.sha256(d).hexdigest() for n, d in files.items()}}
        self.assertTrue(self.run_policy(files))
        self.assertTrue(self.run_policy(files, allow_firmware=True))  # no licence review
        files["firmware-license-review.json"] = json.dumps(review).encode()
        self.assertTrue(self.run_policy(files))
        self.assertEqual(self.run_policy(files, allow_firmware=True), [])

    def test_empty_directory_is_refused(self):
        self.assertTrue(self.run_policy({}))


class ReleaseCheckTest(unittest.TestCase):
    SHA = "0123456789abcdef0123456789abcdef01234567"

    def make_root(self, version="1.2.3", changelog=True) -> pathlib.Path:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = pathlib.Path(tmp.name)
        (root / "host" / "buslink").mkdir(parents=True)
        (root / "host" / "pyproject.toml").write_text(f'[project]\nname = "buslink"\nversion = "{version}"\n')
        (root / "host" / "buslink" / "__init__.py").write_text(f'__version__ = "{version}"\n')
        if changelog:
            (root / "CHANGELOG.md").write_text(f"# Changelog\n\n## [{version}]\n")
        return root

    def test_valid(self):
        self.assertEqual(check_release.check("1.2.3", self.SHA, self.SHA, self.make_root()), [])

    def test_prerelease_valid(self):
        root = self.make_root("1.0.0-rc.1")
        self.assertEqual(check_release.check("1.0.0-rc.1", self.SHA, None, root), [])

    def test_invalid_semver(self):
        for bad in ("v1.2.3", "1.2", "01.2.3", "1.2.3-", "1.2.3-01", "1.2.3 "):
            with self.subTest(version=bad):
                errors = check_release.check(bad, self.SHA, None, self.make_root(bad.strip()))
                self.assertTrue(any("SemVer" in e for e in errors), errors)

    def test_sha_binding(self):
        root = self.make_root()
        self.assertTrue(check_release.check("1.2.3", "abc123", None, root))
        self.assertTrue(check_release.check("1.2.3", self.SHA.upper(), None, root))
        other = "f" * 40
        self.assertTrue(any("checked-out" in e for e in check_release.check("1.2.3", self.SHA, other, root)))

    def test_version_mismatch_and_changelog(self):
        root = self.make_root("1.2.3", changelog=False)
        errors = check_release.check("1.2.4", self.SHA, None, root)
        self.assertTrue(any("pyproject" in e for e in errors))
        self.assertTrue(any("__version__" in e for e in errors))
        self.assertTrue(any("CHANGELOG" in e for e in errors))

    def test_repository_version_has_changelog_entry(self):
        version = check_release.pyproject_version(ROOT)
        self.assertEqual(version, check_release.package_version(ROOT))
        self.assertEqual(check_release.check(version, self.SHA, None, ROOT), [])


if __name__ == "__main__":
    unittest.main()
