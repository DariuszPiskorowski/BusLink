# buslink (host package)

Python host library, command-line tool (`buslink`) and Qt desktop app (`buslink-gui`)
for the BusLink CAN/LIN USB interface. The package includes a built-in simulator
(`sim://`) that speaks the real wire protocol, so it works without hardware.

```sh
pip install .            # library + CLI
pip install .[gui]       # + Qt desktop app (PySide6)
buslink info             # talks to the simulator by default
```

Project documentation, protocol specification, installation notes and licences are in
the BusLink repository root (`README.md`, `docs/`, `LICENSE`, `THIRD_PARTY_NOTICES.md`).

## Raspberry Pi 400 and SocketCAN

The GUI uses Linux SocketCAN through Python's native CAN raw sockets and
requires `ip` from iproute2 to inspect the interface. In the existing **Port**
list, select the detected `can0` or `can1` entry. You can also enter
`socketcan://can0` directly or launch `buslink-gui --port socketcan://can0`.
Use **Interface** to select CAN or CAN FD, set **Bit rate** to the configured
nominal rate and click **Connect**. **Interface connected** turns green after
the link checks and socket bind succeed. The application periodically rechecks
the link and disconnects on link loss or bus-off.

### HAT profiles (Device Tree)

| Controller | Raspberry Pi overlay | Protocol |
| --- | --- | --- |
| MCP2515 | `mcp2515` | Classical CAN |
| MCP2517FD or MCP2518FD | `mcp251xfd` | Classical CAN and CAN FD |

Fill the placeholders using the exact HAT documentation or schematic.

```text
dtoverlay=mcp2515,spi<BUS>-<CS>,oscillator=<HZ>,interrupt=<GPIO>
dtoverlay=mcp251xfd,spi<BUS>-<CS>,oscillator=<HZ>,interrupt=<GPIO>
```

Choose the line for the controller fitted to the HAT. Check the installed
Raspberry Pi overlay README for SPI enablement and optional settings such as
the transceiver enable GPIO. For a dual-channel HAT, verify the Linux interface
names after boot since they depend on driver probe order. A Device Tree change
in the boot configuration takes effect after a reboot.

### Linux CAN protocol configuration

With the configuration helper installed, **Connect** applies the selected
nominal bitrate whenever a physical CAN link is down or its configuration
differs. The helper also selects Classical CAN or CAN FD and sets the FD data
bitrate. BusLink reads back the active configuration before opening the socket.
An active link already configured as requested stays up. The GUI remains
responsive while the helper runs. Disconnecting or closing during setup cancels
the session and lets an in-progress helper finish its transaction. For Python callers,
`SocketCanDevice(channel, fd=True, data_bitrate=...)` can select a data bitrate
other than the default 2 Mbit/s. Other controller modes remain under Linux
administration. Inspect the result with `ip -details link show dev can0`
(or `can1`).

In CAN FD mode the transmit table creates FD frames with bitrate switching
enabled. Enter 0–8, 12, 16, 20, 24, 32, 48 or 64 bytes. RTR is available
in Classical CAN mode. The FD session receives both Classical CAN and CAN FD
frames. TX events represent SocketCAN's local confirmation, with delivery
semantics depending on the driver. Native timestamps use the host monotonic
clock at receipt, relative to the start of the session. LIN remains available through the USB adapter and simulator.

### Installing the SocketCAN configuration helper

Build the helper as a regular user on Raspberry Pi OS (C compiler and Linux
userspace headers required).

```sh
cc -std=c11 -O2 -Wall -Wextra -Werror host/linux/buslink-can-config.c -o buslink-can-config
```

An administrator must create a dedicated `buslink-can` group, add the intended
operator accounts and install the binary in a root-owned, non-user-writable
directory. Run the following installation commands from an administrator shell
after creating the group. Operators may need to sign in again after the group
membership changes.

```sh
install -d -o root -g root -m 0755 /usr/local/libexec
install -o root -g buslink-can -m 0750 buslink-can-config /usr/local/libexec/buslink-can-config
setcap cap_net_admin=ep /usr/local/libexec/buslink-can-config
getcap /usr/local/libexec/buslink-can-config
```

The GUI runs under the regular operator account. The dedicated binary accepts
only `can0` or `can1`, verifies a physical Linux CAN link type and sends the
rtnetlink requests to stop the interface, apply the timing, verify the result
and bring it up. If any step fails, the helper attempts to restore the previous
nominal and data timing, controller mode, TDC settings and administrative
UP/DOWN state. The error reports whether rollback succeeded. If rollback
fails, inspect the link before using it. Some drivers cannot restore an unset
bitrate once the kernel has applied timing. Use a CAN interface dedicated to
BusLink, since changing timing interrupts other users of that interface. Reapply the file capability whenever
the binary is replaced. The installed binary requires a filesystem and process
environment that honor file capabilities.
