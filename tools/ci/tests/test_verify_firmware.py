import unittest

from _paths import ROOT

import verify_firmware as vf


def record(addr: int, rtype: int, data: bytes) -> str:
    body = bytes([len(data), (addr >> 8) & 0xFF, addr & 0xFF, rtype]) + data
    return ":" + (body + bytes([(-sum(body)) & 0xFF])).hex().upper()


class IntelHexTest(unittest.TestCase):
    def sample(self) -> str:
        return "\n".join([
            record(0, 0x04, b"\x08\x00"),
            record(0x0000, 0x00, b"\x01\x02\x03\x04"),
            record(0x0004, 0x00, b"\x05\x06"),
            record(0, 0x05, (0x08000155).to_bytes(4, "big")),
            record(0, 0x01, b""),
        ]) + "\n"

    def test_parses_extended_linear_address_and_start(self):
        memory, start = vf.parse_ihex(self.sample())
        self.assertEqual(min(memory), 0x08000000)
        self.assertEqual(bytes(memory[0x08000000 + i] for i in range(6)), b"\x01\x02\x03\x04\x05\x06")
        self.assertEqual(start, 0x08000155)

    def test_rejects_bad_checksum(self):
        lines = self.sample().splitlines()
        lines[1] = lines[1][:-2] + ("00" if lines[1][-2:] != "00" else "01")
        with self.assertRaisesRegex(vf.VerifyError, "checksum"):
            vf.parse_ihex("\n".join(lines))

    def test_requires_eof(self):
        text = "\n".join(self.sample().splitlines()[:-1])
        with self.assertRaisesRegex(vf.VerifyError, "EOF"):
            vf.parse_ihex(text)

    def test_rejects_overlapping_data(self):
        text = "\n".join([record(0, 0x00, b"\x01"), record(0, 0x00, b"\x02"), record(0, 0x01, b"")])
        with self.assertRaisesRegex(vf.VerifyError, "twice"):
            vf.parse_ihex(text)


@unittest.skipUnless((ROOT / "firmware" / "bin" / "buslink.elf").exists(),
                     "local prebuilt images only (not part of the public tree)")
class PrebuiltImageTest(unittest.TestCase):
    """Exercises the full verifier on real images where they exist locally."""

    def load(self):
        base = ROOT / "firmware" / "bin"
        return ((base / "buslink.elf").read_bytes(), (base / "buslink.bin").read_bytes(),
                (base / "buslink.hex").read_text(encoding="ascii"))

    def test_valid_images_pass(self):
        report = vf.verify(*self.load())
        self.assertEqual(report["initial_sp"], "0x20010000")
        self.assertEqual(report["hex_start"], report["entry"])
        self.assertLessEqual(report["flash_used"], report["flash_size"])

    def test_modified_bin_fails(self):
        elf, binary, hex_text = self.load()
        tampered = bytearray(binary)
        tampered[100] ^= 0xFF
        with self.assertRaisesRegex(vf.VerifyError, "BIN"):
            vf.verify(elf, bytes(tampered), hex_text)

    def test_truncated_bin_fails(self):
        elf, binary, hex_text = self.load()
        with self.assertRaises(vf.VerifyError):
            vf.verify(elf, binary[:-4], hex_text)


if __name__ == "__main__":
    unittest.main()
