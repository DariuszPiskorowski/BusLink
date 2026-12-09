# CH-OBD.M02 pin map (STM32F105RBT6, LQFP-64)

| MCU pin | Port | Function | Connected to |
|---|---|---|---|
| 7 | NRST | reset | XP1-5 |
| 26 | PB0 | LED power (300R) | VD1 |
| 28 | PB2 | LED activity (300R) | VD1 |
| 42 | PA9 | OTG_FS VBUS sense | USB +5V (driven high by firmware if not wired) |
| 44 | PA11 | OTG_FS DM | USB D- (via 20R) |
| 45 | PA12 | OTG_FS DP | USB D+ (via 20R) |
| 46 | PA13 | SWDIO | XP1-4 |
| 49 | PA14 | SWCLK | XP1-2 |
| 57 | PB5 | GPIO out | TJA1021 SLP_N (2) |
| 58 | PB6 | USART1_TX (remap) | TJA1021 TXD (4) |
| 59 | PB7 | USART1_RX (remap) | TJA1021 RXD (1) |
| 60 | BOOT0 | boot select | GND (fixed) |
| 61 | PB8 | CAN1_RX (remap 2) | MAX3051 RXD (4) |
| 62 | PB9 | CAN1_TX (remap 2) | MAX3051 TXD (1) |
| 5/6 | OSC_IN/OUT | HSE | X1 8 MHz |

XP1 (SWD): 1 VDD/VTref, 2 SWCLK, 3 GND, 4 SWDIO, 5 NRST, 6 n/c in firmware.

Firmware config: `firmware/src/board.h`.
