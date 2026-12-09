# CanLinBus_01 first bring-up

This is the ordered procedure for the **first power-up** of a CanLinBus_01 board (STM32F105RBT6,
pin assignment traced from the compatible CH-OBD.M02 PCB, see [../pinmap.md](../pinmap.md)).
It is carried out by the board owner on the bench. Nothing in this repository has been run on
hardware yet; every result below is unknown until measured.

Ground rules for every step:

- Bench only. **Never connect a vehicle or any other real automotive bus.** CAN and LIN are only
  connected to an isolated bench network made for the test.
- Keep the SWD connection (XP1: 1 VTref, 2 SWCLK, 3 GND, 4 SWDIO, 5 NRST) available at all
  times. It is the recovery path: BOOT0 is tied to GND on this board, so there is no other way
  back into a board whose firmware does not start. Never change the option bytes and never enable
  read-out protection (RDP) - that would make SWD recovery impossible without a mass erase.
- One change at a time. When a **stop** condition is met, power down, record what was seen and do
  not continue to the next step.
- Record each measurement (value, instrument, date) in the bring-up log of the board.

## 1. Current-limited power, shorts and grounds

1. Unpowered: measure resistance 3V3-GND and 5V/VBUS-GND (expect no short, typically well above
   100 ohm after the capacitors charge), and continuity of all GND pins (MCU VSS, USB shield/GND,
   CAN GND, LIN GND, XP1-3).
2. Power from a bench supply with a **current limit of about 100 mA** (5 V into the USB VBUS rail,
   not from a PC port). Measure 3V3 at the MCU (VDD pins): 3.0-3.6 V.
3. Note the idle current with the factory or blank firmware.

**Stop** if a rail is shorted, the supply goes into current limit, 3V3 is outside 3.0-3.6 V, or a
component heats up.

## 2. Device ID via SWD

1. Connect an ST-Link to XP1 (VTref must see 3V3). Use "connect under reset" if the current
   firmware reconfigures the SWD pins.
2. Read `DBGMCU_IDCODE` (0xE0042000): DEV_ID (bits 11:0) must be **0x418** (connectivity line,
   STM32F105/107). Read the flash size word at 0x1FFFF7E0 (expect 128 KiB for STM32F105RB) and
   the 96-bit unique ID at 0x1FFFF7E8 (the firmware reports it in `GET_INFO`).
3. Back up the existing flash content before anything else (read 0x08000000, 128 KiB, to a file
   kept by the owner).

**Stop** if SWD does not connect, DEV_ID is not 0x418, or the flash cannot be read back.

## 3. Program and verify the selected image

1. The owner selects the image: a firmware build from this repository's source (local build or the
   licence-gated CI test artifact, see [../ci.md](../ci.md)). Check its SHA-256 against the
   artifact's `SHA256SUMS.txt` before programming.
2. Program and verify over SWD, for example
   `STM32_Programmer_CLI -c port=SWD mode=UR -w buslink.hex -v -rst`. Do not touch option bytes.
3. Read back and compare against the image.

**Stop** if verification fails. Restore the backup from step 2 if the board must return to its
previous state.

## 4. Clocks

The firmware runs from the 8 MHz HSE crystal: PLL x9 = 72 MHz SYSCLK, APB1 36 MHz (bxCAN, TIM2),
APB2 72 MHz (USART1), USB clock = PLL VCO 144 MHz / 3 = 48 MHz.

1. After reset, read over SWD (without halting for long): `RCC_CR` must have HSERDY (bit 17) and
   PLLRDY (bit 25) set; `RCC_CFGR` must read **0x001D040A** (PLLMUL x9, PLLSRC = PREDIV1, PPRE1 /2,
   SW = SWS = PLL); `RCC_CFGR2` = 0.
2. LED states (power LED PB0, activity LED PB2; this mapping is firmware behaviour, the LED
   colours/positions on the board must be identified during this step):

   | Power LED | Activity LED | Meaning |
   |---|---|---|
   | off, steady | **on, steady** | clock failure (HSE, PLL lock or clock switch timed out). The MCU requests the internal RC oscillator and leaves the time base, USB, CAN and LIN stopped. No timing is assumed in this state, so the LED does not blink. |
   | slow blink (about 1 Hz) | off / flashes on traffic | clocks running, USB not (yet) configured |
   | on, steady | flashes on traffic | USB configured |
   | **on, steady** | **on, steady** | USB core timeout: the device has disconnected (D+ released, transceiver off) and stays inactive until power-on/reset |

   Read `RCC_CFGR.SWS` over SWD. If the switch back to HSI succeeded, SWS = 0 and
   `RCC_CR` shows HSEON/PLLON cleared. If the switch could not be confirmed, the
   firmware leaves the clock sources enabled and still keeps the interfaces stopped.

**Stop** on the clock-failure indication or wrong RCC values: check the crystal and its load
capacitors first. Stop on the USB-failure indication as well and read the OTG_FS registers over
SWD before any further attempt.

## 5. USB CDC (check VBUS sensing first)

The firmware uses the OTG_FS **B-device VBUS sensing** (RM0008 `OTG_FS_GCCFG.VBUSBSEN`, bit 19):
PA9 (pin 42) is a plain input that must see VBUS. PA9 is never driven by the firmware and there is
no fallback. The core requires a valid B-session. An unrouted input has no defined level.
How PA9 is wired on this PCB is **not confirmed**, so verify it before connecting a PC:

1. With the board powered only from the current-limited 5 V VBUS rail, measure PA9 (pin 42)
   against GND. It must follow VBUS (directly or through the board's divider) and stay within the
   pin's rating (PA9 is 5 V tolerant; it must not exceed VDD + 4 V). Remove VBUS: PA9 must drop.
2. Check that PA9 is not tied to any other net (in particular not to 3V3, GND or a USART line of
   another device).
3. Only then connect to a PC through a USB isolator or a powered hub with current limiting.
   Expected: the power LED goes steady, the PC enumerates VID 0x0483 / PID 0x5740, manufacturer
   "BusLink", product "CanLinBus_01", serial = the unique ID in hex, as a CDC-ACM port.
4. Unplug and re-plug once: the device must enumerate again.
5. Session end is a safety boundary: when the USB session ends (cable removed with the board
   still powered, bus reset or re-configuration by the host - not on suspend) the firmware closes
   CAN and LIN and forgets published LIN responses. After re-enumeration the host must send
   `CAN_OPEN`/`LIN_OPEN`/`LIN_RESPONSE` again. Check this on the bench in steps 8 and 9.

**Stop** if PA9 does not follow VBUS (do **not** patch firmware to drive PA9 or to skip sensing),
if PA9 is wired to another net, or if enumeration fails. ST AN4879 describes a separate design
option for devices that are **exclusively bus powered** and do not use VBUS sensing; that would be
a different hardware/firmware design decided with the confirmed schematic, not something to guess
for this PCB.

## 6. GET_INFO (there is no PING)

Protocol v1 has no PING command. An unknown command type is answered with `NACK` code 1
(unknown command) - that already shows that framing, CRC and the dispatcher work. Use the real
`GET_INFO`:

```sh
buslink info -p COM5          # or /dev/ttyACM0
```

Expected: `name CanLinBus_01`, `firmware 0.1.0`, `protocol v1`, caps `CAN, LIN, HW_TIMESTAMP`,
`uid` = the unique ID read in step 2. `buslink stats -p ...` must answer as well.

**Stop** if there is no reply, the CRC/COBS decoding fails, or the UID does not match.

## 7. CAN internal silent loopback

With **no** CAN cable connected:

```sh
buslink send -p COM5 -m silent-loopback 123#DEADBEEF -w 0.5
```

Silent loopback keeps the transmitter off the bus and loops frames back inside bxCAN. Expected: a
`TX 123` confirmation and the same frame received; bus state error-active; `stats` shows no
errors. Repeat at 125 kbit/s and 1 Mbit/s (`-b 125k`, `-b 1M`).

**Stop** if frames are not looped back or the controller does not leave initialisation.

## 8. Isolated CAN bench network

Build a two-node bench network: this board, one known-good CAN adapter, short twisted pair,
120 ohm termination at **both** ends, no other nodes, no vehicle.

1. Start at 500 kbit/s in listen-only mode (`buslink dump -p COM5 -m listen -b 500k`) while the
   reference adapter sends frames: frames must be received, TEC/REC stay 0.
2. Normal mode: send from this board (`buslink send -p COM5 123#0102`) and confirm reception on
   the reference adapter; then the reverse direction.
3. Disconnect the reference adapter while sending: the board must report error-passive/bus-off and
   recover (automatic bus-off recovery) once it is reconnected.

4. With CAN open in normal mode, pull the USB cable while the board stays powered from the
   bench supply: the board must stop transmitting (no frames, no ACKs from the board on the bus,
   TXD recessive). Re-plug: CAN stays closed until `CAN_OPEN` is sent again.

**Stop** on persistent bus-off with a correct bench network, CANH/CANL levels out of range, a
dominant bus while the board is idle, or any transmission after the USB session ended.

## 9. Isolated LIN bench network

The TJA1021 SLP_N pin is permanently pulled high on this PCB (measured), so the transceiver is
always in normal mode; PB5 (pin 57) is not connected and is not driven. LIN TX is PB6 (pin 58),
LIN RX is PB7 (pin 59).

1. Before connecting LIN: power the transceiver's VBAT from a current-limited bench supply
   (12 V, limit about 100 mA). Measure SLP_N = high and, with LIN closed, TXD (PB6) = high
   (recessive) and the LIN line recessive (near VBAT through the pull-up).
2. Connect one known-good LIN node (or a LIN interface) on an isolated bench line with the master
   pull-up (1 kohm + diode to VBAT) present exactly once.
3. As master: `buslink lin -p COM5 --header 0x10 -t 1` - the header must appear on the line and
   the slave's response must be reported. As slave/monitor: `buslink lin -p COM5 --monitor -t 5`
   while the reference master sends headers.
4. Close LIN (end of the command): the line must return to recessive.
5. Publish a slave response (`buslink lin -p COM5 --monitor --respond 22#0102 -t 30`), then pull
   the USB cable while the board stays powered: the board must stop answering headers for ID 0x22
   and the line must stay recessive between frames. Re-plug: no response is sent until LIN is
   opened and the response published again.

**Stop** if SLP_N is not high, TXD or the LIN line is dominant while LIN is closed, the board keeps
answering after the USB session ended, or the transceiver gets warm.

## ROM bootloader (DFU) is a separate, later test

`ENTER_BOOTLOADER` makes the firmware reset and jump to the STM32 system memory bootloader after its ACK drains in the current USB session. PA9 remains an input in BusLink firmware;
the ROM owns pin configuration after the jump and AN2606 also lists PA9 as ROM USART1 TX. Per ST
AN2606, the STM32F105/107 bootloader supports USB DFU only with an HSE of 8, 14.7456 or 25 MHz
(this board: 8 MHz) and uses PA9 for VBUS detection, so the same PA9 wiring check (step 5)
applies. That the firmware performs the jump is software behaviour; that DFU then works on this
board is **not proven** until it has been tested. Test it only after steps 1-6 pass, with SWD
connected, and confirm with `STM32_Programmer_CLI -l usb` (or `dfu-util -l`) that the DFU device
appears; recover over SWD if it does not.
