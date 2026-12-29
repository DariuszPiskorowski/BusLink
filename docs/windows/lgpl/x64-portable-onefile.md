# LGPLv3 plan: x64 portable onefile (`BusLink-Portable-x64.exe`)

Built on `windows-2025` by `tools/ci/build_windows.py --arch x64 --onefile`. Common requirements:
[README.md](README.md).

## Why §4(d)(1) does not apply

A PyInstaller onefile executable carries the Qt DLLs, PySide6/shiboken6 modules and plugins
inside its archive and unpacks them to a new temporary directory at every start. A user cannot
replace a library in place, so this form does **not** use a "suitable shared library mechanism".
No compliance is claimed for it on that basis.

Embedded LGPL files: the same set as [x64-onedir.md](x64-onedir.md) (Qt6Core/Gui/Widgets DLLs,
QtCore/QtGui/QtWidgets `.pyd`, `pyside6.abi3.dll`, `Shiboken.pyd`, `shiboken6.abi3.dll`, plugins);
the exact list is the `archive_entries` of the CI validation metadata for the build. The
`onefile_binaries` manifest also records each checked binary\u2019s SHA-256 and size.

## Route: LGPLv3 §4(d)(0) - recombination

Convey, with the executable, the Minimal Corresponding Source of the libraries and the
Corresponding Application Code in a form that lets the user relink/recombine:

1. **Corresponding Application Code**: the BusLink source of the exact commit (MIT), the PyInstaller
   entry point `packaging/windows/buslink_gui.py`, `tools/ci/build_windows.py`, the hash-pinned
   `packaging/windows/requirements-build.txt`, and the data files bundled (`LICENSE`,
   `THIRD_PARTY_NOTICES.md`).
2. **Minimal Corresponding Source** of the libraries: Qt and PySide6/shiboken6 6.12.1 sources as
   shipped (GPLv3 §6(d), same place as the executable).
3. **Recombination instructions** (part of the bundle notes): install the pinned environment,
   install the modified, interface-compatible Qt/PySide6 build in place of the pinned wheels (or
   replace the DLL/PYD files in the installed `PySide6`/`shiboken6` package directories), install
   BusLink with `pip install --no-deps --no-build-isolation ./host`, then run
   `python tools/ci/build_windows.py --arch x64 --onefile` to produce a new
   `BusLink-Portable-x64.exe` that contains the modified libraries.

## Required recombination test (before approval)

1. On a clean x64 Windows machine, follow only the shipped instructions and sources.
2. Use a modified, interface-compatible `Qt6Core.dll` (visible change, built from the shipped Qt
   source) and rebuild the onefile.
3. Run the new executable (offscreen and normal start) and confirm the modification is active.
   Use `Get-FileHash -Algorithm SHA256` on the modified Qt DLL, then use the exact archive-relative
   path from `onefile_binaries` to verify its bytes in the rebuilt EXE. For example, from the
   checkout root in PowerShell, substitute the actual digest and archive path:

   ```powershell
   python tools/ci/verify_windows_bundle.py --machine x64 --onefile dist/BusLink-Portable-x64.exe --artifact dist/BusLink-Portable-x64.exe --smoke --expect-library-sha256 'PySide6/Qt6Core.dll=REPLACE_WITH_SHA256' --json out/recombined-x64.json
   ```

   The verifier rejects a missing, ambiguous or mismatched entry; compare the recorded digest
   with the original build as well. Hash matching is evidence of recombination, not proof of
   ABI compatibility or of the complete licence obligations.
4. Record the procedure, versions and hashes in the release record.

This form is approved separately from the onedir forms; until the test has passed it stays
unpublished.
