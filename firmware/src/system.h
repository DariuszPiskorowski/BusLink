/* Clocks, microsecond time base, GPIO helpers, reset. */
#ifndef SYSTEM_H
#define SYSTEM_H

#include <stdbool.h>
#include <stdint.h>

#define SYSCLK_HZ 72000000u
#define PCLK1_HZ 36000000u
#define PCLK2_HZ 72000000u
#define BOOT_REQUEST_MAGIC 0xB007D0F0u

/* 8 MHz HSE -> PLL 72 MHz. Every wait is bounded. Returns false if the crystal, the PLL or the clock
 * switch failed. HSI is requested, but the clock constants below do not apply on failure.
 * The caller must leave the time base, USB, CAN and LIN stopped. */
bool clock_init(void);
void timebase_init(void);
uint32_t time_us(void);   /* wraps every ~71 min, like the protocol timestamps */
uint64_t time_us64(void);
void delay_us(uint32_t us);

void gpio_config(uint32_t port, unsigned pin, uint32_t mode);
static inline void gpio_write(uint32_t port, unsigned pin, bool high);
static inline bool gpio_read(uint32_t port, unsigned pin);

/* Resets into the STM32 ROM DFU bootloader. */
__attribute__((noreturn)) void reset_to_bootloader(void);

#include "regs.h"
static inline void gpio_write(uint32_t port, unsigned pin, bool high)
{
    if (high)
        GPIO_BSRR(port) = 1u << pin;
    else
        GPIO_BRR(port) = 1u << pin;
}
static inline bool gpio_read(uint32_t port, unsigned pin) { return (GPIO_IDR(port) >> pin) & 1u; }

#endif
