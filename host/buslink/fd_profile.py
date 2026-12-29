"""Named CAN settings, independent of the selected channel.

FDProfile holds SocketCAN CAN FD timing. CanProfile is the classic CAN counterpart used by the
USB adapter (and SocketCAN in CAN mode): a bit rate with its own transmit list.
"""
from dataclasses import dataclass

from .protocol import CAN_BITRATES


@dataclass(frozen=True)
class Timing:
    tq: int
    prop_seg: int
    phase_seg1: int
    phase_seg2: int
    sjw: int

    def values(self):
        return self.tq, self.prop_seg, self.phase_seg1, self.phase_seg2, self.sjw

    def validate(self, rate: int):
        if any(type(n) is not int or not 1 <= n <= limit
               for n, limit in zip(self.values(), (100_000, 256, 256, 256, 256))):
            raise ValueError("Invalid bit timing")
        if self.sjw > min(self.phase_seg1, self.phase_seg2):
            raise ValueError("SJW exceeds a phase segment")
        if 1_000_000_000 // (self.tq * (1 + self.prop_seg + self.phase_seg1 + self.phase_seg2)) != rate:
            raise ValueError(f"Time quantum and segments do not produce {rate} bit/s")

    def matches(self, actual):
        return all(actual.get(k) == v for k, v in vars(self).items())


def validate_profile_name(name) -> None:
    if not isinstance(name, str) or not name.strip() or len(name) > 60:
        raise ValueError("Enter a profile name (1–60 characters)")
    name.encode("utf-8")


@dataclass(frozen=True)
class CanProfile:
    name: str
    bitrate: int

    def __post_init__(self):
        validate_profile_name(self.name)
        if type(self.bitrate) is not int or self.bitrate not in CAN_BITRATES:
            raise ValueError("Select a supported CAN bit rate")


@dataclass(frozen=True)
class FDProfile:
    name: str
    bitrate: int
    data_bitrate: int
    nominal: Timing | None = None
    data: Timing | None = None

    def __post_init__(self):
        validate_profile_name(self.name)
        if (type(self.bitrate) is not int or self.bitrate not in CAN_BITRATES
                or type(self.data_bitrate) is not int or not self.bitrate <= self.data_bitrate <= 8_000_000):
            raise ValueError("Data rate must be between the nominal rate and 8 Mbit/s")
        if (self.nominal is None) != (self.data is None):
            raise ValueError("Specify timing for both phases")
        if self.nominal:
            self.nominal.validate(self.bitrate)
            self.data.validate(self.data_bitrate)

    @classmethod
    def from_json(cls, **fields):
        for key in ("nominal", "data"):
            if fields.get(key) is not None:
                fields[key] = Timing(**fields[key])
        return cls(**fields)
