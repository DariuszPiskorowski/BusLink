# LGPLv3 plan: ARM64 onedir (`BusLink-Windows-ARM64.zip`)

Built natively on `windows-11-arm` by `tools/ci/build_windows.py --arch arm64 --onedir`; every
EXE/DLL/PYD is checked to be ARM64 (COFF machine 0xAA64). Common requirements:
[README.md](README.md).

## Libraries that must stay replaceable (from `pyside6_essentials-6.12.1-cp310-abi3-win_arm64.whl` and `shiboken6-6.12.1-cp310-abi3-win_arm64.whl`)

Same LGPL set as x64, as ARM64 binaries, in `_internal/PySide6/` and `_internal/shiboken6/`:

- `Qt6Core.dll`, `Qt6Gui.dll`, `Qt6Widgets.dll` and further `Qt6*.dll` listed in the CI manifest.
- `QtCore.pyd`, `QtGui.pyd`, `QtWidgets.pyd`, `pyside6.abi3.dll`, `shiboken6/Shiboken.pyd`,
  `shiboken6.abi3.dll`.
- Qt plugins as listed in the manifest (`platforms/qwindows.dll`, `qoffscreen.dll`,
  `qminimal.dll`, `qdirect2d.dll`, `styles/qmodernwindowsstyle.dll`, `imageformats/*`,
  `iconengines/qsvgicon.dll`, ...; the ARM64 wheel has the same plugin set as x64).

Differences from x64 found in the wheels: the ARM64 wheels contain **no `opengl32sw.dll`** and
**no `vcruntime140_1.dll`**. Visual C++ runtime DLLs that are present (`msvcp140*.dll`,
`vcruntime140.dll`, `concrt140.dll`, `vccorlib140.dll`, `vcamp140.dll`, `vcomp140.dll`) are under
Microsoft's redistributable terms, not LGPL.

## Route: LGPLv3 §4(d)(1)

As for x64: separate files loaded at run time from the bundle directory.

## Required replacement test (before approval)

Same steps as [x64-onedir.md](x64-onedir.md#required-replacement-test-before-approval), with the
modified `Qt6Core.dll` and binding module built for **ARM64** (MSVC ARM64 toolchain) and the test
run on a native ARM64 Windows machine (an x64 machine cannot load them). Additionally confirm that
the replaced file is reported as ARM64 by `tools/ci/verify_windows_bundle.py --machine arm64
--onedir ...`.

## Delivery

As for x64, with the ARM64 manifest and the same Qt/PySide6 6.12.1 source archives (sources are
architecture independent; record the build configuration used for ARM64).
