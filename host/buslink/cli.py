"""Command-line tool: buslink ports | info | dump | send | lin | stats"""
from __future__ import annotations

import argparse
import sys
import time

from . import protocol as p
from .device import Device, DeviceError
from .logfile import format_data, format_id, open_writer, parse_frame_spec
from .transport import SIM_URL, list_ports

MODES = {"normal": p.CanMode.NORMAL, "listen": p.CanMode.LISTEN_ONLY,
         "loopback": p.CanMode.LOOPBACK, "silent-loopback": p.CanMode.SILENT_LOOPBACK}


def _bitrate(text: str) -> int:
    value = text.lower().replace("k", "000").replace("m", "000000")
    rate = int(float(value))
    if rate == 83_000:
        rate = 83_333
    if rate not in p.CAN_BITRATES:
        raise argparse.ArgumentTypeError(
            "supported: " + ", ".join(str(b) for b in p.CAN_BITRATES))
    return rate


def _int(text: str) -> int:
    return int(text, 0)


def _print_frame(start_us: int, frame: p.CanFrame, tx: bool) -> None:
    t = (frame.timestamp_us - start_us) / 1e6
    print(f"{t:12.6f}  {'TX' if tx else 'RX'}  {format_id(frame):>8}  [{frame.dlc}]  {format_data(frame)}")


def cmd_ports(args) -> int:
    ports = list_ports()
    print(f"{SIM_URL:12} built-in simulator")
    for port in ports:
        mark = "  <- BusLink?" if port.likely_ours else ""
        print(f"{port.device:12} {port.description}{mark}")
    return 0


def cmd_info(args) -> int:
    with Device(args.port) as dev:
        info = dev.info
        print(f"name       {info.name}")
        print(f"firmware   {info.firmware_str}")
        print(f"protocol   v{info.protocol}")
        print(f"caps       {', '.join(c.name for c in p.Caps if c in info.caps)}")
        print(f"uid        {info.uid.hex().upper()}")
    return 0


def cmd_dump(args) -> int:
    fh = writer = None
    if args.log:
        fh, writer = open_writer(args.log)
    count = 0
    start = None
    with Device(args.port) as dev:
        for index, spec in enumerate(args.filter or []):
            fid, _, mask = spec.partition(":")
            extended = len(fid) == 8
            default_mask = "1FFFFFFF" if extended else "7FF"
            dev.set_filter(index, int(fid, 16), int(mask or default_mask, 16), extended)
        dev.can_open(args.bitrate, MODES[args.mode])
        deadline = time.monotonic() + args.duration if args.duration else None
        try:
            while True:
                if deadline and time.monotonic() >= deadline:
                    break
                msg = dev.recv(timeout=0.2)
                if msg is None:
                    continue
                if isinstance(msg, p.CanRx):
                    tx = isinstance(msg, p.CanTxDone)
                    if start is None:
                        start = msg.frame.timestamp_us
                    if not args.quiet:
                        _print_frame(start, msg.frame, tx)
                    if writer:
                        writer.write(msg.frame, tx)
                    count += 1
                    if args.count and count >= args.count:
                        break
                elif isinstance(msg, p.CanStatus):
                    print(f"# bus state {msg.state.name}  TEC={msg.tec} REC={msg.rec} LEC={msg.lec}",
                          file=sys.stderr)
        except KeyboardInterrupt:
            pass
        finally:
            dev.can_close()
            if fh:
                fh.close()
        print(f"# {count} frames, {dev.lost_events} lost", file=sys.stderr)
    return 0


def cmd_send(args) -> int:
    frames = [parse_frame_spec(s) for s in args.frames]
    expected = len(frames) * args.repeat
    with Device(args.port) as dev:
        dev.can_open(args.bitrate, MODES[args.mode])
        try:
            for i in range(args.repeat):
                for frame in frames:
                    dev.send(frame)
                if i + 1 < args.repeat:
                    time.sleep(args.interval / 1000)
            # confirmations of what actually went out, then optionally the bus for --wait seconds
            sent, start = 0, None
            confirm_deadline = time.monotonic() + 1.0
            listen_until = None
            while True:
                now = time.monotonic()
                if listen_until is None and (sent >= expected or now >= confirm_deadline):
                    if sent < expected:
                        print(f"# only {sent}/{expected} frames confirmed", file=sys.stderr)
                    listen_until = now + args.wait
                if listen_until is not None and now >= listen_until:
                    break
                msg = dev.recv(timeout=0.02)
                if not isinstance(msg, p.CanRx):
                    continue
                tx = isinstance(msg, p.CanTxDone)
                if start is None:
                    start = msg.frame.timestamp_us
                if tx:
                    sent += 1
                if tx or args.wait > 0:
                    _print_frame(start, msg.frame, tx)
        finally:
            dev.can_close()
    return 0


def cmd_lin(args) -> int:
    with Device(args.port) as dev:
        role = p.LinRole.SLAVE if args.monitor else p.LinRole.MASTER
        dev.lin_open(args.baud, role)
        try:
            for spec in args.respond or []:
                lin_id, _, data = spec.partition("#")
                dev.lin_set_response(int(lin_id, 16), bytes.fromhex(data))
            if args.monitor:
                end = time.monotonic() + args.duration
                while time.monotonic() < end:
                    msg = dev.recv(timeout=0.2)
                    if isinstance(msg, p.LinRx):
                        _print_lin(msg)
            else:
                for lin_id in args.header:
                    dev.lin_header(lin_id)
                    msg = _wait_for(dev, p.LinRx, 0.5)
                    if msg:
                        _print_lin(msg)
        finally:
            dev.lin_close()
    return 0


def _wait_for(dev: Device, kind, timeout: float):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        msg = dev.recv(timeout=0.05)
        if isinstance(msg, kind):
            return msg
    return None


def _print_lin(msg: p.LinRx) -> None:
    data = " ".join(f"{b:02X}" for b in msg.data)
    print(f"{msg.timestamp_us / 1e6:12.6f}  LIN  ID {msg.id:02X}  {msg.status.name:14}  {data}")


def cmd_stats(args) -> int:
    with Device(args.port) as dev:
        stats = dev.get_stats()
        for name in p.STATS_FIELDS:
            print(f"{name:12} {getattr(stats, name)}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="buslink", description="BusLink CAN/LIN interface tool")
    sub = ap.add_subparsers(dest="command", required=True)

    def with_port(sp):
        sp.add_argument("-p", "--port", default=SIM_URL, help="serial port, or sim:// (default)")
        return sp

    def with_can(sp):
        sp.add_argument("-b", "--bitrate", type=_bitrate, default=500_000, help="e.g. 500k, 1M")
        sp.add_argument("-m", "--mode", choices=MODES, default="normal")
        return sp

    sub.add_parser("ports", help="list serial ports").set_defaults(func=cmd_ports)
    with_port(sub.add_parser("info", help="show device information")).set_defaults(func=cmd_info)

    sp = with_can(with_port(sub.add_parser("dump", help="print CAN traffic")))
    sp.add_argument("-n", "--count", type=int, help="stop after N frames")
    sp.add_argument("-t", "--duration", type=float, help="stop after N seconds")
    sp.add_argument("-f", "--filter", action="append",
                    help="ID[:MASK] in hex, repeatable (e.g. 7E8 or 700:700)")
    sp.add_argument("-l", "--log", help="write a log file (.csv or candump .log)")
    sp.add_argument("-q", "--quiet", action="store_true", help="do not print frames")
    sp.set_defaults(func=cmd_dump)

    sp = with_can(with_port(sub.add_parser("send", help="send CAN frames")))
    sp.add_argument("frames", nargs="+", help="frames like 123#DEADBEEF or 18DAF110#0201")
    sp.add_argument("-r", "--repeat", type=int, default=1)
    sp.add_argument("-i", "--interval", type=float, default=100, help="ms between repeats")
    sp.add_argument("-w", "--wait", type=float, default=0.0,
                    help="also show bus traffic for this many seconds after sending")
    sp.set_defaults(func=cmd_send)

    sp = with_port(sub.add_parser("lin", help="LIN master headers or monitoring"))
    sp.add_argument("--baud", type=int, default=19_200)
    sp.add_argument("--header", type=_int, nargs="*", default=[], help="IDs to poll as master")
    sp.add_argument("--respond", action="append", help="publish data for an ID: 22#0102")
    sp.add_argument("--monitor", action="store_true", help="slave/monitor mode")
    sp.add_argument("-t", "--duration", type=float, default=2.0)
    sp.set_defaults(func=cmd_lin)

    with_port(sub.add_parser("stats", help="device counters")).set_defaults(func=cmd_stats)
    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (DeviceError, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
