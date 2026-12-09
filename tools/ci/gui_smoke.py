"""GUI smoke test from the installed package, without changing the application.

Creates the real MainWindow (Qt `offscreen` platform unless QT_QPA_PLATFORM is set),
connects it to the built-in simulator through the normal Connect button, lets the event
loop run until frames have been received, then closes the window cleanly.

Usage: python tools/ci/gui_smoke.py [--seconds 10]
"""
from __future__ import annotations

import argparse
import os
import sys
import time


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=10.0, help="maximum time to wait for frames")
    args = ap.parse_args(argv)
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    from PySide6 import __version__ as pyside_version
    from PySide6.QtWidgets import QApplication

    import buslink
    from buslink.gui.app import MainWindow
    from buslink.gui.theme import apply_theme
    from buslink.transport import SIM_URL

    def log(message, stream=None):
        stream = stream or sys.stdout
        if stream is not None:
            print(message, file=stream)

    log(f"buslink {buslink.__version__} from {os.path.dirname(buslink.__file__)}")
    log(f"PySide6 {pyside_version}, platform {os.environ['QT_QPA_PLATFORM']}")
    app = QApplication([sys.argv[0]])
    app.setApplicationName("BusLink")
    apply_theme(app)
    win = MainWindow()
    idx = win.port.findData(SIM_URL)
    if idx < 0:
        log("ERROR: simulator entry missing from the port list", stream=sys.stderr)
        return 1
    win.port.setCurrentIndex(idx)
    win.show()
    win.connect_btn.setChecked(True)
    if win.device is None:
        log("ERROR: connecting to the simulator failed", stream=sys.stderr)
        return 1

    deadline = time.monotonic() + args.seconds
    while time.monotonic() < deadline and win._rx_total == 0:
        app.processEvents()
        time.sleep(0.02)
    rx = win._rx_total
    title = win.windowTitle()
    status = win.st_device.text()
    win.close()
    app.processEvents()

    log(f"window title: {title!r}; status: {status!r}; frames received: {rx}")
    if title != f"BusLink {buslink.__version__}":
        log("ERROR: unexpected window title", stream=sys.stderr)
        return 1
    if rx == 0:
        log("ERROR: no frames reached the GUI", stream=sys.stderr)
        return 1
    if win.device is not None:
        log("ERROR: window close did not disconnect the device", stream=sys.stderr)
        return 1
    log("GUI smoke OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
