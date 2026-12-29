"""Build separate DID libraries from observed positive responses."""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Iterable, Mapping, TextIO

from ..socketcan import FD_LENGTHS
from .isotp_socket import IsoTpReceiver
from .trace import ASCII_TRANSLATION

TEXT_BYTES_PER_LINE = 16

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


def read_candump(lines: Iterable[str], address: DiagnosticAddress) -> dict[int, bytes]:
    """Accept candump -L and standard candump frame lines for a single physical pair.

    Returns each confirmed DID with the data record of its last positive response.
    """
    dids: dict[int, bytes] = {}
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
            dids[did] = response[3:]
            pending = b""
        elif response[:2] == b"\x7f\x22" and response != b"\x7f\x22\x78":
            pending = b""
    return dids


def _entry(did: int, data: bytes | None, description: str = "") -> dict:
    entry = {"did": f"{did:04X}", "description": description}
    if data is not None:
        entry["length"] = len(data)
        entry["response"] = data.hex(" ").upper()
    return entry


def _as_values(dids: Mapping[int, bytes | None] | Iterable[int]) -> dict[int, bytes | None]:
    return dict(dids) if isinstance(dids, Mapping) else dict.fromkeys(dids)


def entry_data(entry: dict) -> bytes | None:
    """The stored data record (response after 62 + DID), or None if it was never stored."""
    response = entry.get("response")
    return None if response is None else bytes.fromhex(response)


def save_library(path: Path, address: DiagnosticAddress, dids: Mapping[int, bytes | None] | Iterable[int],
                 source: str) -> None:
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
        "dids": [_entry(did, value) for did, value in sorted(_as_values(dids).items())],
    }
    _publish(path, data, replace=False)


def load_library(path: Path) -> dict:
    """Read and check a library file of any address."""
    data = json.loads(path.read_text(encoding="utf-8"))
    try:
        stored = data["address"]
        if data["version"] != 1:
            raise ValueError
        int(stored["tx_id"], 16), int(stored["rx_id"], 16), bool(stored["extended"])
        for entry in data["dids"]:
            if not 0 <= int(entry["did"], 16) <= 0xFFFF or not isinstance(entry.get("description", ""), str):
                raise ValueError
            entry_data(entry)
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"{path.name} is not a BusLink DID library") from exc
    return data


def _load_library(path: Path, address: DiagnosticAddress) -> dict:
    """Read a library and check that it belongs to the same request/response CAN IDs."""
    data = load_library(path)
    stored = data["address"]
    same = (bool(stored["extended"]) == address.extended and int(stored["tx_id"], 16) == address.tx_id
            and int(stored["rx_id"], 16) == address.rx_id)
    if not same:
        raise ValueError(f"{path.name} belongs to TX {stored['tx_id']} / RX {stored['rx_id']}; "
                         "choose a library for the selected CAN IDs")
    return data


def library_dids(path: Path, address: DiagnosticAddress) -> set[int]:
    """DIDs already stored in the library at path (empty if it does not exist yet)."""
    try:
        data = _load_library(path, address)
    except FileNotFoundError:
        return set()
    return {int(entry["did"], 16) for entry in data["dids"]}


def add_to_library(path: Path, address: DiagnosticAddress,
                   dids: Mapping[int, bytes | None] | Iterable[int], source: str) -> int:
    """Create the library or merge DIDs into it; return how many DIDs were new.

    New DIDs are added with their data record. For DIDs already present the stored response is
    replaced by the newly read one; descriptions are never touched.
    """
    values = _as_values(dids)
    if not values:
        return 0
    try:
        save_library(path, address, values, source)
        return len(values)
    except FileExistsError:
        pass
    data = _load_library(path, address)
    entries = {int(entry["did"], 16): entry for entry in data["dids"]}
    added = changed = 0
    for did, value in values.items():
        entry = entries.get(did)
        if entry is None:
            entries[did] = _entry(did, value)
            added += 1
        elif value is not None and entry_data(entry) != value:
            entry.update(_entry(did, value, entry.get("description", "")))
            changed += 1
    if added or changed:
        data["dids"] = [entries[did] for did in sorted(entries)]
        _publish(path, data, replace=True)
    return added


def update_descriptions(path: Path, descriptions: Mapping[int, str]) -> None:
    """Store edited descriptions, re-reading the file so concurrent sweep results are kept."""
    data = load_library(path)
    entries = {int(entry["did"], 16): entry for entry in data["dids"]}
    missing = descriptions.keys() - entries.keys()
    if missing:
        raise ValueError(f"DID {min(missing):04X} is no longer in {path.name}")
    for did, description in descriptions.items():
        entries[did]["description"] = description
    _publish(path, data, replace=True)


def write_library_text(data: dict, output: TextIO) -> None:
    """Write every DID as plain text: a header line, then a hex dump with offsets and ASCII.

    Plain text keeps DIDs and hex bytes exactly as written (spreadsheets turn "0325" into 325).
    """
    address = data["address"]
    entries = data["dids"]
    stored = sum(1 for entry in entries if "response" in entry)
    width = TEXT_BYTES_PER_LINE
    output.write(f"BusLink DID library: {data.get('name', '')}\n")
    output.write(f"Address: TX {address['tx_id']} -> RX {address['rx_id']} "
                 f"({'29' if address['extended'] else '11'}-bit), channel {address['channel']}\n")
    output.write(f"DIDs: {len(entries)} ({stored} with stored value)\n")
    for entry in entries:
        description = entry.get("description", "").strip()
        output.write(f"\nDID {entry['did']}" + (f"  {description}" if description else "") + "\n")
        value = entry_data(entry)
        if value is None:
            output.write("  (no stored value)\n")
            continue
        output.write(f"  Length: {len(value)} bytes\n")
        for offset in range(0, len(value), width):
            chunk = value[offset:offset + width]
            text = chunk.translate(ASCII_TRANSLATION).decode("ascii")
            output.write(f"  {offset:04X}  {chunk.hex(' ').upper():<{width * 3 - 1}}  |{text}|\n")


def check_library_location(path: Path) -> None:
    """Raise OSError unless a library can be published at path (as _publish writes it)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent):
        pass
    if path.exists():
        if not path.is_file():
            raise OSError(f"{path.name} is not a regular file")
        if not os.access(path, os.W_OK):
            raise PermissionError(f"{path.name} is read-only")


def _publish(path: Path, data: dict, *, replace: bool) -> None:
    """Write a complete file next to path, then link it in (exclusive) or replace atomically."""
    staged = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as output:
            staged = Path(output.name)
            json.dump(data, output, ensure_ascii=False, indent=2)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        if replace:
            os.replace(staged, path)
            staged = None
        else:
            os.link(staged, path)
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)
