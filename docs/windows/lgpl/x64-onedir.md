# LGPLv3 plan: x64 onedir (`BusLink-Windows-x64.zip`)

Built on `windows-2025` by `tools/ci/build_windows.py --arch x64 --onedir`; layout
`BusLink/BusLink.exe` + `BusLink/_internal/...`. Common requirements: [README.md](README.md).

## Libraries that must stay replaceable (from `pyside6_essentials-6.12.1-cp310-abi3-win_amd64.whl` and `shiboken6-6.12.1-cp310-abi3-win_amd64.whl`)

LGPL, loaded at run time as separate files in `_internal/PySide6/` and `_internal/shiboken6/`:

- Qt DLLs used by the imported modules: `Qt6Core.dll`, `Qt6Gui.dll`, `Qt6Widgets.dll`, plus any
  further `Qt6*.dll` the CI manifest lists (dependencies pulled in by plugins, e.g. `Qt6Svg.dll`
  for the SVG image/icon plugins).
- Binding modules: `QtCore.pyd`, `QtGui.pyd`, `QtWidgets.pyd`, `pyside6.abi3.dll`,
  `shiboken6/Shiboken.pyd`, `shiboken6.abi3.dll`.
- Qt plugins as listed in the manifest, from: `platforms/` (`qwindows.dll`, `qoffscreen.dll`,
  `qminimal.dll`, `qdirect2d.dll`), `styles/qmodernwindowsstyle.dll`, `imageformats/` (`qgif`,
  `qico`, `qjpeg`, `qsvg`, `qtga`, `qtiff`, `qwbmp`, `qwebp`, `qicns`, `qpdf`), `iconengines/qsvgicon.dll`,
  `generic/qtuiotouchplugin.dll`, `platforminputcontexts/`, `tls/`, `networkinformation/`.

Not LGPL, also in the x64 wheels: `msvcp140.dll`, `msvcp140_1.dll`, `msvcp140_2.dll`,
`msvcp140_codecvt_ids.dll`, `vcruntime140.dll`, `vcruntime140_1.dll`, `concrt140.dll`,
`vccorlib140.dll`, `vcamp140.dll`, `vcomp140.dll` (Visual C++ runtime) and `opengl32sw.dll`
(Mesa, MIT; x64 only).

## Route: LGPLv3 §4(d)(1)

The onedir form uses a suitable shared library mechanism: the DLLs/PYDs are separate files next to
the program, loaded from the bundle directory at every start, so a user can replace them with
interface-compatible modified versions.

## Required replacement test (before approval)

1. Download the CI artifact that is to be published and unpack it.
2. Build a **modified** but interface-compatible Qt Core from the exact Qt source version shipped
   (e.g. `qtbase` with a visible change such as a log message on start), for MSVC x64.
3. Replace `_internal/PySide6/Qt6Core.dll` with it (keep a copy of the original).
4. Run `BusLink.exe --ci-gui-smoke` with `QT_QPA_PLATFORM=offscreen` and a normal start: both must
   work and the modification must be observable. Restore the original afterwards.
5. Repeat the replacement for one binding module (`QtWidgets.pyd` or `pyside6.abi3.dll`) rebuilt
   from the PySide6 6.12.1 sources.
6. Record commands, versions, hashes and results in the release record. Document the procedure for
   users in the bundle's licence notes.

## Delivery

Ship with the ZIP: GPL-3.0 and LGPL-3.0 texts, Qt/PySide6/shiboken6 notices and SBOMs, the file
manifest, and the location of the exact Qt and PySide6 6.12.1 source archives offered alongside the
ZIP (GPLv3 §6(d)).
