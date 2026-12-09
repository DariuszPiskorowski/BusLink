/*
 * CH-OBD.M02 board (STM32F105RBT6, LQFP-64), traced from the PCB.
 * Everything board-specific lives here.
 */
#ifndef BOARD_H
#define BOARD_H

#include "regs.h"

#define BOARD_NAME "BusLink CH-OBD.M02"
#define BOARD_HSE_HZ 8000000u

/* CAN1 remapped to PB8 (RX, pin 61) / PB9 (TX, pin 62) -> MAX3051 RXD (4) / TXD (1). */
#define BOARD_CAN_PORT GPIOB
#define BOARD_CAN_RX_PIN 8
#define BOARD_CAN_TX_PIN 9

/* USART1 remapped to PB6 (TX, pin 58) / PB7 (RX, pin 59) -> TJA1021 TXD (4) / RXD (1). */
#define BOARD_LIN_PORT GPIOB
#define BOARD_LIN_TX_PIN 6
#define BOARD_LIN_RX_PIN 7
/* TJA1021 SLP_N (2): high = normal mode. PB5, pin 57. */
#define BOARD_LIN_SLP_PORT GPIOB
#define BOARD_LIN_SLP_PIN 5

/* Status LEDs through 300R (pins 26 / 28). Active high. */
#define BOARD_LED_PORT GPIOB
#define BOARD_LED_POWER_PIN 0
#define BOARD_LED_ACT_PIN 2
#define BOARD_LED_ACTIVE_HIGH 1

/* USB OTG FS: PA11 DM (44), PA12 DP (45), VBUS sense PA9 (42). If PA9 reads low
 * while we are bus powered, it is not wired: drive it high so B-session goes valid. */
#define BOARD_VBUS_PORT GPIOA
#define BOARD_VBUS_PIN 9

#endif
