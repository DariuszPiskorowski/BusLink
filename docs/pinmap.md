# CanLinBus_01 / CH-OBD.M02 pin map (STM32F105RBT6, LQFP-64)

The firmware reports the device as CanLinBus_01. The pin assignment below was traced from the
compatible CH-OBD.M02 PCB (provenance of `firmware/src/board.h`); it is a compatibility
description, not the manufacturer's design files.

| MCU pin | Port | Function | Connected to |
|---|---|---|---|
| 7 | NRST | reset | XP1-5 |
| 26 | PB0 | LED power (300R) | VD1 |
| 28 | PB2 | LED activity (300R) | VD1 |
| 42 | PA9 | OTG_FS VBUS sense (input only, GCCFG.VBUSBSEN) | USB VBUS routing **not yet confirmed**; never driven by firmware |
| 44 | PA11 | OTG_FS DM | USB D- (via 20R) |
| 45 | PA12 | OTG_FS DP | USB D+ (via 20R) |
| 46 | PA13 | SWDIO | XP1-4 |
| 49 | PA14 | SWCLK | XP1-2 |
| 57 | PB5 | not connected (measured) | not driven by firmware |
| 58 | PB6 | USART1_TX (remap); GPIO high while LIN is closed | TJA1021 TXD (4) (measured) |
| 59 | PB7 | USART1_RX (remap) | TJA1021 RXD (1) (measured) |
| 60 | BOOT0 | boot select | GND (fixed) |
| 61 | PB8 | CAN1_RX (remap 2) | MAX3051 RXD (4) |
| 62 | PB9 | CAN1_TX (remap 2) | MAX3051 TXD (1) |
| 5/6 | OSC_IN/OUT | HSE | X1 8 MHz |

XP1 (SWD): 1 VDD/VTref, 2 SWCLK, 3 GND, 4 SWDIO, 5 NRST, 6 n/c in firmware.

TJA1021 SLP_N (pin 2) is permanently pulled high on the PCB (measured): the LIN transceiver is
always in normal mode. The firmware therefore keeps TXD recessive (PB6 high) whenever LIN is
closed. How PA9 is connected to USB VBUS (direct, divider, or not at all) and whether the board is
exclusively bus powered are **not confirmed**; see [hardware/first-bringup.md](hardware/first-bringup.md).

Firmware config: `firmware/src/board.h`.
