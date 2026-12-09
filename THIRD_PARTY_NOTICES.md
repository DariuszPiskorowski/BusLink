# Third-party notices

BusLink's own software is licensed under the MIT License (see `LICENSE`). This
file lists third-party components that BusLink depends on, is built with, or
that are contained in artifacts in this repository, together with their
licences and the obligations relevant to distribution.

## Evidence level

This document is a best-effort review, not a full or independently certified
licence audit. Statements are based on:

- the dependency manifest `host/pyproject.toml` and the build files
  `firmware/CMakeLists.txt` and `firmware/cmake/arm-none-eabi.cmake`;
- the `PySide6` imports actually present in `host/buslink/gui/`;
- inspection of the prebuilt `firmware/bin/buslink.elf` from the import commit
  with `readelf`/`nm` (`.comment` section, DWARF compile units and source paths,
  linked symbols); prebuilt images are not part of the public source tree, where
  firmware is built from source;
- the exact upstream newlib release file
  `newlib-4.5.0.20241231.tar.gz` from <https://sourceware.org/pub/newlib/>;
- upstream licensing documentation linked below.

The provenance review relies on the import commit `6b45786` ("Import
original BusLink project"), which does not provide the history of how the
imported files were created, so Git does not provide independent evidence of
authorship. The repository contains no Windows executable and no lock file for
user installations, so the exact versions of Python packages a user installs are
not fixed. The CI Windows bundle build pins its own environment with hashes
(`packaging/windows/requirements-build.txt`); the versions actually bundled must
still be recorded before any binary release (see "Release checklist").

## Python host package (`host/`)

| Component | Use | Licence |
|---|---|---|
| pySerial (`pyserial>=3.5`) | runtime dependency | BSD-3-Clause |
| PySide6 (`PySide6>=6.5`, extra `gui`) | optional GUI runtime | Declared on PyPI for 6.12.1: `LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only`; BusLink uses LGPL-3.0-only; individual Qt module and bundled-component licences apply; see "Qt for Python" |
| pytest (`pytest>=7`, extra `test`) | tests only, not distributed | MIT |
| setuptools (`setuptools>=68`) | build backend only, not distributed | MIT; setuptools also vendors third-party packages (under `setuptools/_vendor`) that carry their own licences |
| Python | interpreter (`requires-python >=3.10`) | Python Software Foundation License (PSF-2.0); a bundled Python runtime also contains further components listed in Python's own `LICENSE` file |

Each of these is installed by the user from its upstream distribution; this
repository does not contain copies of them.

## Firmware build tools (build time only)

| Tool | Licence | Notes |
|---|---|---|
| CMake | BSD-3-Clause | build-system generator, not part of the firmware |
| Ninja | Apache-2.0 | build tool, not part of the firmware |
| GNU Arm toolchain (`arm-none-eabi-gcc`, binutils) | GPL-3.0-or-later | compiler, assembler and linker used at build time; the compiler itself is not distributed. Runtime library code it links into the firmware is described below |

CI (`.github/workflows/ci-firmware.yml`) builds the firmware with Ubuntu
packages; the runtime code they link is described in "Firmware built by CI
(Ubuntu 24.04 Noble)" below.

## Firmware built by CI (Ubuntu 24.04 Noble)

Evidence (independent coordinator build of the repository firmware, recorded
for this repository; not a hardware test):

- Toolchain: Ubuntu Noble `gcc-arm-none-eabi` 15:13.2.rel1-2 (upstream GCC
  13.2.1) and `libnewlib-arm-none-eabi` 4.4.0.20231231-2 (newlib
  4.4.0.20231231), with binutils from the build host. Result: 9056 B flash,
  10460 B RAM.
- The linker map lists exactly these third-party archive members, besides
  BusLink's own `libbl_protocol.a`:

| Archive member | Source | Licence |
|---|---|---|
| `libgcc.a(_aeabi_uldivmod.o)` | GCC libgcc (`config/arm/bpabi.S`) | GPL-3.0-or-later WITH GCC-exception-3.1 |
| `libgcc.a(_udivmoddi4.o)` | GCC libgcc (`libgcc2.c`) | GPL-3.0-or-later WITH GCC-exception-3.1 |
| `libgcc.a(_dvmd_tls.o)` | GCC libgcc (`config/arm/lib1funcs.S`) | GPL-3.0-or-later WITH GCC-exception-3.1 |
| `libc_nano.a(libc_a-memset.o)` | newlib `newlib/libc/string/memset.c` | `COPYING.NEWLIB` notice (1), Red Hat, reproduced below |
| `libc_nano.a(libc_a-memcpy.o)` | newlib `newlib/libc/machine/arm/memcpy-armv7m.S` | ARM Ltd BSD-3-Clause style notice, reproduced below |

- In the official newlib 4.4.0.20231231 archive from
  <https://sourceware.org/pub/newlib/>, `newlib/libc/string/memset.c` is
  byte-identical to the 4.5.0.20241231 file audited below, notice (1) in
  `COPYING.NEWLIB` is byte-identical, and the leading ARM Ltd licence comment of
  `newlib/libc/machine/arm/memcpy-armv7m.S` is byte-identical. The GCC Runtime
  Library Exception 3.1 applies to the libgcc sources above (see "libgcc and the
  GCC Runtime Library Exception").

CI enforces this evidence: `tools/ci/check_firmware_licenses.py` reads the
runner's linker map and package versions and lets the freshly built ELF/BIN/HEX
be uploaded as a test artifact only if both package versions above are installed,
`arm-none-eabi-gcc -dumpfullversion` reports 13.2.1, the runtime archive paths
match files owned by those packages, the third-party archive members are exactly
the five listed, and all other linked objects come from the repository build.
Any change fails the job and nothing is uploaded until the new files have been
reviewed and this section updated. The uploaded artifact contains `LICENSE`,
this file, SHA-256 checksums, the toolchain record and the gate's review record
(`firmware-license-review.json`).

## Third-party code inside the analysed prebuilt firmware

The prebuilt `firmware/bin/buslink.elf` from the import commit was inspected
with `readelf` and `nm`. The build rules generate HEX and BIN images from the
ELF. The findings below come from that ELF:

- `.comment`: `GCC: (GNU) 13.3.0`. Build paths (`C:/M/B/src/...`,
  `.../ucrt64/lib/gcc/arm-none-eabi/13.3.0`) are consistent with a GNU Arm
  toolchain for Windows (MSYS2 UCRT64 style); the exact distribution package
  was not independently verified.
- The string `BusLink CH-OBD.M02` is BusLink's own board identifier
  (`BOARD_NAME` in `firmware/src/board.h` at that time; current firmware reports
  `CanLinBus_01`).
- Linked third-party objects:

| Source file (from DWARF) | Symbols | Licence of that exact file |
|---|---|---|
| GCC 13.3.0 `libgcc/libgcc2.c`, `libgcc/config/arm/bpabi.S`, `libgcc/config/arm/lib1funcs.S` | `__aeabi_uldivmod`, `__udivmoddi4`, `__aeabi_idiv0`, `__aeabi_ldiv0` | GPL-3.0-or-later WITH GCC-exception-3.1 |
| newlib 4.5.0.20241231 `newlib/libc/string/memset.c` (newlib-nano build) | `memset` | No licence header in the file; per `COPYING.NEWLIB` it falls under notice (1), Red Hat, Inc. (BSD-style), reproduced below |
| newlib 4.5.0.20241231 `newlib/libc/machine/arm/memcpy-armv7m.S` | `memcpy` | BSD-3-Clause style licence of ARM Ltd, stated in the file itself, reproduced below |

### libgcc and the GCC Runtime Library Exception

The libgcc files above are licensed under GPL-3.0-or-later with the GCC Runtime
Library Exception, version 3.1. The exception permits distributing the
resulting firmware under terms of the developer's choice (here MIT for
BusLink's own code) when it is produced by an "Eligible Compilation Process",
e.g. compiling unmodified BusLink sources with GCC and no GPL-incompatible
plugins. See <https://www.gnu.org/licenses/gcc-exception-3.1-faq.html>. The
exception applies only to files that carry it; the compiler itself remains
GPL-3.0-or-later.

### newlib

`COPYING.NEWLIB` is a collection of many different licences that apply to
different files of newlib; it is not a single licence for the library. Only
the licences of the files actually linked matter for this firmware: the file
licence of `memset.c` (default notice (1), because the file contains no notice
of its own) and the licence embedded in `memcpy-armv7m.S`. If the firmware is
rebuilt with different code or a different toolchain, the linked files must be
checked again. Source: <https://sourceware.org/pub/newlib/>.

Notice (1) from `COPYING.NEWLIB`, applicable to `newlib/libc/string/memset.c`:

```
(1) Red Hat Incorporated

Copyright (c) 1994-2009  Red Hat, Inc. All rights reserved.

This copyrighted material is made available to anyone wishing to use,
modify, copy, or redistribute it subject to the terms and conditions
of the BSD License.   This program is distributed in the hope that
it will be useful, but WITHOUT ANY WARRANTY expressed or implied,
including the implied warranties of MERCHANTABILITY or FITNESS FOR
A PARTICULAR PURPOSE.  A copy of this license is available at
http://www.opensource.org/licenses. Any Red Hat trademarks that are
incorporated in the source code or documentation are not subject to
the BSD License and may only be used or replicated with the express
permission of Red Hat, Inc.
```

Notice from `newlib/libc/machine/arm/memcpy-armv7m.S`:

```
Copyright (c) 2013 ARM Ltd
All rights reserved.

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions
are met:
1. Redistributions of source code must retain the above copyright
   notice, this list of conditions and the following disclaimer.
2. Redistributions in binary form must reproduce the above copyright
   notice, this list of conditions and the following disclaimer in the
   documentation and/or other materials provided with the distribution.
3. The name of the company may not be used to endorse or promote
   products derived from this software without specific prior written
   permission.

THIS SOFTWARE IS PROVIDED BY ARM LTD ``AS IS'' AND ANY EXPRESS OR IMPLIED
WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES OF
MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE DISCLAIMED.
IN NO EVENT SHALL ARM LTD BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED
TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR
PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF
LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING
NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS
SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
```

## CH-OBD.M02 board description

`docs/pinmap.md` and `firmware/src/board.h` describe the third-party CH-OBD.M02
board (pin assignments traced from the PCB). This is BusLink's own
compatibility description, licensed under MIT with the rest of the
documentation. It is not, and does not include, the manufacturer's schematics,
layout, firmware or other design files, and grants no rights in them.

## Qt for Python (PySide6, shiboken6, Qt)

Verified use: the GUI imports only `PySide6.QtCore`, `PySide6.QtGui` and
`PySide6.QtWidgets` (Qt Core, Qt Gui, Qt Widgets). The distribution details below come
from upstream documentation and from the declared PyPI metadata listed in the
next table. PySide6 and shiboken6 are absent from the review environment, and
no wheel or source archive was downloaded or inspected.

Declared PyPI metadata (`License-Expression`, read from the official PyPI JSON
API for version 6.12.1):

| Package | Version | PyPI | Declared `License-Expression` |
|---|---|---|---|
| PySide6 | 6.12.1 | <https://pypi.org/project/PySide6/6.12.1/> ([JSON](https://pypi.org/pypi/PySide6/6.12.1/json)) | `LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only` |
| PySide6-Essentials | 6.12.1 | <https://pypi.org/project/PySide6-Essentials/6.12.1/> ([JSON](https://pypi.org/pypi/PySide6-Essentials/6.12.1/json)) | `LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only` |
| PySide6-Addons | 6.12.1 | <https://pypi.org/project/PySide6-Addons/6.12.1/> ([JSON](https://pypi.org/pypi/PySide6-Addons/6.12.1/json)) | `LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only` |
| shiboken6 | 6.12.1 | <https://pypi.org/project/shiboken6/6.12.1/> ([JSON](https://pypi.org/pypi/shiboken6/6.12.1/json)) | `LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only` |

This is the package-level licence declaration in the PyPI metadata only. It
does not establish that the Qt modules built into these wheels, or the whole
content of any wheel, may be redistributed under GPL-2.0: individual Qt
modules and bundled third-party components carry their own licences, which
must be checked as described below. `host/pyproject.toml` allows
`PySide6>=6.5`; other versions must be checked separately.

- `PySide6` on PyPI is a meta-package that installs `PySide6_Essentials`
  (which contains Qt Core, Gui and Widgets) and `PySide6_Addons` (additional Qt
  modules not imported by BusLink); `shiboken6` is the runtime binding module
  required by both. See <https://doc.qt.io/qtforpython-6/package_details.html>.
- Qt Core, Qt Gui and Qt Widgets are available under LGPLv3 in the Community
  edition.
- The Community editions of Qt, PySide6 and shiboken6 are available under
  LGPL-3.0 and GPL-3.0 (some Qt modules and tools are GPL-only, and some Qt
  modules include third-party code under other licences). The licence of each
  Qt module and its bundled third-party dependencies must be checked for the
  exact version shipped: <https://doc.qt.io/qt-6/licensing.html>.
- Obligations summary from Qt: <https://www.qt.io/development/open-source-lgpl-obligations>.

BusLink uses the LGPL-3.0-only option for its imported PySide6 modules. Installing
BusLink with
`pip install -e .[gui]` makes the user obtain PySide6 directly from upstream; no
Qt code is distributed by this repository.

### Distributing a Windows bundle (not done yet)

CI builds Windows bundles with PyInstaller (`tools/ci/build_windows.py`,
`.github/workflows/build-windows.yml`) but does not distribute them; see
`docs/ci.md`, "Windows binaries policy". PyInstaller itself is licensed under
GPL-2.0-or-later with an exception that allows distributing bundles, including
its bootloader, under the application's own terms; the bundled Python runtime
(PSF-2.0 and the components listed in Python's `LICENSE`) and pySerial
(BSD-3-Clause) notices must also be included. A binary bundle that contains Qt,
PySide6 or shiboken6 must meet the LGPL-3.0 (section 4, "Combined Works") and,
through it, the GPL-3.0 terms it references. In particular:

- **Replaceable libraries, §4(d)(1):** use a suitable shared-library mechanism:
  Qt DLLs, PySide6/shiboken6 `.pyd` extension modules and Qt plugins are shipped
  as separate files that the program loads at run time, and the program must
  work with a user-supplied, interface-compatible modified version of them.
- **Or recombining, §4(d)(0):** alternatively provide the Minimal Corresponding
  Source and the Corresponding Application Code (BusLink sources, build and
  packaging scripts, and data) in a form that lets the user actually rebuild the
  bundle against a modified library.
- **Installation Information:** provide it where §4(e) and GPL-3.0 §6 require it.
- **Notices and licence texts, §4(a)-(c):** state prominently that the Qt
  libraries are used and are covered by the LGPL; include copies of the GPL-3.0
  and LGPL-3.0 texts and the Qt/PySide6 copyright notices and third-party
  notices; show them alongside BusLink's notices where the program displays
  copyright notices.
- **No restriction of modification:** distribution terms must not restrict
  modification of the LGPL portions or reverse engineering for debugging such
  modifications.
- **Corresponding source:** make available the complete corresponding source
  of the exact Qt, PySide6 and shiboken6 versions shipped, and of any modified
  component, in a manner permitted by GPL-3.0 §6. For a
  downloadable bundle, offer equivalent access to the corresponding source at
  no extra charge and give clear directions alongside the download. A written
  offer is an option only under the conditions in §6(b).

Packaging format:

- A single-file ("onefile") executable unpacks its libraries to a temporary
  directory at every start, which can prevent the user from replacing them.
  No LGPL compliance is claimed for that format.
- A portable directory or ZIP with separate DLL/PYD/plugin files is the
  practical option, but only after a test has shown that a compatible Qt or
  PySide6 library can actually be swapped in and the program still runs.

## Release checklist (before any binary release)

1. Pin exact versions (lock file) of all bundled Python packages.
2. Produce a manifest of the actual wheels, DLLs, PYDs and Qt plugins in the
   bundle, with version, source and licence of each.
3. Include licence texts (MIT, GPL-3.0, LGPL-3.0, PSF, BSD, Apache-2.0 and
   others as listed in the manifest) and upstream notices.
4. Provide or offer the corresponding source of the LGPL/GPL components
   shipped.
5. Verify library replacement in the chosen package format.
6. For firmware images, include the notices above; images built by CI are
   covered only while the licence gate in "Firmware built by CI (Ubuntu 24.04
   Noble)" passes, any other toolchain needs a new review.
