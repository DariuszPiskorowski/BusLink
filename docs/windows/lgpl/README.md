# LGPLv3 compliance plan for the Windows bundles

Status: **plan only.** None of the three Windows forms is approved for **public distribution**; ordinary CI keeps
building and verifying them but uploads only validation metadata (an unpublished owner-test draft is a separate internal workflow; see
[../../ci.md](../../ci.md#windows-binaries-policy)). This plan lists what each form must contain
and which tests must pass before an owner can approve it. It is not legal advice and claims no
compliance today.

| Form | CI runner | Artifact | Plan | LGPLv3 route |
|---|---|---|---|---|
| x64 onedir | `windows-2025` | `BusLink-Windows-x64.zip` | [x64-onedir.md](x64-onedir.md) | §4(d)(1) replaceable shared libraries |
| ARM64 onedir | `windows-11-arm` | `BusLink-Windows-ARM64.zip` | [arm64-onedir.md](arm64-onedir.md) | §4(d)(1) replaceable shared libraries |
| x64 portable onefile | `windows-2025` | `BusLink-Portable-x64.exe` | [x64-portable-onefile.md](x64-portable-onefile.md) | §4(d)(0) recombination |

## Components (pinned in `packaging/windows/requirements-build.txt`)

| Component | Version | Licence used | Notes |
|---|---|---|---|
| Qt (Core, Gui, Widgets + plugins) | as shipped in PySide6-Essentials 6.12.1 | LGPL-3.0-only | Qt modules carry third-party code under their own licences; list them from "Licenses Used in Qt" for the exact Qt version (<https://doc.qt.io/qt-6/licensing.html>). |
| PySide6-Essentials | 6.12.1 | LGPL-3.0-only (declared: `LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only`) | Python bindings and the Qt DLLs/plugins above. |
| shiboken6 | 6.12.1 | LGPL-3.0-only (same declaration) | binding runtime. |
| Microsoft Visual C++ runtime DLLs | as shipped in the wheels | Microsoft redistributable terms | `msvcp140*.dll`, `vcruntime140*.dll`, `concrt140.dll`, ...; not LGPL. |
| Mesa `opengl32sw.dll` (x64 wheel only) | as shipped | MIT | software OpenGL fallback. |
| PyInstaller bootloader | 6.22.3 | GPL-2.0-or-later with the PyInstaller bootloader exception | allows distribution under BusLink's terms. |
| CPython runtime | 3.13 (CI) | PSF-2.0 + components in Python's `LICENSE` | |
| pySerial | 3.5 | BSD-3-Clause | |
| BusLink | this repository | MIT | |

Finding from the wheels (verified by listing the official 6.12.1 `win_amd64` and `win_arm64`
wheels, SHA-256 as pinned): their `*.dist-info/licenses/` directory contains **only**
`LicenseRef-Qt-Commercial.txt`. The LGPL-3.0 and GPL-3.0 texts and the Qt third-party notices are
**not** in the wheels; a BusLink bundle must add them itself. The wheels do contain SPDX/CycloneDX
SBOMs (`*.dist-info/sboms/`) for the PySide6/shiboken6 packages, which should be shipped with the
notices.

## Requirements common to all three forms

1. **Notices (LGPLv3 §4(a)-(c))**: an `About`/licence screen or file that says the program uses
   Qt, PySide6 and shiboken6 under the LGPL-3.0, with their copyright notices; full texts of
   GPL-3.0 and LGPL-3.0; Qt third-party notices for the bundled modules; MIT (`LICENSE`),
   `THIRD_PARTY_NOTICES.md`, PSF, pySerial, PyInstaller and Visual C++ runtime notices.
2. **No restriction** of modification of the LGPL parts or of reverse engineering for debugging
   such modifications in any terms that accompany the bundle (LGPLv3 §4).
3. **Corresponding source (GPLv3 §6, via LGPLv3 §4(d))** of the exact versions shipped: Qt 6.12.x
   modules as bundled, PySide6/shiboken6 6.12.1 (`pyside-setup` sources), and of any component that
   BusLink modified (none planned). For a download, use GPLv3 §6(d): offer the source archives
   from the same place as the bundle (e.g. as assets of the same release), at no extra charge, for
   as long as the bundle is offered. Archive names and SHA-256 must be recorded in the release
   manifest. A written offer (§6(b)) is not planned.
4. **Installation Information** (GPLv3 §6, LGPLv3 §4(e)) is only required for "User Products";
   a Windows PC application is not one. Instructions for replacing libraries / rebuilding are
   provided anyway (see each plan).
5. **Manifest before release**: the actual files of the built bundle (the CI validation JSON
   `files` list or onefile `archive_entries`), each mapped to its wheel and licence, plus the Qt
   version read at runtime (`QtCore.qVersion()`), stored with the release.
6. **Approval** is per form, by the owner, after the form's tests have passed on the CI artifact
   that would be published. Enabling uploads is a reviewed change to `build-windows.yml` and
   `tools/ci/check_upload_policy.py`.

## Modules BusLink imports

`PySide6.QtCore`, `PySide6.QtGui`, `PySide6.QtWidgets` only (`host/buslink/gui`). PyInstaller's
PySide6 hooks add the Qt DLLs these depend on and Qt plugins (platforms, styles, image formats,
icon engines, ...). The exact subset is whatever the CI manifest lists for the build being
approved; the wheel inventory in each plan is the upper bound.
