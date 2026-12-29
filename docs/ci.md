# Continuous integration and releases

All workflows live in `.github/workflows/`. They run on GitHub-hosted runners only, use
`permissions: contents: read` by default, check out code with `persist-credentials: false`, use no
repository secrets and no `pull_request_target`, and pin every action to a full commit SHA (the
release tag is given in a comment next to it). Helper scripts are in `tools/ci/`; they use
the Python standard library unless stated otherwise and are covered by
`tools/ci/tests/` (run in the `ci-host` static job).

## Workflows

| Workflow | Triggers | What it proves |
|---|---|---|
| `ci-host.yml` | push to `main`, pull requests, manual, called by `release.yml` | Host package installs from `host/pyproject.toml` (`.[test]`), `pytest` passes, the installed `buslink` CLI works against the built-in simulator (`tools/ci/sim_probe.py`), and the real main window starts offscreen, connects to the simulator and receives frames (`tools/ci/gui_smoke.py`). Runs on Ubuntu x64 (Python 3.10 and 3.13), Windows x64 (`windows-2025`) and Windows ARM64 (`windows-11-arm`); each job first proves the interpreter is native for its architecture (`tools/ci/check_python_arch.py`, on Windows via `IsWow64Process2`). |
| `ci-protocol.yml` | same | The portable C protocol core builds with GCC and Clang (CMake + Ninja) and CTest passes against the shared CRC-16/COBS/packet vectors; `protocol/vectors.json` equals the output of `protocol/gen_vectors.py` (line endings normalised); the C header generator is deterministic; the README's direct `gcc` recipe builds with `-Werror` and passes. |
| `ci-firmware.yml` | same | The firmware is built from source with Ubuntu's `arm-none-eabi` GCC, binutils and newlib, using `firmware/CMakeLists.txt` and the repository toolchain file `firmware/cmake/arm-none-eabi.cmake` with Ninja. `firmware/bin` is deleted first, so prebuilt images can never be reused. `tools/ci/verify_firmware.py` then checks ELF class/machine, entry point = `Reset_Handler` (Thumb), the vector table at `0x08000000` (initial SP = `_estack`, reset vector = entry, all handlers Thumb and inside the image), flash/RAM use against the linker regions, every Intel HEX record checksum, HEX start address = entry, HEX/BIN address and content equality, and BIN = ELF load image. The entry point is cross-checked with `arm-none-eabi-readelf`. |
| `build-windows.yml` | same | Builds the desktop app with a pinned, hash-checked toolchain (`packaging/windows/requirements-build.txt`: PySide6-Essentials 6.12.1, shiboken6 6.12.1, PyInstaller 6.22.3, ...) on native runners and verifies it: native interpreter, native PyInstaller bootloader, offscreen GUI smoke from the installed package, COFF machine of every EXE/DLL/PYD (for onefile: every DLL/PYD embedded in the archive), bundled Qt platform plugin and licence files, and an offscreen start of the built executable (`--ci-gui-smoke`, from the extracted ZIP for onedir) that opens the real window, receives simulator frames and disconnects on close. Computes SHA-256 of each artifact. |
| `release.yml` | manual only (`workflow_dispatch`) | See "Releases". |
| `build-owner-portable.yml` | manual only, repository owner on protected main | Rebuilds and verifies the native x64 portable EXE and creates an **unpublished owner-test draft**. No public binary artifact. |

Expected outputs of the ordinary Windows build (kept on the runner, see policy below):

| Runner | Form | File |
|---|---|---|
| `windows-2025` | onedir ZIP | `BusLink-Windows-x64.zip` |
| `windows-11-arm` | onedir ZIP | `BusLink-Windows-ARM64.zip` |
| `windows-2025` | onefile (full GUI) | `BusLink-Portable-x64.exe` |

## Artifacts that are uploaded

| Artifact | Contents | Retention |
|---|---|---|
| `firmware` | freshly built and verified `buslink.elf`, `buslink.bin`, `buslink.hex` (only after the licence gate passes), `firmware-license-review.json`, `verify.json`, `packages.txt`, `toolchain.txt` (commit, compiler and package versions, linked archive members), `SHA256SUMS.txt`, `LICENSE`, `THIRD_PARTY_NOTICES.md` | 14 days |
| `windows-validation-<arch>-<form>` | validation JSON (artifact SHA-256 and size, PE machine counts, per-file manifest or onefile archive listing, GUI smoke result), `pip freeze`, commit, SHA-256 | 14 days |
| `buslink-<version>-candidate` (release only) | the `firmware` artifact of the same run (tested ELF/BIN/HEX bound to the commit), Windows validation metadata, `LICENSE`, `THIRD_PARTY_NOTICES.md`, `CHANGELOG.md`, `INSTALL.md`, `RELEASE.json`, `SHA256SUMS.txt` | 30 days |

Every Actions artifact upload step is preceded by `tools/ci/check_upload_policy.py`, which fails if the
directory contains anything other than text/JSON metadata, and also inspects file contents for PE executables and ZIP archives.
Firmware images (`.elf`, `.bin`, `.hex`; never the `.map`) are accepted only by the
`ci-firmware` and `release` uploads (`--allow-firmware`), and only when each image is
listed with its SHA-256 in an approved `firmware-license-review.json` next to it.

## Firmware images policy

CI-built firmware images are test artifacts for the planned BusLink device CanLinBus_01
and the compatible CH-OBD.M02 board; they have not been tested on hardware. They are
uploaded only if `tools/ci/check_firmware_licenses.py` confirms, from the runner's own
linker map and package database, the audited toolchain and the exact audited set of linked
runtime-library objects (`THIRD_PARTY_NOTICES.md`, "Firmware built by CI (Ubuntu 24.04
Noble)"):

- `gcc-arm-none-eabi` 15:13.2.rel1-2 (GCC 13.2.1) and `libnewlib-arm-none-eabi`
  4.4.0.20231231-2;
- third-party archive members exactly `libgcc.a(_aeabi_uldivmod.o)`,
  `libgcc.a(_udivmoddi4.o)`, `libgcc.a(_dvmd_tls.o)`, `libc_nano.a(libc_a-memset.o)`,
  `libc_nano.a(libc_a-memcpy.o)`; everything else from the repository build.

Any difference (new package version, added or removed runtime object, foreign object
file) fails the job before anything is uploaded; the toolchain record still shows what
changed. Prebuilt images from the repository history are never uploaded.

## Windows binaries policy

Per-form LGPLv3 compliance plans (contents, source delivery, replacement and recombination
tests): [windows/lgpl/README.md](windows/lgpl/README.md).

Windows bundles contain Qt, PySide6 and shiboken6 (LGPL-3.0-only chosen, see
`THIRD_PARTY_NOTICES.md`). Until a bundle has been approved as LGPL-compliant:

1. **No Windows binary is publicly uploaded**. The ordinary CI and release-candidate
   workflows upload only the validation metadata listed above. The sole internal testing
   exception is the owner-test draft described below; it does not grant public release approval.
2. Approval requires, for each form separately:
   - the complete licence texts (GPL-3.0, LGPL-3.0) and all Qt/PySide6/shiboken6 and
     third-party notices inside the bundle;
   - the corresponding source of the exact Qt, PySide6 and shiboken6 versions shipped
     (and any modified component) made available as required by GPL-3.0 section 6;
   - a manifest of the actual wheels, DLLs, PYDs and Qt plugins with their licences;
   - a demonstrated replacement of a bundled Qt/PySide6 library with a compatible,
     user-built one (LGPL-3.0 section 4(d)(1)) or a demonstrated recombination from the
     Corresponding Application Code (section 4(d)(0)).
3. The onedir ZIPs and the onefile EXE are approved separately. A onefile executable
   unpacks its libraries to a temporary directory at every start, so library replacement
   must be demonstrated for it specifically; no compliance is claimed for it today.
4. Enabling a **public** upload is a reviewed change to `build-windows.yml` and
   `tools/ci/check_upload_policy.py` - there is deliberately no variable or input that
   turns it on.

### Owner-only portable test build (unpublished draft)

The repository owner can run **Build owner portable EXE** on protected `main` from GitHub Actions.
This dedicated manual workflow is the only one with a job-level `contents: write` permission.
It uses the same pinned x64 build and real packaged GUI smoke test as ordinary CI. The upload
helper independently rejects non-owner, non-manual, non-protected-main contexts and requires a
matching SHA-256 and successful onefile validation. It creates a new release with `--draft`
unconditionally (unique run-specific tag/title), then verifies draft state and downloads the assets
back to compare their SHA-256 hashes. GitHub lists unpublished releases only to users with write
access; do not grant such access to recipients of this internal test build. No EXE is uploaded as a
public Actions artifact, and no workflow publishes a release.

1. Open Actions → **Build owner portable EXE** → Run workflow → main.
2. Wait for the workflow to succeed, then open its summary link or the repository Releases page
   while logged in as owner.
3. Open the **DO NOT PUBLISH - BusLink owner test** draft and download
   `BusLink-Portable-x64.exe` and `SHA256SUMS.txt`. `portable-validation.json` records the build audit.
4. Do not select Publish release or share the draft assets. Delete old owner-test drafts when no
   longer needed. Public redistribution remains subject to the per-form LGPL review above.

## Releases

`release.yml` is started by hand with a SemVer version (e.g. `0.1.0`, `1.0.0-rc.1`, no
leading `v`) and a full 40-character commit SHA. It:

1. rejects malformed input, checks out exactly that commit (fails if `HEAD` differs),
   requires the commit to be reachable from the default branch, and requires
   `host/pyproject.toml`, `buslink.__version__` and a `## [<version>]` section in
   `CHANGELOG.md` to match (`tools/ci/check_release.py`);
2. runs `ci-host`, `ci-protocol`, `ci-firmware` and `build-windows` against that commit
   (the called workflow definitions come from the ref the release was dispatched on; the
   code under test is the given commit);
3. only if all of them pass, assembles `buslink-<version>-candidate` with checksums,
   including the tested firmware images after checking their `SHA256SUMS.txt` and that
   the approved licence review names the same commit.

It never creates tags or GitHub Releases, has no write permission and uploads no Windows
binaries. Publishing is a separate manual step.

## Running the checks locally

```sh
# host (from the repository root)
python -m pip install "./host[test]" "PySide6-Essentials==6.12.1"
(cd host && pytest)
python tools/ci/sim_probe.py
QT_QPA_PLATFORM=offscreen python tools/ci/gui_smoke.py

# protocol core
cmake -S firmware/protocol -B build/proto -G Ninja && cmake --build build/proto && ctest --test-dir build/proto

# firmware (needs arm-none-eabi-gcc, newlib, CMake, Ninja on PATH)
cmake -S firmware -B build/fw -G Ninja -DCMAKE_TOOLCHAIN_FILE="$PWD/firmware/cmake/arm-none-eabi.cmake" -DCMAKE_BUILD_TYPE=MinSizeRel
cmake --build build/fw
python tools/ci/verify_firmware.py --elf build/fw/buslink.elf --bin build/fw/buslink.bin --hex build/fw/buslink.hex

# CI helper and workflow policy tests (needs PyYAML)
python -m unittest discover -s tools/ci/tests
```
