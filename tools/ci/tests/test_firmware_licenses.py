import hashlib
import json
import pathlib
import tempfile
import unittest

import _paths  # noqa: F401

import check_firmware_licenses as gate
import check_upload_policy

LIBGCC = "/usr/lib/gcc/arm-none-eabi/13.2.1/thumb/v7-m/nofp/libgcc.a"
LIBC = "/usr/lib/gcc/arm-none-eabi/13.2.1/../../../arm-none-eabi/lib/thumb/v7-m/nofp/libc_nano.a"
PACKAGES = ("gcc-arm-none-eabi 15:13.2.rel1-2\n"
            "libnewlib-arm-none-eabi 4.4.0.20231231-2\n"
            "binutils-arm-none-eabi 2.42-1ubuntu1+23\n")


def make_map(extra_members=(), drop=None, extra_load=()):
    members = [
        ("protocol/libbl_protocol.a", "crc16.c.obj", "CMakeFiles/buslink.elf.dir/src/main.c.obj (crc16)"),
        ("protocol/libbl_protocol.a", "cobs.c.obj", "CMakeFiles/buslink.elf.dir/src/usb_cdc.c.obj (cobs_encode)"),
        ("protocol/libbl_protocol.a", "proto.c.obj", "CMakeFiles/buslink.elf.dir/src/main.c.obj (proto_build)"),
        (LIBGCC, "_aeabi_uldivmod.o", "CMakeFiles/buslink.elf.dir/src/can.c.obj (__aeabi_uldivmod)"),
        (LIBGCC, "_udivmoddi4.o", f"{LIBGCC}(_aeabi_uldivmod.o) (__udivmoddi4)"),
        (LIBGCC, "_dvmd_tls.o", f"{LIBGCC}(_aeabi_uldivmod.o) (__aeabi_ldiv0)"),
        (LIBC, "libc_a-memset.o", "CMakeFiles/buslink.elf.dir/src/main.c.obj (memset)"),
        (LIBC, "libc_a-memcpy.o", "CMakeFiles/buslink.elf.dir/src/usb_cdc.c.obj (memcpy)"),
        *extra_members,
    ]
    lines = ["Archive member included to satisfy reference by file (symbol)", ""]
    for archive, member, ref in members:
        if member == drop:
            continue
        lines += [f"{archive}({member})", f"                              {ref}"]
    lines += ["", "Discarded input sections", "", " .text          0x00000000        0x0 x.obj", "",
              "Memory Configuration", "", "Linker script and memory map", ""]
    for src in ("startup", "system", "usb_cdc", "can", "lin", "main"):
        lines.append(f"LOAD CMakeFiles/buslink.elf.dir/src/{src}.c.obj")
    lines += ["LOAD protocol/libbl_protocol.a", f"LOAD {LIBGCC}", f"LOAD {LIBC}", *extra_load,
              "LOAD linker stubs", ""]
    return "\n".join(lines)


class LicenceGateTest(unittest.TestCase):
    def packages(self, text=PACKAGES):
        return gate.parse_packages(text)

    def check(self, map_text, packages, version):
        archives = {name: {pathlib.Path(path).resolve()}
                    for name, path in (("libgcc.a", LIBGCC), ("libc_nano.a", LIBC))}
        return gate.check(map_text, packages, version, archives)

    def test_archive_with_same_member_names_outside_package_fails(self):
        map_text = make_map().replace(LIBGCC, "/tmp/other/libgcc.a")
        with self.assertRaisesRegex(gate.GateError, "archive outside audited package"):
            self.check(map_text, self.packages(), "13.2.1")

    def test_repository_archive_at_unexpected_path_fails(self):
        map_text = make_map().replace("protocol/libbl_protocol.a", "other/libbl_protocol.a")
        with self.assertRaisesRegex(gate.GateError, "not taken from protocol"):
            self.check(map_text, self.packages(), "13.2.1")

    def test_audited_build_passes(self):
        result = self.check(make_map(), self.packages(), "13.2.1")
        self.assertEqual(len(result["third_party_members"]), 5)
        self.assertEqual(result["repository_members"], ["cobs.c.obj", "crc16.c.obj", "proto.c.obj"])

    def test_new_runtime_dependency_fails(self):
        extra = ((LIBC, "libc_a-strlen.o", "x.c.obj (strlen)"),)
        with self.assertRaisesRegex(gate.GateError, "unaudited archive member.*strlen"):
            self.check(make_map(extra_members=extra), self.packages(), "13.2.1")

    def test_missing_audited_member_fails(self):
        with self.assertRaisesRegex(gate.GateError, "missing.*memcpy"):
            self.check(make_map(drop="libc_a-memcpy.o"), self.packages(), "13.2.1")

    def test_changed_package_version_fails(self):
        changed = PACKAGES.replace("4.4.0.20231231-2", "4.4.0.20231231-3")
        with self.assertRaisesRegex(gate.GateError, "libnewlib-arm-none-eabi"):
            self.check(make_map(), self.packages(changed), "13.2.1")

    def test_missing_package_fails(self):
        with self.assertRaisesRegex(gate.GateError, "gcc-arm-none-eabi"):
            self.check(make_map(), self.packages("libnewlib-arm-none-eabi 4.4.0.20231231-2\n"), "13.2.1")

    def test_changed_compiler_fails(self):
        with self.assertRaisesRegex(gate.GateError, "13.2.1"):
            self.check(make_map(), self.packages(), "13.3.0")

    def test_foreign_object_fails(self):
        with self.assertRaisesRegex(gate.GateError, "plain object outside"):
            self.check(make_map(extra_load=("LOAD /usr/lib/arm-none-eabi/newlib/crt0.o",)), self.packages(), "13.2.1")

    def test_map_without_member_section_fails(self):
        with self.assertRaisesRegex(gate.GateError, "Archive member"):
            self.check("Memory Configuration\n", self.packages(), "13.2.1")


class FirmwareUploadPolicyTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        self.images = {"buslink.elf": b"\x7fELF" + bytes(60), "buslink.bin": b"\0\0\1\x20" + bytes(60),
                       "buslink.hex": b":00000001FF\n"}
        for name, data in self.images.items():
            (self.root / name).write_bytes(data)
        (self.root / "SHA256SUMS.txt").write_text("x")

    def write_review(self, status="approved", images=None):
        images = images if images is not None else {
            name: hashlib.sha256(data).hexdigest() for name, data in self.images.items()}
        (self.root / gate.REVIEW_FILE).write_text(json.dumps({"status": status, "images": images}))

    def test_approved_review_allows_images(self):
        self.write_review()
        self.assertEqual(check_upload_policy.problems(self.root, True), [])

    def test_images_without_review_are_refused(self):
        self.assertTrue(check_upload_policy.problems(self.root, True))

    def test_hash_mismatch_is_refused(self):
        self.write_review()
        (self.root / "buslink.bin").write_bytes(b"other")
        self.assertTrue(any("SHA-256" in p for p in check_upload_policy.problems(self.root, True)))

    def test_unapproved_review_is_refused(self):
        self.write_review(status="rejected")
        self.assertTrue(check_upload_policy.problems(self.root, True))

    def test_map_files_are_never_uploaded(self):
        self.write_review()
        (self.root / "buslink.map").write_text("map")
        self.assertTrue(any("buslink.map" in p for p in check_upload_policy.problems(self.root, True)))

    def test_images_refused_without_allow_flag(self):
        self.write_review()
        self.assertTrue(check_upload_policy.problems(self.root, False))


if __name__ == "__main__":
    unittest.main()
