"""User configuration for transmit definitions and trace descriptions."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from PySide6.QtCore import QIODevice, QSaveFile, QStandardPaths

from ..fd_profile import CanProfile, FDProfile
from ..protocol import CAN_BITRATES
from ..socketcan import FD_LENGTHS

SCHEMA_VERSION = 2
THEME_NAMES = ("dark", "light")
DEFAULT_THEME = THEME_NAMES[0]


@dataclass(frozen=True, order=True)
class DescriptionKey:
    channel: str
    extended: bool
    can_id: int
    fd: bool
    rtr: bool
    payload: bytes
    tx: bool

    def _validate(self) -> None:
        _validate_id(self.can_id, self.extended)
        if not isinstance(self.channel, str):
            raise ValueError("Invalid Trace channel")
        self.channel.encode("utf-8")
        if any(type(flag) is not bool for flag in (self.fd, self.rtr, self.tx)):
            raise ValueError("Invalid Trace frame flags")
        lengths = FD_LENGTHS if self.fd else range(9)
        if (not isinstance(self.payload, bytes) or len(self.payload) not in lengths
                or self.rtr and (self.fd or self.payload)):
            raise ValueError("Invalid Trace payload")

    @classmethod
    def from_json(cls, *, payload: str, **fields) -> DescriptionKey:
        if not isinstance(payload, str):
            raise ValueError("Invalid Trace payload")
        key = cls(payload=bytes.fromhex(payload), **fields)
        key._validate()
        return key


def _validate_id(can_id: int, extended: bool) -> None:
    if type(extended) is not bool or type(can_id) is not int:
        raise ValueError("Invalid CAN identifier or format")
    if not 0 <= can_id <= (0x1FFFFFFF if extended else 0x7FF):
        raise ValueError("CAN ID is out of range")


@dataclass(frozen=True)
class TxDefinition:
    can_id: int
    extended: bool
    payload: str
    dlc: int
    rtr: bool
    cyclic: bool
    cycle_ms: int
    description: str

    def __post_init__(self) -> None:
        _validate_id(self.can_id, self.extended)
        if type(self.rtr) is not bool or type(self.cyclic) is not bool:
            raise ValueError("Invalid RTR or cyclic setting")
        if type(self.cycle_ms) is not int or not 1 <= self.cycle_ms <= 2_147_483_647:
            raise ValueError("Cycle must be between 1 and 2147483647 ms")
        if not isinstance(self.payload, str) or not isinstance(self.description, str):
            raise ValueError("Payload and description must be text")
        self.description.encode("utf-8")
        data = bytes.fromhex(self.payload)
        lengths = range(9) if self.rtr else FD_LENGTHS
        if type(self.dlc) is not int or self.dlc != len(data) or self.dlc not in lengths:
            raise ValueError("Payload length does not match a valid DLC")


CLASSIC_LENGTHS = range(9)


def classic_rows(rows: list[TxDefinition]) -> list[TxDefinition]:
    """Rows of a classic CAN profile: the USB adapter sends at most 8 data bytes."""
    for number, row in enumerate(rows, 1):
        if row.dlc not in CLASSIC_LENGTHS:
            raise ValueError(f"Transmit row {number}: classic CAN frames carry at most 8 data bytes")
    return rows


@dataclass(frozen=True)
class ConnectionSettings:
    port: str = ""
    fd: bool = False
    bitrate: int = 500_000
    fd_profile: str = ""

    def __post_init__(self) -> None:
        if (not isinstance(self.fd_profile, str) or not isinstance(self.port, str) or type(self.fd) is not bool
                or type(self.bitrate) is not int or self.bitrate not in CAN_BITRATES):
            raise ValueError("Invalid CAN connection settings")
        self.port.encode("utf-8")


class CanConfig:
    def __init__(self, path: Path | None = None) -> None:
        if path is None:
            # An empty location means none is available; never fall back to the working folder.
            base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppConfigLocation)
            path = Path(base) / "can.json" if base else None
        self.path: Path | None = path
        self.tx_frames: list[TxDefinition] = []
        self.fd_profiles: dict[str, FDProfile] = {}
        self.profile_frames: dict[str, list[TxDefinition]] = {}
        # Classic CAN profiles live in their own optional keys, so older versions keep loading the file.
        self.can_profiles: dict[str, CanProfile] = {}
        self.can_profile_frames: dict[str, list[TxDefinition]] = {}
        self.can_profile = ""
        self.connection = ConnectionSettings()
        self.theme = DEFAULT_THEME
        self.discovery_masked = True
        self.descriptions: dict[DescriptionKey, str] = {}
        self.legacy_descriptions: list[dict] = []
        self.needs_migration = False
        self.load_error = ""
        try:
            if self.path is not None:
                self._load()
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, KeyError, RecursionError) as exc:
            self.load_error = f"Cannot load {self.path}: {exc}. The file is preserved."

    def _load(self) -> None:
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        if (not isinstance(raw, dict) or type(raw.get("version")) is not int
                or raw["version"] not in (1, SCHEMA_VERSION)):
            raise ValueError("Unsupported CAN configuration version")
        legacy = raw["version"] == 1
        tx_frames = raw["tx_frames"]
        entries = [] if legacy else raw["trace_descriptions"]
        archived = raw["trace_descriptions"] if legacy else raw["legacy_trace_descriptions"]
        if not all(isinstance(section, list) for section in (tx_frames, entries, archived)):
            raise ValueError("Invalid CAN configuration sections")
        frames = [TxDefinition(**row) for row in tx_frames]
        connection = ConnectionSettings(**raw.get("connection", {}))
        profiles = {}
        for row in raw.get("fd_profiles", []):
            profile = FDProfile.from_json(**row)
            if profile.name in profiles:
                raise ValueError("Duplicate FD profile")
            profiles[profile.name] = profile
        saved_frames = raw.get("profile_frames", {})
        if not isinstance(saved_frames, dict) or saved_frames.keys() - profiles.keys():
            raise ValueError("Invalid transmit profile list")
        profile_frames = {}
        for profile_name in profiles:
            # Seed pre-profile configurations once. A saved empty table stays empty.
            if profile_name not in saved_frames:
                profile_frames[profile_name] = frames.copy()
                continue
            rows = saved_frames[profile_name]
            if not isinstance(rows, list):
                raise ValueError("Invalid profile frames")
            profile_frames[profile_name] = [TxDefinition(**row) for row in rows]
        if connection.fd_profile and connection.fd_profile not in profiles:
            # Older versions could select a built-in profile absent from the saved list.
            if connection.fd_profile != "VAG TSG3 · 85E 959 593 E":
                raise ValueError("Unknown FD profile")
            connection = ConnectionSettings(connection.port, connection.fd, connection.bitrate)
        can_profiles = {}
        rows = raw.get("can_profiles", [])
        if not isinstance(rows, list):
            raise ValueError("Invalid CAN profile list")
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError("Invalid CAN profile")
            profile = CanProfile(**row)
            if profile.name in can_profiles:
                raise ValueError("Duplicate CAN profile")
            can_profiles[profile.name] = profile
        saved_frames = raw.get("can_profile_frames", {})
        if not isinstance(saved_frames, dict) or saved_frames.keys() - can_profiles.keys():
            raise ValueError("Invalid CAN profile frame list")
        can_profile_frames = {}
        for profile_name in can_profiles:
            rows = saved_frames.get(profile_name, [])
            if not isinstance(rows, list):
                raise ValueError("Invalid CAN profile frames")
            can_profile_frames[profile_name] = classic_rows([TxDefinition(**row) for row in rows])
        selected = raw.get("can_profile", "")
        if not isinstance(selected, str):
            raise ValueError("Invalid CAN profile selection")
        descriptions = {}
        for entry in entries:
            fields = dict(entry)
            description = fields.pop("description")
            if not isinstance(description, str):
                raise ValueError("Invalid Trace description")
            description.encode("utf-8")
            key = DescriptionKey.from_json(**fields)
            if key in descriptions:
                raise ValueError("Duplicate Trace description")
            descriptions[key] = description
        name = raw.get("theme", DEFAULT_THEME)
        self.theme = name if name in THEME_NAMES else DEFAULT_THEME
        masked = raw.get("discovery_masked", True)
        self.discovery_masked = masked if isinstance(masked, bool) else True
        self.tx_frames = frames
        self.fd_profiles = profiles
        self.profile_frames = profile_frames
        self.can_profiles = can_profiles
        self.can_profile_frames = can_profile_frames
        self.can_profile = selected if selected in can_profiles else ""
        self.connection = connection
        self.descriptions.update(descriptions)
        # ID-only entries lack the information needed to identify a message.
        self.legacy_descriptions = archived
        self.needs_migration = legacy

    def save(self, tx_frames: list[TxDefinition]) -> None:
        if self.load_error:
            raise ValueError(self.load_error)
        if self.path is None:
            raise OSError("no configuration folder is available; changes last until BusLink closes")
        raw = {
            "version": SCHEMA_VERSION,
            "connection": asdict(self.connection),
            "fd_profiles": [asdict(p) for p in self.fd_profiles.values()],
            "profile_frames": {
                name: [asdict(row) for row in self.profile_frames.get(name, tx_frames)]
                for name in self.fd_profiles
            },
            "can_profiles": [asdict(p) for p in self.can_profiles.values()],
            "can_profile_frames": {
                name: [asdict(row) for row in classic_rows(self.can_profile_frames.get(name, []))]
                for name in self.can_profiles
            },
            "can_profile": self.can_profile if self.can_profile in self.can_profiles else "",
            "theme": self.theme,
            "discovery_masked": self.discovery_masked,
            "tx_frames": [asdict(row) for row in tx_frames],
            "trace_descriptions": [
                {**asdict(key), "payload": key.payload.hex(" ").upper(), "description": text}
                for key, text in sorted(self.descriptions.items())
            ],
            "legacy_trace_descriptions": self.legacy_descriptions,
        }
        payload = (json.dumps(raw, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        output = QSaveFile(str(self.path))
        output.setDirectWriteFallback(False)
        if not output.open(QIODevice.OpenModeFlag.WriteOnly):
            raise OSError(output.errorString())
        if output.write(payload) != len(payload):
            output.cancelWriting()
            raise OSError(output.errorString())
        if not output.commit():
            raise OSError(output.errorString())
        self.tx_frames = tx_frames
        self.needs_migration = False
