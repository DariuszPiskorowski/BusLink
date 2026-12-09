# BusLink hardware (reserved)

This directory is reserved for original BusLink hardware design files. It
currently contains no schematics, PCB layouts, Gerber files, bills of materials
or other design sources, and **no hardware design (including any PCB) is
licensed by this repository at this time.**

## Plan

- Original BusLink hardware designs, if and when they are published here, are
  planned to be released under the CERN Open Hardware Licence Version 2 -
  Permissive (CERN-OHL-P-2.0). Official licence texts and guidance:
  <https://ohwr.org/cernohl/>.
- That licence will apply only to design files added to this directory
  together with an explicit licence notice. Until then, this plan is a
  statement of intent, not a licence grant.
- Only designs created by the contributors themselves will be added. Design
  files, schematics, layouts or firmware of third-party manufacturers will not
  be added.

## Planned device: CanLinBus_01

CanLinBus_01 is the name of the planned BusLink device. No CanLinBus_01 design
files exist in this repository yet, no CanLinBus_01 hardware has been built or
tested, and the licensing plan above applies to it once its design files are
added.

## Relation to the CH-OBD.M02 board

The current firmware targets an existing third-party board, CH-OBD.M02, which
is a separate, compatible board and not CanLinBus_01. The firmware has been
built for it but not yet run on hardware.
[`docs/pinmap.md`](../docs/pinmap.md) and
[`firmware/src/board.h`](../firmware/src/board.h) contain a compatibility
description (MCU pin assignments and connected parts) that was traced from the
PCB in order to write interoperable firmware. They are not, and do not contain,
the manufacturer's design files, and BusLink does not grant any rights in the
manufacturer's hardware design. Names of third-party products are used only to
identify the hardware the firmware is compatible with.
