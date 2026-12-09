# Changelog

All notable changes to BusLink are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and versions follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html). A version listed here is not
published until a release has been made from it (see `docs/ci.md`).

## [Unreleased]

### Added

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

### Fixed

- The host package can be built and installed from `host/pyproject.toml` with current
  setuptools: its readme is now `host/README.md` instead of a file outside the project.

## [0.1.0]

### Added

- Protocol v1 specification and shared test vectors.
- Python library, simulator, CLI, Qt desktop app and tests.
- Firmware protocol core with host test, board support, USB CDC, bxCAN and LIN drivers
  (built, not yet run on hardware).
