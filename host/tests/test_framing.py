import json
import pathlib

import pytest

from buslink import cobs
from buslink import protocol as p
from buslink.crc import crc16

VECTORS = json.loads((pathlib.Path(__file__).resolve().parents[2] / "protocol" / "vectors.json")
                     .read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", VECTORS["crc16"])
def test_crc16(case):
    assert crc16(bytes.fromhex(case["data"])) == case["crc"]


@pytest.mark.parametrize("case", VECTORS["cobs"])
def test_cobs_known_values(case):
    data, encoded = bytes.fromhex(case["data"]), bytes.fromhex(case["encoded"])
    assert cobs.encode(data) == encoded
    assert cobs.decode(encoded) == data


@pytest.mark.parametrize("size", [0, 1, 253, 254, 255, 256, 508, 509, 600])
@pytest.mark.parametrize("fill", [0x00, 0x01, None])
def test_cobs_roundtrip_has_no_zero(size, fill):
    data = bytes(i & 0xFF for i in range(size)) if fill is None else bytes([fill]) * size
    enc = cobs.encode(data)
    assert 0 not in enc
    assert cobs.decode(enc) == data


@pytest.mark.parametrize("bad", [b"\x05\x11\x22", b"\x02\x00", b"\x00"])
def test_cobs_rejects_garbage(bad):
    with pytest.raises(ValueError):
        cobs.decode(bad)


@pytest.mark.parametrize("case", VECTORS["packets"], ids=lambda c: c["name"])
def test_packet_vectors(case):
    pkt = p.Packet(case["type"], case["seq"], bytes.fromhex(case["payload"]))
    assert pkt.encode().hex() == case["frame"]
    decoded = p.FrameDecoder().feed(bytes.fromhex(case["frame"]))
    assert decoded == [pkt]


@pytest.mark.parametrize("case", [c for c in VECTORS["packets"] if c["type"] in {int(t) for t in p.MsgType}],
                         ids=lambda c: c["name"])
def test_message_roundtrip(case):
    pkt = p.Packet(case["type"], case["seq"], bytes.fromhex(case["payload"]))
    msg = p.parse(pkt)
    assert msg.to_packet(case["seq"]) == pkt


def test_decoder_handles_split_and_noise():
    frames = b"".join(bytes.fromhex(c["frame"]) for c in VECTORS["packets"][:5])
    stream = b"\x13\x37garbage\x00" + frames  # junk before the first delimiter
    dec = p.FrameDecoder()
    got = []
    for i in range(0, len(stream), 3):  # arrive in tiny chunks
        got += dec.feed(stream[i:i + 3])
    assert [g.type for g in got] == [c["type"] for c in VECTORS["packets"][:5]]
    assert dec.errors == 1


def test_decoder_drops_bad_crc():
    raw = bytearray(p.Ack().to_packet(1).to_bytes())
    raw[-1] ^= 0x5A  # corrupt the CRC only; COBS framing stays valid
    dec = p.FrameDecoder()
    assert dec.feed(cobs.encode(bytes(raw)) + b"\x00") == []
    assert dec.errors == 1
    assert dec.feed(p.Ack().to_packet(2).encode()) == [p.Packet(p.MsgType.ACK, 2)]


def test_can_frame_validation():
    with pytest.raises(ValueError):
        p.CanFrame(0x800, b"")  # standard ID too large
    with pytest.raises(ValueError):
        p.CanFrame(0x1, bytes(9))
    assert p.CanFrame(0x800, b"", extended=True).extended
    rtr = p.CanFrame(0x10, remote=True, dlc=4)
    assert rtr.data == b"" and rtr.dlc == 4


@pytest.mark.parametrize("frame_id,pid", [(0x00, 0x80), (0x01, 0xC1), (0x10, 0x50),
                                          (0x3C, 0x3C), (0x3D, 0x7D), (0x3F, 0xBF)])
def test_lin_protected_id(frame_id, pid):
    assert p.lin_protected_id(frame_id) == pid


def test_lin_checksums():
    data = bytes([0x4A, 0x55, 0x93, 0xE5])
    assert p.lin_checksum(data) == 0xE6                   # classic
    assert p.lin_checksum(data, 0x10) == p.lin_checksum(bytes([0x50]) + data)  # enhanced = PID + data
