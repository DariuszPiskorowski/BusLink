"""Checks for recording and validating library bytes for LGPL recombination."""
import hashlib
import json
import pathlib
import struct
import tempfile
import unittest
from unittest.mock import patch

import _paths  # noqa: F401
import verify_windows_bundle as vwb


def fake_pe(machine=0x8664, marker=0):
    data = bytearray(256)
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 0x3C, 0x80)
    data[0x80:0x84] = b"PE\0\0"
    struct.pack_into("<H", data, 0x84, machine)
    data[-1] = marker
    return bytes(data)


class LibraryHashTest(unittest.TestCase):
    def setUp(self):
        self.path = "PySide6/Qt6Core.dll"
        self.original = fake_pe()
        self.modified = fake_pe(marker=1)
        self.original_hash = hashlib.sha256(self.original).hexdigest()
        self.modified_hash = hashlib.sha256(self.modified).hexdigest()

    def test_hash_manifest_records_actual_bytes(self):
        counts, records = vwb.binary_manifest(
            [("BusLink-Portable-x64.exe", fake_pe()), (r"PySide6\Qt6Core.dll", self.modified)],
            "x64",
        )
        self.assertEqual(counts, {"x64": 2})
        self.assertIn({"path": self.path, "size": len(self.modified),
                       "sha256": self.modified_hash}, records)
        self.assertEqual(vwb.check_library_hashes(records, [f"{self.path}={self.modified_hash}"]),
                         [{"path": self.path, "sha256": self.modified_hash}])

    def test_original_library_fails_modified_expectation(self):
        _, records = vwb.binary_manifest([(self.path, self.original)], "x64")
        with self.assertRaisesRegex(vwb.VerifyError, "SHA-256 mismatch"):
            vwb.check_library_hashes(records, [f"{self.path}={self.modified_hash}"])

    def test_wrong_architecture_fails(self):
        with self.assertRaises(vwb.VerifyError):
            vwb.binary_manifest([(self.path, fake_pe(0xAA64))], "x64")

    def test_exact_path_not_suffix(self):
        _, records = vwb.binary_manifest([(self.path, self.original)], "x64")
        with self.assertRaisesRegex(vwb.VerifyError, "found 0"):
            vwb.check_library_hashes(records, [f"Qt6Core.dll={self.original_hash}"])

    def test_case_and_windows_separator(self):
        _, records = vwb.binary_manifest([(self.path, self.original)], "x64")
        self.assertEqual(len(vwb.check_library_hashes(
            records, [rf"pyside6\QT6CORE.DLL={self.original_hash.upper()}"])), 1)

    def test_ambiguous_path_fails(self):
        _, records = vwb.binary_manifest(
            [(self.path, self.original), (self.path.upper(), self.original)], "x64")
        with self.assertRaisesRegex(vwb.VerifyError, "found 2"):
            vwb.check_library_hashes(records, [f"{self.path}={self.original_hash}"])

    def test_verifier_onefile_records_and_enforces_expected_library(self):
        names = [self.path, "PySide6/plugins/platforms/qwindows.dll",
                 "LICENSE", "THIRD_PARTY_NOTICES.md"]
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            exe = root / "BusLink-Portable-x64.exe"
            exe.write_bytes(fake_pe())
            report = root / "report.json"
            args = ["--machine", "x64", "--onefile", str(exe), "--artifact", str(exe),
                    "--json", str(report), "--expect-library-sha256"]
            with patch.object(vwb, "onefile_items", side_effect=lambda _: iter([
                (exe.name, exe.read_bytes()), (self.path, self.modified),
                (names[1], fake_pe())])), patch.object(vwb, "onefile_names", return_value=names):
                self.assertEqual(vwb.main(args + [f"{self.path}={self.modified_hash}"]), 0)
                data = json.loads(report.read_text())
                self.assertEqual(data["verified_library_hashes"],
                                 [{"path": self.path, "sha256": self.modified_hash}])
                report.unlink()
                self.assertEqual(vwb.main(args + [f"{self.path}={self.original_hash}"]), 1)
                self.assertFalse(report.exists())

    def test_malformed_expectation_fails(self):
        for spec in ("bad", f"{self.path}=abc", "BusLink.exe=" + self.original_hash,
                     f"{self.path}=" + "z" * 64):
            with self.subTest(spec=spec), self.assertRaises(vwb.VerifyError):
                vwb.check_library_hashes([], [spec])


if __name__ == "__main__":
    unittest.main()
