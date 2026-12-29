import json
import os
from collections import deque
from pathlib import Path
from unittest.mock import patch

from socketcan_fakes import fake_isotp_socket

import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication

from buslink.gui.did_library import (DiagnosticAddress, add_to_library, library_dids, load_library,
                                     save_library, update_descriptions)
from buslink.gui.did_library_view import DESCRIPTION, HEX, DidLibraryDialog
from buslink.gui.discovery import MAX_ROWS, SWEEP_KNOWN, SWEEP_MODE, SWEEP_RANGE, DiscoveryPanel
from buslink.protocol import CanFrame

ADDRESS = DiagnosticAddress("can1", 0x744, 0x7AE, False)


class Ecu:
    """ISO-TP socket stand-in that answers each 0x22 request from a script."""

    def __init__(self, answers):
        self.answers = answers  # DID -> list of responses (hex) consumed in order, default NRC 31
        self.requests = []
        self.pending = deque()
        self.closed = False

    def setblocking(self, value):
        pass

    def setsockopt(self, *args):
        pass

    def bind(self, address):
        pass

    def send(self, payload):
        self.requests.append(payload)
        did = int.from_bytes(payload[1:], "big")
        script = self.answers.get(did, [])
        reply = script.pop(0) if script else "7F 22 31"
        if reply is not None:  # "|" separates PDUs sent back to back, e.g. NRC 78 then the answer
            self.pending.extend(bytes.fromhex(pdu) for pdu in reply.split("|"))
        return len(payload)

    def recvmsg(self, size):
        if not self.pending:
            raise BlockingIOError
        return self.pending.popleft(), [], 0, None

    def close(self):
        self.closed = True


@pytest.fixture
def app():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


def sweep_panel(first, last, library):
    panel = DiscoveryPanel()
    panel.start_capture_session("can1")
    panel.set_read_connection(CanFrame, "can1")
    panel.mode.setCurrentIndex(SWEEP_MODE)
    panel.request_id.setText("744")
    panel.response_id.setText("7AE")
    panel.sweep_from.setText(first)
    panel.sweep_to.setText(last)
    panel._ask_sweep_library = lambda: library
    return panel


def run(panel, ecu, clock_start=1.0, limit=500):
    clock = [clock_start]
    with fake_isotp_socket(ecu), \
            patch("buslink.gui.discovery.time.monotonic", side_effect=lambda: clock[0]):
        panel.sweep_button.click()
        for _ in range(limit):
            if panel._sweep is None:
                break
            clock[0] += 0.05
            panel.observe([])
    assert panel._sweep is None
    assert not panel._sweep_timer.isActive()


def test_library_merge_keeps_descriptions_and_checks_ids(tmp_path):
    path = tmp_path / "ecu.json"
    assert add_to_library(path, ADDRESS, {0x49AC}, "sweep") == 1
    data = json.loads(path.read_text(encoding="utf-8"))
    data["dids"][0]["description"] = "Ciśnienie"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    other_channel = DiagnosticAddress("can0", 0x744, 0x7AE, False)
    assert add_to_library(path, other_channel, {0x49AC, 0xF190, 0x0100}, "sweep") == 2
    assert add_to_library(path, ADDRESS, {0x49AC}, "sweep") == 0
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["address"]["channel"] == "can1"
    assert data["dids"] == [{"did": "0100", "description": ""},
                            {"did": "49AC", "description": "Ciśnienie"},
                            {"did": "F190", "description": ""}]
    assert library_dids(path, ADDRESS) == {0x0100, 0x49AC, 0xF190}
    assert library_dids(tmp_path / "missing.json", ADDRESS) == set()
    save_library(tmp_path / "b.json", DiagnosticAddress("can1", 0x744, 0x7E8, False), {1}, "x")
    with pytest.raises(ValueError, match="belongs to TX 744 / RX 7E8"):
        add_to_library(tmp_path / "b.json", ADDRESS, {2}, "sweep")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["b.json", "ecu.json"]


def test_sweep_creates_library_with_positive_dids_only(app, tmp_path):
    library = tmp_path / "new.json"
    ecu = Ecu({0x00FE: ["62 00 FE 01"], 0x0100: ["7F 22 78 | 62 01 00 AA BB"],
               0x0101: ["7F 22 33"], 0x0102: ["7F 22 21", "7F 22 21", "62 01 02 07"]})
    panel = sweep_panel("00FD", "0103", library)
    run(panel, ecu)

    asked = [int.from_bytes(r[1:], "big") for r in ecu.requests]
    assert asked == [0x00FD, 0x00FE, 0x00FF, 0x0100, 0x0101, 0x0102, 0x0102, 0x0102, 0x0103]
    assert library_dids(library, ADDRESS) == {0x00FE, 0x0100, 0x0102}
    assert "Sweep finished" in panel.message.text()
    assert "3 new saved to new.json" in panel.message.text()
    # Only the positive answers are listed while "Show negatives" is off.
    assert panel.model.rowCount() == 3
    assert ecu.closed


def test_next_sweep_adds_to_existing_library_and_skips_known(app, tmp_path):
    library = tmp_path / "ecu.json"
    save_library(library, ADDRESS, {0x0001}, "Discovery")
    data = json.loads(library.read_text(encoding="utf-8"))
    data["dids"][0]["description"] = "known"
    library.write_text(json.dumps(data), encoding="utf-8")

    ecu = Ecu({0x0001: ["62 00 01 00"], 0x0003: ["62 00 03 01"]})
    panel = sweep_panel("0000", "0004", library)
    run(panel, ecu)

    assert [int.from_bytes(r[1:], "big") for r in ecu.requests] == [0, 2, 3, 4]
    data = json.loads(library.read_text(encoding="utf-8"))
    assert data["source"] == "Discovery"
    assert data["dids"] == [{"did": "0001", "description": "known"},
                            {"did": "0003", "description": "", "length": 1, "response": "01"}]


def test_sweep_refuses_library_of_other_ecu(app, tmp_path):
    library = tmp_path / "other.json"
    save_library(library, DiagnosticAddress("can1", 0x7E0, 0x7E8, False), {1}, "sweep")
    ecu = Ecu({})
    panel = sweep_panel("0000", "FFFF", library)
    run(panel, ecu)
    assert ecu.requests == []
    assert "belongs to TX 7E0 / RX 7E8" in panel.message.text()


def test_sweep_stops_when_service_is_refused(app, tmp_path):
    ecu = Ecu({0x0000: ["7F 22 7F"]})
    panel = sweep_panel("0000", "FFFF", tmp_path / "x.json")
    run(panel, ecu)
    assert len(ecu.requests) == 1
    assert "NRC 7F, service 22 not supported in active session" in panel.message.text()
    assert not (tmp_path / "x.json").exists()


def test_sweep_stops_when_ecu_is_silent(app, tmp_path):
    ecu = Ecu({did: [None] for did in range(10)})
    panel = sweep_panel("0000", "0009", tmp_path / "x.json")
    panel.timeout.setValue(50)
    run(panel, ecu)
    assert len(ecu.requests) == 3
    assert "ECU did not answer" in panel.message.text()


def test_stop_and_pause_during_sweep(app, tmp_path):
    library = tmp_path / "x.json"
    ecu = Ecu({0x0000: ["62 00 00 01"]})
    panel = sweep_panel("0000", "FFFF", library)
    clock = [1.0]
    with fake_isotp_socket(ecu), \
            patch("buslink.gui.discovery.time.monotonic", side_effect=lambda: clock[0]):
        panel.sweep_button.click()
        assert not panel.sweep_button.isEnabled() and panel.pause_button.isEnabled()
        panel.observe([])
        panel.pause_button.click()
        assert "Sweep paused at DID 0001" in panel.message.text()
        panel.observe([])
        panel.observe([])
        assert len(ecu.requests) == 2
        panel.pause_button.click()
        panel.observe([])
        assert len(ecu.requests) == 3
        panel.stop_button.click()
    assert panel._sweep is None and ecu.closed
    assert "Stopped" in panel.message.text() and "1 new saved" in panel.message.text()
    assert library_dids(library, ADDRESS) == {0}
    assert panel.sweep_button.isEnabled()


def test_sweep_over_usb_adapter_frames(app, tmp_path):
    library = tmp_path / "usb.json"
    sent = []
    panel = DiscoveryPanel(submit=lambda frame, cancelled: sent.append(frame) or True)
    panel.start_capture_session("sim")
    panel.set_read_connection(CanFrame)
    panel.mode.setCurrentIndex(SWEEP_MODE)
    panel.request_id.setText("744")
    panel.response_id.setText("7AE")
    panel.sweep_from.setText("10")
    panel.sweep_to.setText("11")
    panel._ask_sweep_library = lambda: library
    panel.sweep_button.click()
    assert sent[-1].data == bytes.fromhex("03 22 00 10 AA AA AA AA")
    panel.observe([(CanFrame(0x7AE, bytes.fromhex("03 7F 22 31")), False)])
    assert sent[-1].data == bytes.fromhex("03 22 00 11 AA AA AA AA")
    panel.observe([(CanFrame(0x7AE, bytes.fromhex("10 09 62 00 11 01 02 03")), False)])
    assert sent[-1].data == bytes.fromhex("30 00 05 AA AA AA AA AA")
    panel.observe([(CanFrame(0x7AE, bytes.fromhex("21 04 05 06")), False)])
    assert panel._sweep is None
    assert library_dids(library, DiagnosticAddress("sim", 0x744, 0x7AE, False)) == {0x0011}


def _adapter_sweep(tmp_path, first, last, sent, pump=None):
    panel = DiscoveryPanel(submit=lambda frame, cancelled: sent.append(frame) or True, pump=pump)
    panel.start_capture_session("sim")
    panel.set_read_connection(CanFrame)
    panel.mode.setCurrentIndex(SWEEP_MODE)
    panel.request_id.setText("744")
    panel.response_id.setText("7AE")
    panel.sweep_from.setText(first)
    panel.sweep_to.setText(last)
    panel.timeout.setValue(100)
    panel.extended_timeout.setValue(1000)
    library = tmp_path / "pending.json"
    panel._ask_sweep_library = lambda: library
    return panel, library


def test_adapter_sweep_keeps_ordered_nrc78_and_positive_frames_within_p2_star(app, tmp_path):
    sent = []
    panel, library = _adapter_sweep(tmp_path, "0101", "0102", sent)
    pending = CanFrame(0x7AE, bytes.fromhex("03 7F 22 78 AA AA AA AA"))
    with patch("buslink.gui.discovery.time.monotonic", return_value=10.0):
        panel.sweep_button.click()
    assert sent[-1].data == bytes.fromhex("03 22 01 01 AA AA AA AA")
    # NRC 78 and the positive answer in one batch, in bus order.
    panel.observe([(pending, False), (CanFrame(0x7AE, bytes.fromhex("04 62 01 01 5A AA AA AA")), False)],
                  now=10.01)
    assert sent[-1].data == bytes.fromhex("03 22 01 02 AA AA AA AA")
    request_time = panel._manual.deadline - 0.1
    # NRC 78 alone, then nothing past P2 but within P2*, then the answer.
    panel.observe([(pending, False)], now=request_time + 0.05)
    panel.observe([], now=request_time + 0.6)
    assert panel._manual is not None and panel.timeouts == 0
    panel.observe([(CanFrame(0x7AE, bytes.fromhex("04 62 01 02 5B AA AA AA")), False)],
                  now=request_time + 0.9)
    assert panel._sweep is None and panel.message.text().startswith("Sweep finished")
    assert library_dids(library, DiagnosticAddress("sim", 0x744, 0x7AE, False)) == {0x0101, 0x0102}
    assert panel.timeouts == 0


def test_deadline_is_checked_at_the_instant_the_inbox_was_read(app, tmp_path):
    sent = []
    panel, library = _adapter_sweep(tmp_path, "0101", "0101", sent)
    with patch("buslink.gui.discovery.time.monotonic", return_value=10.0):
        panel.sweep_button.click()
    deadline = panel._manual.deadline
    # The pump emptied the inbox just before P2 ended and finished after it; the answer that
    # arrived meanwhile is still queued, so this pass must not declare a timeout.
    with patch("buslink.gui.discovery.time.monotonic", return_value=deadline + 1):
        panel.observe([], now=deadline - 0.01)
    assert panel._manual is not None and panel.timeouts == 0
    panel.observe([(CanFrame(0x7AE, bytes.fromhex("04 62 01 01 5A AA AA AA")), False)], now=deadline + 0.02)
    assert panel.timeouts == 0
    assert library_dids(library, DiagnosticAddress("sim", 0x744, 0x7AE, False)) == {0x0101}


def test_sweep_timer_drains_queued_frames_before_it_checks_deadlines(app, tmp_path):
    sent, inbox = [], deque()
    panel = None

    def pump():
        frames = []
        while inbox:
            frames.append((inbox.popleft(), False))
        panel.observe(frames)

    panel, library = _adapter_sweep(tmp_path, "0101", "0101", sent, pump=pump)
    with patch("buslink.gui.discovery.time.monotonic", return_value=10.0):
        panel.sweep_button.click()
    deadline = panel._manual.deadline
    # NRC 78 and the answer reached the inbox in time, but no window pump ran before P2 ended.
    inbox.extend([CanFrame(0x7AE, bytes.fromhex("03 7F 22 78 AA AA AA AA")),
                  CanFrame(0x7AE, bytes.fromhex("04 62 01 01 5A AA AA AA"))])
    with patch("buslink.gui.discovery.time.monotonic", return_value=deadline + 0.05):
        panel._sweep_timer.timeout.emit()
    assert panel._sweep is None and panel.timeouts == 0
    assert library_dids(library, DiagnosticAddress("sim", 0x744, 0x7AE, False)) == {0x0101}


def test_panel_starts_without_creating_or_writing_the_did_folder(app, tmp_path):
    missing = tmp_path / "read-only" / "did-libraries"
    with patch("buslink.gui.discovery.did_library_location", return_value=missing):
        panel = DiscoveryPanel()
    assert panel.open_libraries.toolTip() == str(missing)
    assert not missing.exists() and not missing.parent.exists()
    with patch("buslink.gui.discovery.did_library_location", return_value=None):
        panel = DiscoveryPanel()
        assert "No application data folder" in panel.open_libraries.toolTip()
        panel.open_libraries.click()
    assert "Cannot create the DID folder" in panel.message.text()


def test_unavailable_did_folder_lets_the_user_choose_another_location(app, tmp_path):
    from buslink.gui import discovery
    blocked = tmp_path / "blocked"
    blocked.write_text("not a folder")  # mkdir and writes below it fail on every platform
    chosen = tmp_path / "elsewhere" / "ecu"
    starts = []

    def dialog(parent, title, start, *args, **kwargs):
        starts.append(start)
        return (str(blocked / "ecu.json") if len(starts) == 1 else str(chosen)), ""

    panel = sweep_panel("0000", "0000", None)
    del panel._ask_sweep_library
    with patch.object(discovery, "did_library_location", return_value=blocked / "did-libraries"), \
            patch.object(discovery.QFileDialog, "getSaveFileName", side_effect=dialog):
        run(panel, Ecu({0x0000: ["62 00 00 01"]}))
    assert starts[0] == str(Path.home())  # the default folder could not be created
    assert starts[1] == str(blocked / "ecu.json")  # asked again after the unwritable choice
    assert library_dids(chosen.with_name("ecu.json"), ADDRESS) == {0}
    assert "ecu.json" in panel.message.text()

    # Saving observed DIDs: a failed write keeps the DIDs and asks for another location.
    panel = DiscoveryPanel()
    starts.clear()
    target = tmp_path / "saved.json"
    occupied = tmp_path / "existing.json"
    occupied.write_bytes(b"existing library")
    answers = iter([str(blocked / "x.json"), str(occupied), str(target)])
    with patch.object(discovery, "did_library_location", return_value=None), \
            patch.object(discovery.QFileDialog, "getSaveFileName",
                         side_effect=lambda *a, **k: (next(answers), "")):
        panel._choose_library_file(ADDRESS, {0x0001: b"\x01"}, "Discovery")
    assert library_dids(target, ADDRESS) == {1}
    assert occupied.read_bytes() == b"existing library"
    assert panel.message.text() == "Saved 1 DIDs to saved.json"


def test_sweep_button_explains_missing_connection_and_stops_monitoring(app, tmp_path):
    panel = DiscoveryPanel()
    panel.mode.setCurrentIndex(SWEEP_MODE)
    assert panel.sweep_button.isEnabled()
    panel.sweep_button.click()
    assert "Connect a CAN interface first" in panel.message.text()

    panel = sweep_panel("0000", "0000", tmp_path / "x.json")
    panel.running = True  # passive monitoring left running
    panel._controls()
    assert panel.sweep_button.isEnabled()
    run(panel, Ecu({0x0000: ["62 00 00 01"]}))
    assert not panel.running
    assert library_dids(tmp_path / "x.json", ADDRESS) == {0}


def test_open_did_folder_button(app, tmp_path):
    panel = DiscoveryPanel()
    with patch("buslink.gui.discovery.did_library_folder", return_value=tmp_path), \
            patch("buslink.gui.discovery.QDesktopServices.openUrl", return_value=True) as opened:
        panel.open_libraries.click()
    url = opened.call_args.args[0]
    assert url.isLocalFile()
    # QUrl uses forward slashes on every platform; compare paths, not strings.
    assert Path(url.toLocalFile()) == tmp_path


def test_sweep_stores_values_and_refreshes_known_dids(app, tmp_path):
    library = tmp_path / "ecu.json"
    save_library(library, ADDRESS, {0x0001: None, 0x0005: b"\x01"}, "Discovery")
    update_descriptions(library, {0x0005: "Napięcie"})

    ecu = Ecu({0x0001: ["62 00 01 41 42 43"], 0x0005: ["62 00 05 02"], 0x0002: ["62 00 02 FF"]})
    panel = sweep_panel("0000", "FFFF", library)
    panel.sweep_scope.setCurrentIndex(SWEEP_KNOWN)
    run(panel, ecu)
    assert [int.from_bytes(r[1:], "big") for r in ecu.requests] == [0x0001, 0x0005]
    assert load_library(library)["dids"] == [
        {"did": "0001", "description": "", "length": 3, "response": "41 42 43"},
        {"did": "0005", "description": "Napięcie", "length": 1, "response": "02"}]
    assert "0 new saved" in panel.message.text()

    panel = sweep_panel("0000", "0002", library)
    panel.sweep_scope.setCurrentIndex(SWEEP_RANGE)
    ecu = Ecu({0x0001: ["62 00 01 41 42 44"], 0x0002: ["62 00 02 FF"]})
    run(panel, ecu)
    assert len(ecu.requests) == 3
    assert [e.get("response") for e in load_library(library)["dids"]] == ["41 42 44", "FF", "02"]


def test_nrc_31_never_fills_the_table_during_sweep(app, tmp_path):
    ecu = Ecu({0x0000: ["7F 22 33"], 0x0002: ["62 00 02 01"]})
    panel = sweep_panel("0000", "0003", tmp_path / "x.json")
    panel.negative_check.setChecked(True)
    run(panel, ecu)
    assert [row.status for row in panel.model.rows] == ["NRC 33", "Positive"]


def test_export_reports_rows_dropped_from_table(app, tmp_path):
    from buslink.gui.discovery import Result
    panel = DiscoveryPanel()
    panel.model.append([Result(b"\x22", b"", "7AE", "NRC 31", 0.0)] * (MAX_ROWS + 5))
    with patch("buslink.gui.discovery.QFileDialog.getSaveFileName", return_value=(str(tmp_path / "d.csv"), "")):
        panel.export()
    assert panel.model.dropped == 5
    assert "5 older rows were no longer in the table" in panel.message.text()


def test_library_dialog_edits_descriptions_and_exports_complete_csv(app, tmp_path):
    library = tmp_path / "ecu.json"
    values = {did: bytes((did & 0xFF,)) for did in range(0x100, 0x100 + 494)}
    values[0x0050] = b"=SUM"
    save_library(library, ADDRESS, values, "sweep")

    dialog = DidLibraryDialog(library)
    assert dialog.table.rowCount() == 495
    assert dialog.table.item(0, HEX).text() == "3D 53 55 4D"
    assert not dialog.save_button.isEnabled()
    dialog.table.item(0, DESCRIPTION).setText("  Formula  ")
    assert dialog.save_button.isEnabled() and dialog.windowTitle().endswith("*")
    # A sweep adds a DID while the dialog is open; saving descriptions must keep it.
    add_to_library(library, ADDRESS, {0xF190: b"VIN"}, "sweep")
    assert dialog.save()
    data = load_library(library)
    assert data["dids"][0] == {"did": "0050", "description": "Formula", "length": 4, "response": "3D 53 55 4D"}
    assert data["dids"][-1]["did"] == "F190"
    assert dialog.table.rowCount() == 496

    add_to_library(library, ADDRESS, {0x0325: bytes(range(0x30, 0x30 + 20)), 0x0001: None}, "sweep")
    with patch("buslink.gui.did_library_view.QFileDialog.getSaveFileName",
               return_value=(str(tmp_path / "ecu"), "")):
        dialog.export_text()
    text = (tmp_path / "ecu.txt").read_text(encoding="utf-8")
    assert text.startswith("BusLink DID library: ecu\n"
                           "Address: TX 744 -> RX 7AE (11-bit), channel can1\n"
                           "DIDs: 498 (497 with stored value)\n\n"
                           "DID 0001\n  (no stored value)\n")
    assert "\nDID 0050  Formula\n  Length: 4 bytes\n  0000  3D 53 55 4D" in text
    assert ("\nDID 0325\n  Length: 20 bytes\n"
            "  0000  30 31 32 33 34 35 36 37 38 39 3A 3B 3C 3D 3E 3F  |0123456789:;<=>?|\n"
            f"  0010  {'40 41 42 43':<47}  |@ABC|\n") in text
    assert text.count("\nDID ") == 498
    assert text.endswith("|VIN|\n")

    dialog.search.setText("formula")
    assert [r for r in range(dialog.table.rowCount()) if not dialog.table.isRowHidden(r)] == [0]
