# BusLink

Open CAN / LIN interface: firmware for an STM32F105 adapter, a documented USB protocol,
and a Python host stack (library, CLI and Qt desktop app).

CanLinBus_01 is the planned BusLink device (no design files yet, see
[hardware/README.md](hardware/README.md)). The current firmware targets the separate,
compatible third-party board CH-OBD.M02; it is built and validated in CI but has not yet
been run on hardware.

```
protocol/        shared test vectors (vectors.json) + generator
docs/            protocol specification, screenshots
host/            Python package `buslink`: library, simulator, CLI, Qt GUI, tests
firmware/        STM32F105 firmware (protocol core done; board support in progress)
```

![CAN trace](docs/screenshots/can_scroll.png)

## Host

```sh
cd host
pip install -e .[gui,test]
pytest                       # framing, protocol and simulator tests
buslink info                 # default port is the built-in simulator (sim://)
buslink dump -b 500000 -n 20
buslink send 7DF#02010C0000000000 -w 0.5     # OBD-II engine speed request, listen 0.5 s for the reply
buslink-gui                  # desktop app; pick "Simulator" or a real COM port
```

The simulator speaks the real wire protocol, so everything above works without hardware.

The desktop app's **Discovery** tab (UDS reads, DID sweeps and DID libraries) is described in
[host/README.md](host/README.md#discovery-tab-uds-diagnostics).

## Protocol

USB CDC-ACM; packets `type | seq | len | payload | crc16`, COBS-framed with a 0x00 delimiter.
See [docs/protocol.md](docs/protocol.md). Both the Python and the C implementation are checked
against the same vectors in `protocol/vectors.json`.

## Firmware

`firmware/protocol` is the portable core (CRC-16, COBS, packet build/parse, stream decoder,
payload helpers). Host test:

```sh
python firmware/protocol/test/gen_vectors_h.py protocol/vectors.json firmware/protocol/test/vectors.h
gcc -std=c11 -Wall -Wextra -o test_proto firmware/protocol/test/test_proto.c firmware/protocol/*.c
./test_proto
```

or with CMake: `cmake -S firmware/protocol -B build && cmake --build build && ctest --test-dir build`.

Target: STM32F105RBT6, 8 MHz HSE → 72 MHz, USB OTG FS, bxCAN + MAX3051, USART LIN + TJA1021.
Build (arm-none-eabi-gcc + Ninja; use a short build path on Windows):

```sh
cmake -S firmware -B C:/b/fw -G Ninja -DCMAKE_TOOLCHAIN_FILE=cmake/arm-none-eabi.cmake -DCMAKE_BUILD_TYPE=MinSizeRel
cmake --build C:/b/fw
```

The build writes `buslink.elf`, `buslink.bin`, `buslink.hex` and `buslink.map` to the build
directory. The repository does not ship prebuilt firmware images; always build from source
(see [docs/install.md](docs/install.md)).

Flash over SWD (XP1) with an ST-Link:
`STM32_Programmer_CLI -c port=SWD mode=UR -w C:/b/fw/buslink.hex -v -rst`

BOOT0 is tied to GND on this board; the `ENTER_BOOTLOADER` command resets into the ROM DFU from software.

## CI and releases

GitHub Actions build and test the host package (Ubuntu x64, Windows x64 and ARM64), the
protocol core against the shared vectors, the firmware from source with image validation,
and the Windows desktop bundles. Freshly built firmware images are uploaded as test
artifacts only when a licence gate confirms the audited toolchain and linked runtime
objects. Windows binaries are built and verified but not publicly uploaded until LGPL-compliant
bundles are approved. The owner can create an unpublished portable test draft via **Build owner
portable EXE** on protected main; releases are otherwise manually dispatched candidates
bound to one commit. Details: [docs/ci.md](docs/ci.md). Installation:
[docs/install.md](docs/install.md). Changes: [CHANGELOG.md](CHANGELOG.md).

## Status

- [x] Protocol v1 spec and vectors
- [x] Python library, simulator, CLI, tests
- [x] Qt desktop app (trace, fixed view, transmit list, LIN, recording)
- [x] Firmware protocol core + host test
- [x] Board support (docs/pinmap.md), USB CDC, bxCAN, LIN drivers — built, not yet run on hardware
- [ ] SLCAN compatibility mode, python-can backend

## Independence

BusLink is an independent project. It is not affiliated with, endorsed by or
supported by the manufacturer of the CH-OBD.M02 board or of any other hardware it
runs on. The repository review identified no manufacturer firmware, source
code or hardware design files. The initial import and binary inspection
provide limited provenance evidence. [docs/pinmap.md](docs/pinmap.md) and
[firmware/src/board.h](firmware/src/board.h) are a compatibility description
(pin assignments traced from the PCB) written to make the firmware
interoperable; they are not the manufacturer's design files. Product names are
used only to identify compatible hardware.

## Contributing

- Submit only code, documentation and data that you wrote yourself, or that
  you have the right to contribute under the MIT License.
- Do not submit third-party firmware, vendor code, decompiled or extracted
  binaries, or manufacturer design files.
- Add or update tests for behaviour you change, and run the relevant tests
  before submitting.
- For every new dependency or third-party file, state its origin: name, exact
  version, source URL and licence, and update
  [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
- Contributions are accepted under the same licence as the part of the project
  they change (MIT for software).

## License

The software authored for BusLink (host package, firmware sources, protocol
vectors and generators, documentation) is licensed under the MIT License, see
[LICENSE](LICENSE). The host package metadata in `host/pyproject.toml` declares
the same licence.

Third-party components are not covered by the MIT License. Firmware images
built from this repository contain code from the GCC runtime library
(libgcc) and newlib, and the optional GUI uses Qt for Python (PySide6). See
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for their licences and for the
obligations that apply to binary distributions.

Hardware: original BusLink hardware designs are planned to be released under
the CERN Open Hardware Licence Version 2 - Permissive (CERN-OHL-P-2.0). No
hardware design is licensed by this repository yet; see
[hardware/README.md](hardware/README.md).
