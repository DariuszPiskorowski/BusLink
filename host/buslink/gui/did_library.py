"""Build separate DID libraries from observed positive responses."""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Iterable

from ..socketcan import FD_LENGTHS
from .isotp_socket import IsoTpReceiver

_CAN_LOG = re.compile(
    r"^(?:\([0-9.]+\)\s+)?(?P<channel>\S+)\s+(?P<id>[0-9A-Fa-f]{3}|[0-9A-Fa-f]{8})"
    r"(?:(?P<separator>#{1,2})(?P<compact>[0-9A-Fa-f]*)|"
    r"\s+\[(?P<length>\d+)\]\s*(?P<spaced>(?:[0-9A-Fa-f]{2}\s*)*))$"
)


@dataclass(frozen=True)
class DiagnosticAddress:
    channel: str
    tx_id: int
    rx_id: int
    extended: bool

    def format_id(self, can_id: int) -> str:
        return f"{can_id:08X}" if self.extended else f"{can_id:03X}"


def confirmed_did(request: bytes, response: bytes) -> int | None:
    if len(request) == 3 and request[0] == 0x22 and response.startswith(b"\x62" + request[1:]):
        return int.from_bytes(request[1:], "big")
    return None


def read_candump(lines: Iterable[str], address: DiagnosticAddress) -> set[int]:
    """Accept candump -L and standard candump frame lines for a single physical pair."""
    dids = set()
    rx = IsoTpReceiver()
    pending = b""
    pending_fd = False
    for line in lines:
        match = _CAN_LOG.fullmatch(line.strip())
        if match is None or match["channel"] != address.channel:
            continue
        can_id = int(match["id"], 16)
        if (len(match["id"]) == 8) != address.extended or can_id not in (address.tx_id, address.rx_id):
            continue
        fd = match["separator"] == "##"
        try:
            if match["separator"] is None:
                payload = bytes.fromhex(match["spaced"])
                if len(payload) != int(match["length"]):
                    continue
                fd = len(payload) > 8
            else:
                compact = match["compact"]
                payload = bytes.fromhex(compact[1:] if fd else compact)
        except ValueError:
            continue
        if len(payload) not in (FD_LENGTHS if fd else range(1, 9)) or not payload:
            continue
        if can_id == address.tx_id:
            if payload[0] >> 4 == 3:  # Existing tester's flow control.
                continue
            rx = IsoTpReceiver()
            pending = b""
            if payload[0] >> 4 != 0:
                continue
            try:
                request = IsoTpReceiver().feed(payload, fd)
            except ValueError:
                continue
            if request and len(request) == 3 and request[0] == 0x22:
                pending, pending_fd = request, fd
            continue
        if not pending or pending_fd != fd:
            continue
        try:
            response = rx.feed(payload, fd)
        except ValueError:
            pending = b""
            continue
        if response is None:
            continue
        did = confirmed_did(pending, response)
        if did is not None:
            dids.add(did)
            pending = b""
        elif response[:2] == b"\x7f\x22" and response != b"\x7f\x22\x78":
            pending = b""
    return dids


def save_library(path: Path, address: DiagnosticAddress, dids: set[int], source: str) -> None:
    """Publish a complete file exclusively, preserving any library already at this path."""
    if not dids:
        raise ValueError("No matching ReadDataByIdentifier responses")
    data = {
        "version": 1,
        "name": path.stem,
        "source": source,
        "address": {
            "channel": address.channel,
            "tx_id": address.format_id(address.tx_id),
            "rx_id": address.format_id(address.rx_id),
            "extended": address.extended,
        },
        "dids": [{"did": f"{did:04X}", "description": ""} for did in sorted(dids)],
    }
    staged = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as output:
            staged = Path(output.name)
            json.dump(data, output, ensure_ascii=False, indent=2)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        os.link(staged, path)
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)
