import json
import os
from unittest.mock import Mock, patch

import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication

from buslink.gui.did_library import DiagnosticAddress, read_candump, save_library
from buslink.gui.discovery import DiscoveryPanel
from buslink.protocol import CanFrame

ADDRESS = DiagnosticAddress("can1", 0x744, 0x7AE, False)


def test_candump_only_uses_confirmed_matching_reads():
    log = """(1.0) can1 744#032249ACAAAAAAAA
(1.1) can0 7AE#066249AC05010455
(1.2) can1 7AE#066249AD05010455
(1.3) can1 7AE#066249AC05010455
(2.0) can1 744#032249ADAAAAAAAA
(2.1) can1 7AE#037F223155555555
(2.2) can1 7AE#066249AD05010455
can1  744   [8]  03 22 49 AE AA AA AA AA
can1  7AE   [8]  03 7F 22 78 55 55 55 55
can1  7AE   [8]  10 09 62 49 AE 01 02 03
can1  744   [8]  30 00 05 AA AA AA AA AA
can1  7AE   [8]  21 04 05 06 55 55 55 55
(4.0) can1 00000744#032249AFAAAAAAAA
(4.1) can1 000007AE#066249AF05010455
(5.0) can1 744#032249ACAAAAAAAA
(5.1) can1 7AE#066249AC05010455
"""
    assert read_candump(log.splitlines(), ADDRESS) == {0x49AC: bytes.fromhex("05 01 04"),
                                                    0x49AE: bytes.fromhex("01 02 03 04 05 06")}


def test_candump_accepts_29_bit_can_fd():
    log = [
        "(1) can1 1BFE2200##10322497C",
        "(2) can1 1BFE2201##1000C62497C0102030405060708095555",
    ]
    address = DiagnosticAddress("can1", 0x1BFE2200, 0x1BFE2201, True)
    assert read_candump(log, address) == {0x497C: bytes(range(1, 10))}


def test_multiple_libraries_keep_comments_and_refuse_overwrite(tmp_path):
    a = tmp_path / "ECU A.json"
    b = tmp_path / "ECU B.json"
    save_library(a, ADDRESS, {0x49AC, 0x49AE}, "candump")
    original = json.loads(a.read_text(encoding="utf-8"))
    original["dids"][0]["description"] = "Ciśnienie"
    a.write_text(json.dumps(original, ensure_ascii=False), encoding="utf-8")
    keep = a.read_bytes()

    save_library(b, ADDRESS, {0x49B0}, "Discovery")
    with pytest.raises(FileExistsError):
        save_library(a, ADDRESS, {0x49B0}, "candump")

    assert a.read_bytes() == keep
    assert json.loads(b.read_text(encoding="utf-8"))["dids"] == [{"did": "49B0", "description": ""}]
    assert sorted(tmp_path.iterdir()) == [a, b]


def test_discovery_libraries_keep_same_can_ids_separate_between_connections():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    send = Mock()
    panel = DiscoveryPanel(submit=send)
    panel.request_id.setText("744")
    panel.response_id.setText("7AE")
    selected = Mock()
    with patch.object(panel, "_choose_library_file", selected):
        for did in (0x49AC, 0x49AD):
            panel.start_capture_session("can1")
            panel.start()
            high, low = did.to_bytes(2, "big")
            panel.observe([
                (CanFrame(0x744, bytes((3, 0x22, high, low))), False),
                (CanFrame(0x7AE, bytes((4, 0x62, high, low, 1))), False),
            ])
            panel.stop()
            panel._save_observed_dids()
            selected.assert_called_with(ADDRESS, {did: b"\x01"}, "Discovery")
    send.assert_not_called()
    assert panel.model.rowCount() == 2
