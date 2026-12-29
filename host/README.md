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

## Discovery tab (UDS diagnostics)

The **Discovery** tab reads diagnostic data (UDS over ISO-TP) from one ECU. It can
only listen to traffic that is already on the bus, read one value on request, or
scan a whole range of data identifiers (DIDs) and keep every value the ECU
returns in a *DID library* (a JSON file).

Discovery always uses one *physical* address pair: the CAN ID that the tester
sends requests on and the CAN ID that the ECU answers on. The functional
broadcast IDs (`7DF`, `18DB....`) are refused for active reads.

Discovery works with SocketCAN and with the USB adapter (classic CAN, up to 8
data bytes). On Linux SocketCAN the kernel ISO-TP socket segments the traffic.
With the USB adapter BusLink runs ISO-TP itself on the normal transmit path:
requests and flow control frames are padded to 8 bytes with `AA` (the same
frames SocketCAN sends), segmented answers get one flow control frame
(`30 00 05`, no further flow control) and are reassembled with sequence-number
checks. A wrong sequence number ends the read as an *ISO-TP error*; **Stop**
cancels queued frames. Only the read-only services `22`, `19 02` and
TesterPresent are ever sent; Discovery never writes to or programs an ECU.
The simulator (`sim://`) contains an invented UDS ECU on `7E0`/`7E8` for trying
this without a bus.

### Step by step: sweep all DIDs of an ECU

1. Select the CAN interface in **Port**, set the **Bit rate** and click
   **Connect**. Active reads need a connection; with the USB adapter the CAN
   mode must not be *Listen-only*. Stop any cyclic transmit frame that uses
   the request CAN ID.
2. Open the **Discovery** tab and choose the mode
   **Sweep DIDs (0x22) to library**.
3. Enter **Request CAN ID** and **Response CAN ID** in hex (for example `744`
   and `7AE`). Tick **29-bit** for extended IDs.
4. Check **P2** (how long to wait for an answer, default 1000 ms) and **P2\***
   (how long to wait after the ECU reports *response pending*, default
   5000 ms). If the ECU does not answer unknown DIDs at all, every one of them
   costs a full P2; a lower P2, such as 100 ms, makes such a sweep much faster.
5. Set the range in **DID from (hex)** and **to** (default `0000` to `FFFF`)
   and choose what to read in the scope list (see below).
6. Click **Start sweep…** and choose the library file in the dialog:
   - select an **existing** `.json` file to add the results to it, or
   - type a **new name** to create a new library.

   The dialog opens in the DID library folder
   (`~/.local/share/BusLink/did-libraries` on Linux). A library of a different
   request/response ID pair is refused, so the results of different ECUs are
   never mixed.
7. The sweep sends `22 <DID>` for every DID in turn and waits for each answer
   before sending the next request. The message line shows the current DID,
   the progress, how many DIDs answered and how many new DIDs were saved.
8. Every positive answer (`62 <DID> <data>`) is written to the library
   **immediately**, so nothing is lost if the sweep is stopped or the
   connection drops. Refusals and DIDs that do not exist are not saved.
9. Use **Pause** / **Resume** to hold the sweep (the request in flight is
   finished first) and **Stop** to end it. When it ends, the message line
   shows why, how many DIDs were read, how many answered and how many new
   DIDs were added.
10. Click **DID library…** to view the values, describe the DIDs and export the
    library as text.

#### Scope list

| Option | What is read |
| --- | --- |
| **Range, skip DIDs already in library** | Every DID in the range that is not in the library yet. Use it to continue or extend a sweep. |
| **Range, re-read known DIDs too** | Every DID in the range. Values of DIDs already in the library are updated. |
| **Only DIDs in library (refresh values)** | Only the DIDs the library already holds (within the range). Fast way to update all stored values, or to fill in values for DIDs saved without one. |

#### How answers are handled

| ECU answer | Sweep behaviour |
| --- | --- |
| Positive `62 <DID> <data>` | Saved to the library with its length and data. Shown in the table. |
| `7F 22 78` (response pending) | Waits up to P2\* for the final answer. |
| `7F 22 21` (busy, repeat request) | Repeats the same DID after 0.2 s, at most 10 times. |
| `7F 22 31` (DID does not exist) | Skipped. Never listed in the table, even with **Show negatives**. |
| Other refusals, such as `33` (security access denied) or `22` (conditions not correct) | Not saved. Listed in the table only with **Show negatives**. |
| `7F 22 11` or `7F 22 7F` (service 0x22 not supported) | The sweep stops: no other DID can succeed in this session. |
| No answer | Counted as a timeout. The sweep stops if the first 3 requests get no answer (wrong IDs or bit rate) or after 100 timeouts in a row. |

Descriptions already in a library are never changed by a sweep.

### Modes

| Mode | Function |
| --- | --- |
| **UDS / ISO-TP (passive)** | Receive only. Reassembles ISO-TP traffic between another tester and the ECU on the two CAN IDs and lists each `22` request with its answer, plus TesterPresent. Sends nothing, not even flow control. |
| **Raw CAN (passive)** | Receive only. Lists every received CAN frame without decoding. |
| **Read one UDS value** | Sends one read-only request and shows the answer: service `22` with a DID (for example `F190` or `F1 90`), or service `19` with a status mask (`19 02 <mask>`, list of DTCs). |
| **Sweep DIDs (0x22) to library** | Reads a range of DIDs into a library, as described above. |

### Settings

| Setting | Function |
| --- | --- |
| **Request CAN ID** | CAN ID (hex) of the requests sent to the ECU. |
| **Response CAN ID** | CAN ID (hex) the ECU answers on. |
| **29-bit** | Use extended (29-bit) CAN IDs. Required for IDs above `7FF`. |
| **P2** | Time to wait for an answer, and between the frames of a segmented answer. |
| **P2\*** | Time to wait after the ECU sends *response pending* (`7F xx 78`). |
| **Service (hex)** / **DID / DTC mask (hex)** | *Read one UDS value* only: the service (`22` or `19`) and its parameter. |
| **TesterPresent (2 s)** | *Read one UDS value* over SocketCAN only: keeps the diagnostic session open after a read by sending `3E 00` every 2 seconds until **Stop**. |
| **DID from (hex)** / **to** | *Sweep* only: first and last DID of the range. |
| Scope list | *Sweep* only: which DIDs to read (see the scope list above). |
| **Show negatives** | Also lists negative answers (NRC) and timeouts in the table. |
| **Maskuj Dane** (mask data) | On: the table shows the decoded UDS data and hides TesterPresent rows. Off: the request and response columns show the raw CAN frames, including ISO-TP headers and padding, and TesterPresent rows are visible. The setting is remembered. |

### Buttons

| Button | Function |
| --- | --- |
| **Start monitoring** | Passive modes: starts listening. |
| **Send one read** | *Read one UDS value*: sends the request. |
| **Start sweep…** | *Sweep*: asks for the library file and starts the sweep. Without a connection it tells you to connect first; passive monitoring that is still running is stopped. |
| **Pause** / **Resume** | Holds and continues passive monitoring or a sweep. |
| **Stop** | Ends monitoring, a read, a sweep or an open TesterPresent session. |
| **Export CSV** | Saves the rows **currently in the table** as CSV. The table keeps the last 2000 rows; if older rows were dropped, the message line says how many. For complete sweep results use **DID library… → Export TXT…**. |
| **Save DID library** | Creates a **new** library from the positive `22` answers in the table that belong to the current connection and CAN IDs. An existing file is never overwritten. |
| **Import candump** | Creates a **new** library from a `candump` log (`candump -L` or the standard format): asks for the log file and the interface name used in the log, and keeps the positive `22` answers between the two CAN IDs. |
| **DID library…** | Opens a library in the library window (see below). |
| **Open DID folder** | Opens the DID library folder in the file manager. |

Double-click a cell in the **Request**, **Response HEX**, **Decimal** or
**ASCII** column to see the complete value. The summary line counts positive
answers, negative answers and timeouts.

### Library window (DID library…)

The window lists every DID of the library: **DID**, **Description**,
**Length**, **Response HEX** and **ASCII** (the first 64 bytes; hover over the
hex value for all of it). The line at the top shows the address, the number of
DIDs and how many have no stored value.

- **Description**: double-click a cell to type a description.
- **Filter**: shows only the DIDs whose number, description or value contains
  the text.
- **Save descriptions**: writes the edited descriptions to the file. Results
  that a sweep added in the meantime are kept. On closing, unsaved changes are
  offered for saving.
- **Export TXT…**: writes the whole library as plain text: one block per DID
  with its description, length and a hex dump (16 bytes per line, offset, hex
  and ASCII). Plain text keeps DIDs and hex bytes exactly as written;
  spreadsheets would turn values such as `0325` into numbers.
- **Reload**: reads the file again.

### Library file format

```json
{
  "version": 1,
  "name": "OBC",
  "source": "sweep",
  "address": {"channel": "can1", "tx_id": "744", "rx_id": "7AE", "extended": false},
  "dids": [
    {"did": "F190", "description": "VIN", "length": 17, "response": "57 56 57 ..."}
  ]
}
```

`response` is the data record after `62 <DID>`; `length` is its size in bytes.
DIDs saved before values were recorded have no `length`/`response` until they
are read again. Files are written atomically, so an interrupted write never
leaves a damaged library.

## Raspberry Pi 400 and SocketCAN

The GUI uses Linux SocketCAN through Python's native CAN raw sockets and
requires `ip` from iproute2 to inspect the interface. In the existing **Port**
list, select the detected `can0` or `can1` entry. You can also enter
`socketcan://can0` directly or launch `buslink-gui --port socketcan://can0`.
Use **Interface** to select CAN or CAN FD. Choose a nominal **Bit rate** or
a named FD profile and click **Connect**. **Interface connected** turns green after
the link checks and socket bind succeed. The application periodically rechecks
the link and disconnects on link loss or bus-off.

### Classic CAN profiles (USB adapter)

With the USB adapter (and SocketCAN in **CAN** mode) the profile list next to
**Bit rate** selects a named classic CAN profile. Each profile has its own bit
rate and its own **Transmit** table (IDs, payload, cycle interval and
description). **No profile** uses the toolbar bit rate and the default table.

Open **Profiles…** to create a profile (empty, or from the current TX frames),
or, with a profile selected, to save a new name or bit rate, duplicate it with
its TX frames or delete it. Classic profiles accept at most 8 data bytes per
frame. Switching profiles never starts cyclic transmission: rows saved as
cyclic stay unchecked until you check them in the current session. Classic
profiles are stored in `can.json` next to the FD profiles; existing files and
FD profiles load unchanged.

### CAN FD profiles

Select a SocketCAN port and **CAN FD**. The default uses the toolbar nominal
rate and 2 Mbit/s for data.

Open **Profiles…** to create a named copy, edit a user profile or delete it.
Each named profile has its own **Transmit** table. Changing the name copies
the current frames along with the timing. Edit IDs in the copy once and switch
profiles to restore each set. Existing profiles start with independent copies
of the previous shared table. Classic CAN and the default FD option keep the
shared table. Cyclic transmission stays off when frames are restored.

Clear **Manual timing** to have Linux calculate
the segments for your rates. The selection and user profiles are stored in
`can.json` across sessions. Selecting a profile leaves the link untouched until
**Connect**. BRS remains a per-frame flag.

A running link with matching rates and manual timing can be used directly.
To apply manual timing to a different configuration, rebuild and reinstall
the configuration helper below. Older helpers only accept rates. BusLink
checks both phases after setup and rejects mismatched timing.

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
