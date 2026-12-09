# Firmware audit for CanLinBus_01 bring-up (Stage E)

Scope: `firmware/src` for the STM32F105RBT6 board (pin assignment traced from CH-OBD.M02). Each
item says what was checked, what changed and whether a native regression test covers it. Items
marked **hardware-only** can only be confirmed on the board (see
[first-bringup.md](first-bringup.md)).

References: ST RM0008 (STM32F105/107 reference manual), ST AN2606 (system memory boot mode),
ST AN4879 (USB hardware guidelines, VBUS sensing).

## Changed (confirmed bugs)

| Area | Problem | Fix | Regression |
|---|---|---|---|
| CAN_OPEN bit timing | `bit_timing()` computed `PCLK1 % (bitrate * tq)` in 32 bits: bitrate 0 divided by zero; large bitrates wrapped (e.g. 2^31 x 16 = 0 mod 2^32, a division by zero; 2^28 + 2250 aliased to a valid 2250 bit/s timing - 80 such aliases exist); exact divisors outside the protocol list (2 Mbit/s, 40 kbit/s, ...) were accepted, 2 Mbit/s even above the classic bxCAN limit. | `firmware/src/can_timing.c`: only the rates listed in `docs/protocol.md` are accepted (range-checked before any arithmetic, so no overflow or zero divisor), BRP/TS1/TS2 bounds enforced, 83 333 bit/s approximation kept (BTR unchanged), mode > 3 rejected; `can_open()` validates before touching registers. | `firmware/protocol/test/test_can_open.c` (CTest `can_open_gating`), all rates x modes, zero, overflow, brute-forced aliases, unlisted rates, invalid modes. The old algorithm fails 171 of its checks. |
| ENTER_BOOTLOADER | Any payload length was accepted, so a malformed packet could reset the device. | `bl_check_command_length()` (protocol core) checks every fixed-size command before dispatch; `ENTER_BOOTLOADER` must have an empty payload, otherwise `NACK BAD_LENGTH` and no reset. | `test_can_open.c` (`test_command_lengths`). |
| USB VBUS (PA9) | If PA9 read low, the firmware drove PA9 high as an output to fake a valid B-session (silent bypass, drives a pin that may be connected to VBUS). | PA9 is always a floating input; B-device VBUS sensing (`GCCFG.VBUSBSEN`) only. A defined B-session sense level is required before attaching USB. | hardware-only (wiring), see bring-up step 5. |
| LIN SLP_N (PB5) | Firmware drove PB5 as TJA1021 SLP_N; measured: PB5 is not connected and SLP_N is permanently high. | PB5 is no longer configured or driven. | hardware-only. |
| LIN TX idle level | With SLP_N always high the transceiver is always active, but PB6 was left floating while LIN was closed and switched to AF before USART1 was enabled. | PB6 is a push-pull output held high (recessive) from boot and whenever LIN is closed; on open USART1 is reset, enabled, then PB6 switched to AF; on close PB6 goes recessive before USART1 stops, USART1 is reset and its clock gated, pending USART1 IRQ cleared, RX/TX state reset. | hardware-only (line levels); logic reviewed. |
| USB reconnect | After a bus reset the TX ring still held data of the previous session (possibly a partial frame); cable removal (session end) was not handled, so events kept being queued while unplugged. | Bus reset and session end (`GOTGINT.SEDET`) discard queued TX bytes and reset the protocol decoder so an incomplete RX frame cannot carry across sessions. Bulk OUT data is dispatched only while configured. | Decoder session-reset regression in `test_proto.c`; enumeration and endpoint behaviour require a USB host. |
| CAN TX mailbox reuse | `fill_mailboxes()` refilled any mailbox with TME set. After a transmission completes, TME, RQCP and TXOK are set until the TX ISR runs; refilling in that window overwrote `c.in_mailbox[m]`, so `CAN_TX_DONE` could report the next frame instead of the sent one. | `can_tx_free_mailbox()` (pure, `can_timing.c`) only returns a mailbox with TME set **and** RQCP clear, i.e. after the ISR has consumed the completion. ISR unchanged. | `test_can_open.c` (`test_mailbox_selection`): explicit race cases plus all 64 TME/RQCP combinations; the old TME-only selection fails 32 checks. |
| Clock start-up waits | PLL lock and the SYSCLK switch were waited for without limit; on clock failure `main` still initialised TIM2 assuming 72 MHz and blinked "about 4 Hz", which is not a defined rate on HSI. | Every clock wait is bounded (iteration counts, no time base needed). On failure the firmware requests HSI and disables PLL/HSE only after the switch is confirmed; `main` starts nothing clock-dependent (no TIM2, USB, CAN, LIN, no interrupt source); `board_init()` still sets LIN TXD recessive and releases CAN TXD. Indication without timing: activity LED on, power LED off. | hardware-only (needs a failing crystal); logic reviewed, ARM build checked. |
| USB core waits | AHB idle, core soft reset and TX/RX FIFO flush waits were unbounded. | Bounded to 10 ms each (TIM2). On timeout the device soft-disconnects (`DCTL.SDIS`), powers the transceiver and VBUS comparator down (`GCCFG = 0`), ends the session (CAN/LIN closed) and ignores USB until reset; PA9 is not touched. Both LEDs steady on. D+ is also kept released until the core is set up. | hardware-only. |
| EP0 SETUP flush | A SETUP arriving while stale EP0 IN data was pending flushed **all** TX FIFOs (`TXFNUM = 0x10`), which could drop an EP2 bulk IN transfer in progress; its completion never came and `u.in_busy` stayed set, stopping all device-to-host traffic. | Only the EP0 TX FIFO is flushed (`TXFNUM = 0`, RM0008 `OTG_FS_GRSTCTL`); the all-FIFO flush remains only in the bus reset, where the queue state is reset with it. | hardware-only (needs a host aborting a control transfer during bulk IN). |
| Detached operation | On USB session end the decoder and boot request were reset, but CAN/LIN stayed open: with the board externally powered it kept acknowledging/transmitting CAN frames and answering LIN headers with published responses that nobody could stop. | The session-end callback (bus reset, SET_CONFIGURATION, VBUS session end, USB core failure; not suspend) closes CAN and LIN and clears published LIN responses; the host must re-open after re-enumeration. Invalid B-session also blocks endpoint work. A CAN initialization timeout resets and gates CAN and releases TXD even if the interface never opened. | hardware-only (bring-up steps 8.4 and 9.5). |
| GET_INFO / USB product | Reported "BusLink CH-OBD.M02". | Reports `CanLinBus_01` (USB manufacturer string stays "BusLink"); CH-OBD.M02 provenance kept in `board.h` and `docs/pinmap.md`. | visible in bring-up step 6. |

## Additional audit checks

- **Clocks** (`system.c`): HSE 8 MHz, PREDIV1 /1, PLLMUL x9 -> 72 MHz, FLASH 2 wait states +
  prefetch, AHB 72, APB1 /2 = 36 MHz (bxCAN, TIM2 x2 = 72 MHz -> 1 MHz tick), APB2 72 MHz
  (USART1), OTGFSPRE = 0 -> 2 x 72 / 3 = 48 MHz USB. Matches RM0008 connectivity-line clock tree.
  HSE start-up, PLL lock and the clock switch are all bounded (see table); the failure path
  assumes no clock rate. Expected `RCC_CFGR` value is in bring-up step 4.
  **hardware-only:** crystal start-up margin and the failure indication.
- **Startup/vector table** (`startup.c`, `stm32f105rb.ld`): 16 + 68 vectors, initial SP = end of
  64 KiB SRAM, `.data` copy / `.bss` clear, `.noinit` boot request survives a software reset.
  Validated in CI by `tools/ci/verify_firmware.py` (entry, vector table, Thumb bits).
- **ROM bootloader jump**: `SYSTEM_MEMORY_BASE` = 0x1FFFB000 (connectivity line system memory),
  the jump happens right after reset with clocks and peripherals in reset state; the firmware requires the ACK to queue and the USB TX path to drain within 100 ms in the same
  session before jumping. A timeout or session loss cancels the request. On success D+ is released (`DCTL.SDIS`) for 50 ms before the reset. AN2606:
  USB DFU on STM32F105/107 needs HSE 8, 14.7456 or 25 MHz and uses PA9 for VBUS detection.
  **hardware-only:** that DFU actually enumerates on this board.
- **CAN/LIN interrupts and buffers**: CAN RX/TX ISRs share one priority (never nested), event
  queue power-of-two with overrun counting; LIN ISR and main-loop access to the state machine are
  in critical sections; LIN response buffer bounded (9 bytes); `LIN_RESPONSE` length validated
  against its `len` field.
- **Timeouts and recovery**: bxCAN init request has a 10 ms timeout, automatic bus-off recovery
  (`ABOM`) is enabled; LIN response and stuck-header timeouts in `lin_poll()`.
  **hardware-only:** behaviour on a real bus (bring-up steps 7-9).

## Verification status

Software, measured here: native CTest (`protocol_vectors`, `can_open_gating` incl. mailbox
selection) and an ARM build of the firmware with Ubuntu `gcc-arm-none-eabi` 14.2.1 /
newlib 4.6.0 (packages unpacked locally, not the audited Noble toolchain): no warnings,
`tools/ci/verify_firmware.py` passes, the linker map contains exactly the five audited runtime
archive members (`libgcc.a(_aeabi_uldivmod.o)`, `libgcc.a(_udivmoddi4.o)`, `libgcc.a(_dvmd_tls.o)`,
`libc_nano.a(libc_a-memset.o)`, `libc_nano.a(libc_a-memcpy.o)`) plus `libbl_protocol.a`. The CI
licence gate still requires the Noble package versions. Nothing on this page has been measured on
hardware.

## Remaining hardware-only questions

1. PA9 routing (direct, divider, none) and whether the board is exclusively bus powered.
2. HSE crystal start-up and accuracy (CAN bit timing tolerance).
3. USB enumeration, re-enumeration after unplug, and DFU entry via `ENTER_BOOTLOADER`.
4. CAN transceiver (MAX3051) levels and bus-off recovery on a bench network.
5. LIN line levels with SLP_N permanently high, TXD recessive while closed, TJA1021 behaviour
   at power-up before the firmware sets PB6 (the pin floats until then).
6. Clock-failure and USB-core-failure paths (bounded waits, LED states, safe disconnect).
7. EP0 FIFO-only flush under a host that aborts control transfers during bulk IN traffic.
8. CAN/LIN shutdown on USB session end with the board externally powered.
