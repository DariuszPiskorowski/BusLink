"""Fake Linux SocketCAN ISO-TP sockets in tests that also run on Windows.

Windows CPython has no ``socket.AF_CAN`` or ``socket.CAN_ISOTP``, so production ``IsoTpSocket``
correctly refuses to start there. Tests that replace ``socket.socket`` with a fake transport
supply the Linux constants for exactly as long as the fake is installed. Constants that the
platform already provides (Linux) are left untouched, and the production guard is not bypassed
outside these blocks.
"""
import socket
from contextlib import ExitStack, contextmanager
from unittest.mock import patch

# Values from <linux/socket.h>, <linux/can.h> and <bits/socket.h>.
LINUX_SOCKETCAN = {"AF_CAN": 29, "CAN_ISOTP": 6, "MSG_TRUNC": 0x20}


@contextmanager
def fake_isotp_socket(transport):
    """Install ``transport`` as the ISO-TP socket; yields the ``socket.socket`` mock."""
    with ExitStack() as stack:
        for name, value in LINUX_SOCKETCAN.items():
            if not hasattr(socket, name):
                stack.enter_context(patch.object(socket, name, value, create=True))
        yield stack.enter_context(patch("buslink.gui.isotp_socket.socket.socket", return_value=transport))
