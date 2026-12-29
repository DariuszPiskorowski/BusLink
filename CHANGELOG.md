# Changelog

All notable changes to BusLink are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and versions follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html). A version listed here is not
published until a release has been made from it (see `docs/ci.md`).

## [Unreleased]

### Added

- Classic CAN profiles for the USB adapter (and SocketCAN in CAN mode): named profiles with
  their own bit rate and transmit table, created empty or from the current frames, edited,
  duplicated and deleted in **Profiles…**; stored in optional `can.json` keys so existing
  files and CAN FD profiles load unchanged. Switching never starts cyclic transmission.
- Discovery over the USB adapter: read-only UDS reads, DTC reads and DID sweeps run ISO-TP in
  software on the normal frame path (8-byte `AA` padding as on SocketCAN, flow control for
  segmented answers, sequence checks, timeouts and cancellation). The simulator has an
  invented read-only UDS ECU on `7E0`/`7E8`. Firmware and the USB protocol are unchanged.

- Discovery: DID sweep (`0x22` over a DID range) that stores every positive answer with its data
  in a DID library, adds to an existing library or creates a new one, and can refresh the values
  of known DIDs; a library window to view values, edit descriptions and export the library as
  text; buttons to open the DID library folder. See `host/README.md`.

- GitHub Actions CI: host package tests on Ubuntu x64 and native Windows x64/ARM64, protocol
  core CTest and vector consistency, firmware build from source with ELF/BIN/HEX validation,
  Windows bundle builds with architecture and GUI start checks (binaries withheld), and a
  manually dispatched release-candidate workflow.
- Installation and CI documentation (`docs/install.md`, `docs/ci.md`).
- Firmware licence gate (`tools/ci/check_firmware_licenses.py`): CI-built ELF/BIN/HEX are
  uploaded as test artifacts (with notices, checksums and a review record) only when the
  audited Ubuntu Noble toolchain and the exact audited runtime-library objects are linked.
- Documentation names CanLinBus_01 as the planned BusLink device; CH-OBD.M02 remains the
  separate compatible board.

- First bring-up procedure for CanLinBus_01 (`docs/hardware/first-bringup.md`), Stage E firmware
  audit (`docs/hardware/firmware-audit.md`) and per-form LGPLv3 plans for the Windows bundles
  (`docs/windows/lgpl/`).
- Native CTest regression `can_open_gating` for CAN_OPEN parameter checks and fixed-length
  command checks (no hardware access).

### Changed

- Firmware reports `CanLinBus_01` in `GET_INFO` and as the USB product string (manufacturer stays
  "BusLink").
- LIN: PB5 is no longer driven (not connected; TJA1021 SLP_N is pulled high on the PCB); LIN TXD is
  held recessive while LIN is closed; USART1 is reset and gated on open/close.
- USB: PA9 is only ever an input for B-device VBUS sensing (no drive-high fallback); queued data is
  dropped on bus reset and on session end.

### Fixed

- CAN_OPEN: zero, overflowing/aliasing and unlisted bit rates (including rates above 1 Mbit/s)
  and invalid modes are rejected with `NACK BAD_PARAM` before any register access.
- ENTER_BOOTLOADER with a payload is rejected with `NACK BAD_LENGTH` instead of resetting.
- CAN: a completed transmit mailbox is reused only after the TX interrupt has consumed its
  completion, so `CAN_TX_DONE` always reports the frame that was sent.
- Clock and USB core waits are bounded; on failure the firmware starts nothing clock-dependent
  (clock) or disconnects from USB until reset (USB core), with steady LED indications.
- EP0 SETUP handling flushes only the EP0 TX FIFO instead of all FIFOs, which could stall bulk IN.
- CAN and LIN are closed (and published LIN responses cleared) when the USB session ends.

- The host package can be built and installed from `host/pyproject.toml` with current
  setuptools: its readme is now `host/README.md` instead of a file outside the project.

## [0.1.0]

### Added

- Protocol v1 specification and shared test vectors.
- Python library, simulator, CLI, Qt desktop app and tests.
- Firmware protocol core with host test, board support, USB CDC, bxCAN and LIN drivers
  (built, not yet run on hardware).
