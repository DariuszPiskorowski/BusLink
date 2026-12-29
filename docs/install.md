# Installing BusLink

BusLink is distributed as source. Build artifacts produced by CI are test artifacts; no
binary has been published yet (see [ci.md](ci.md)).

## Host software (library, CLI, desktop app)

Requirements: Python 3.10 or newer (x64 or ARM64; on Windows use a native ARM64 Python on
ARM64 machines).

```sh
git clone <repository URL>
cd <repository>/host
python -m pip install .            # library + `buslink` CLI
python -m pip install .[gui]       # + Qt desktop app `buslink-gui` (PySide6)
python -m pip install .[test]      # + pytest
```

`.[gui]` installs the `PySide6` meta-package. BusLink only imports Qt Core, Gui and
Widgets, so `python -m pip install "PySide6-Essentials==6.12.1"` is sufficient and is the
version CI tests and bundles.

Check the installation without hardware, using the built-in simulator:

```sh
buslink info                         # "BusLink Simulator"
buslink send 7DF#02010C0000000000 -w 0.5
buslink-gui --port sim:// --connect
```

## Firmware

There are no prebuilt firmware images in the repository; build them from source.

Requirements: Arm GNU toolchain (`arm-none-eabi-gcc` with newlib/newlib-nano), CMake 3.16+,
Ninja, all on `PATH`. On Ubuntu:
`sudo apt-get install gcc-arm-none-eabi binutils-arm-none-eabi libnewlib-arm-none-eabi cmake ninja-build`.

```sh
cmake -S firmware -B build/fw -G Ninja -DCMAKE_TOOLCHAIN_FILE="$PWD/firmware/cmake/arm-none-eabi.cmake" -DCMAKE_BUILD_TYPE=MinSizeRel
cmake --build build/fw                       # build/fw/buslink.elf, .bin, .hex, .map
python tools/ci/verify_firmware.py --elf build/fw/buslink.elf --bin build/fw/buslink.bin --hex build/fw/buslink.hex
```

On Windows use a short build directory (for example `C:/b/fw`).

Flash over SWD with an ST-Link:

```sh
STM32_Programmer_CLI -c port=SWD mode=UR -w build/fw/buslink.hex -v -rst
```

## Windows desktop bundles

`build-windows.yml` builds `BusLink-Windows-x64.zip`, `BusLink-Windows-ARM64.zip` and
`BusLink-Portable-x64.exe`, but they are not distributed until the LGPL requirements in
[ci.md](ci.md#windows-binaries-policy) are met.

For the repository owner's bench tests, open **Actions → Build owner portable EXE → Run workflow**
(on protected `main`), then download `BusLink-Portable-x64.exe` from the unpublished draft linked
in the successful run's summary. Do not publish or share that draft. See [CI policy](ci.md#owner-only-portable-test-build-unpublished-draft).

Alternatively, for your own local testing, download or clone the full source tree and open PowerShell in its
root. Use native Python 3.13 (the version used by CI). The following creates a separate,
build environment without installing dependencies into your global Python. Use a fresh checkout
or a new `.venv-build` directory:

```powershell
py -3.13 -m venv .venv-build
.\.venv-build\Scripts\python.exe tools/ci/check_python_arch.py --expect x64
.\.venv-build\Scripts\python.exe -m pip install --require-hashes --only-binary=:all: -r packaging/windows/requirements-build.txt
.\.venv-build\Scripts\python.exe -m pip install --no-deps --no-build-isolation ./host
.\.venv-build\Scripts\python.exe tools/ci/check_bootloader.py --expect x64
.\.venv-build\Scripts\python.exe tools/ci/build_windows.py --arch x64 --onefile
.\.venv-build\Scripts\python.exe tools/ci/verify_windows_bundle.py --machine x64 --onefile dist/BusLink-Portable-x64.exe --artifact dist/BusLink-Portable-x64.exe --smoke --json out/portable-local.json
```

Stop if any command fails. After all checks pass, run `dist/BusLink-Portable-x64.exe`.
The executable can run without a separate Python or Qt installation. This is a local build,
not approval to redistribute the executable. For an x64 or native ARM64 directory bundle,
use `--onedir` and the matching `--arch` / `--expect` values (the ARM64 onefile is not defined);
see [ci.md](ci.md) for outputs and the corresponding verification options.
