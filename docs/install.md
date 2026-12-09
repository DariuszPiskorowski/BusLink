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
[ci.md](ci.md#windows-binaries-policy) are met. To build one yourself on Windows:

```sh
python -m pip install --require-hashes --only-binary=:all: -r packaging/windows/requirements-build.txt
python -m pip install --no-deps --no-build-isolation ./host
python tools/ci/build_windows.py --arch x64 --onedir     # or --arch arm64 --onedir, --arch x64 --onefile
```
