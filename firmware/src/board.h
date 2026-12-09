/*
 * Board support for the CanLinBus_01 device (STM32F105RBT6, LQFP-64). The pin assignment was
 * traced from the CH-OBD.M02 PCB, the compatible board this firmware was first written for;
 * see docs/pinmap.md. Everything board-specific lives here.
 */
#ifndef BOARD_H
#define BOARD_H

#include "regs.h"

#define BOARD_NAME "CanLinBus_01" /* GET_INFO name and USB product string */
#define BOARD_HSE_HZ 8000000u

/* CAN1 remapped to PB8 (RX, pin 61) / PB9 (TX, pin 62) -> MAX3051 RXD (4) / TXD (1). */
#define BOARD_CAN_PORT GPIOB
#define BOARD_CAN_RX_PIN 8
#define BOARD_CAN_TX_PIN 9

/* USART1 remapped to PB6 (TX, pin 58) / PB7 (RX, pin 59) -> TJA1021 TXD (4) / RXD (1) (measured).
 * TJA1021 SLP_N (2) is permanently pulled high on the PCB, so the transceiver is always in normal
 * mode; PB5 (pin 57) is not connected and is not driven. While LIN is closed the firmware therefore
 * holds TXD recessive (PB6 output high) instead of putting the transceiver to sleep. */
#define BOARD_LIN_PORT GPIOB
#define BOARD_LIN_TX_PIN 6
#define BOARD_LIN_RX_PIN 7

/* Status LEDs through 300R (pins 26 / 28). Active high. */
#define BOARD_LED_PORT GPIOB
#define BOARD_LED_POWER_PIN 0
#define BOARD_LED_ACT_PIN 2
#define BOARD_LED_ACTIVE_HIGH 1

/* USB OTG FS: PA11 DM (44), PA12 DP (45), VBUS sense PA9 (42). PA9 is always an input used by the
 * OTG_FS B-device VBUS comparator (GCCFG.VBUSBSEN). It is never driven. Verify that PA9 follows VBUS
 * and has a defined level when VBUS is absent before attaching USB
 * (docs/hardware/first-bringup.md). */
#define BOARD_VBUS_PORT GPIOA
#define BOARD_VBUS_PIN 9

#endif
