"""Regression tests for the bootloader and CMake compiler checks (GitHub runner failures)."""
import os
import pathlib
import stat
import struct
import tempfile
import types
import unittest

import _paths  # noqa: F401

import check_bootloader
import check_cmake_compiler


def fake_pe(machine: int) -> bytes:
    data = bytearray(0x100)
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 0x3C, 0x80)
    data[0x80:0x84] = b"PE\0\0"
    struct.pack_into("<H", data, 0x84, machine)
    return bytes(data)


class BootloaderTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)

    def folder(self, platform: str, files: dict[str, bytes]) -> pathlib.Path:
        folder = self.root / "bootloader" / platform
        folder.mkdir(parents=True)
        for name, data in files.items():
            (folder / name).write_bytes(data)
        return folder

    def test_platform_comes_from_top_level_package(self):
        # PyInstaller 6.22.3 defines PLATFORM in the top-level package, not in compat.
        package = types.SimpleNamespace(PLATFORM="Windows-64bit-arm", compat=types.SimpleNamespace())
        self.assertEqual(check_bootloader.pyinstaller_platform(package), "Windows-64bit-arm")

    def test_missing_platform_is_an_error(self):
        with self.assertRaises(RuntimeError):
            check_bootloader.pyinstaller_platform(types.SimpleNamespace())

    def test_native_arm64_and_x64_bootloaders(self):
        for platform, machine, expect in (("Windows-64bit-arm", 0xAA64, "arm64"),
                                          ("Windows-64bit-intel", 0x8664, "x64")):
            with self.subTest(platform=platform):
                folder = self.folder(platform, {"runw.exe": fake_pe(machine), "run.exe": fake_pe(machine)})
                machines, bad = check_bootloader.check_loaders(folder, expect)
                self.assertEqual(bad, [])
                self.assertEqual(machines, {"runw.exe": expect, "run.exe": expect})

    def test_runw_alone_is_enough(self):
        folder = self.folder("Windows-64bit-intel", {"runw.exe": fake_pe(0x8664)})
        self.assertEqual(check_bootloader.check_loaders(folder, "x64")[1], [])

    def test_wrong_machine_fails(self):
        folder = self.folder("Windows-64bit-intel", {"runw.exe": fake_pe(0x8664)})
        self.assertTrue(check_bootloader.check_loaders(folder, "arm64")[1])

    def test_wrong_machine_in_optional_loader_fails(self):
        folder = self.folder("Windows-64bit-arm", {"runw.exe": fake_pe(0xAA64), "run.exe": fake_pe(0x8664)})
        self.assertTrue(check_bootloader.check_loaders(folder, "arm64")[1])

    def test_missing_runw_or_folder_fails(self):
        folder = self.folder("Windows-64bit-arm", {"run.exe": fake_pe(0xAA64)})
        self.assertTrue(check_bootloader.check_loaders(folder, "arm64")[1])
        self.assertTrue(check_bootloader.check_loaders(self.root / "nope", "arm64")[1])


class CMakeCompilerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        self.gcc = self.root / "bin" / "arm-none-eabi-gcc"
        self.gcc.parent.mkdir()
        self.gcc.write_text("#!/bin/sh\n")
        self.gcc.chmod(self.gcc.stat().st_mode | stat.S_IEXEC)
        self.build = self.root / "build"

    def write_compiler_file(self, compiler: str, compiler_id: str = "GNU", version: str = "3.28.3"):
        folder = self.build / "CMakeFiles" / version
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "CMakeCCompiler.cmake").write_text(
            f'set(CMAKE_C_COMPILER "{compiler}")\n'
            'set(CMAKE_C_COMPILER_ARG1 "")\n'
            f'set(CMAKE_C_COMPILER_ID "{compiler_id}")\n'
            'set(CMAKE_C_COMPILER_VERSION "13.2.1")\n'
            'set(CMAKE_C_COMPILER_VERSION_INTERNAL "")\n')
        # CMakeCache.txt without CMAKE_C_COMPILER, as observed on the runner.
        (self.build / "CMakeCache.txt").write_text("CMAKE_BUILD_TYPE:STRING=MinSizeRel\n")

    def test_configured_compiler_matches(self):
        self.write_compiler_file(str(self.gcc))
        values = check_cmake_compiler.check(self.build, str(self.gcc), "GNU")
        self.assertEqual(values["CMAKE_C_COMPILER_VERSION"], "13.2.1")

    def test_symlinked_expectation_resolves(self):
        link = self.root / "bin" / "gcc-link"
        os.symlink(self.gcc, link)
        self.write_compiler_file(str(self.gcc))
        check_cmake_compiler.check(self.build, str(link), "GNU")

    def test_other_compiler_fails(self):
        other = self.root / "bin" / "gcc"
        other.write_text("#!/bin/sh\n")
        self.write_compiler_file(str(other))
        with self.assertRaisesRegex(check_cmake_compiler.CompilerError, "!="):
            check_cmake_compiler.check(self.build, str(self.gcc), "GNU")

    def test_wrong_id_fails(self):
        self.write_compiler_file(str(self.gcc), compiler_id="Clang")
        with self.assertRaisesRegex(check_cmake_compiler.CompilerError, "id"):
            check_cmake_compiler.check(self.build, str(self.gcc), "GNU")

    def test_missing_or_ambiguous_record_fails(self):
        self.build.mkdir()
        with self.assertRaisesRegex(check_cmake_compiler.CompilerError, "found 0"):
            check_cmake_compiler.check(self.build, str(self.gcc), "GNU")
        self.write_compiler_file(str(self.gcc), version="3.28.3")
        self.write_compiler_file(str(self.gcc), version="3.30.0")
        with self.assertRaisesRegex(check_cmake_compiler.CompilerError, "found 2"):
            check_cmake_compiler.check(self.build, str(self.gcc), "GNU")

    def test_nonexistent_configured_compiler_fails(self):
        self.write_compiler_file(str(self.root / "bin" / "missing-gcc"))
        with self.assertRaisesRegex(check_cmake_compiler.CompilerError, "does not exist"):
            check_cmake_compiler.check(self.build, str(self.gcc), "GNU")


if __name__ == "__main__":
    unittest.main()
