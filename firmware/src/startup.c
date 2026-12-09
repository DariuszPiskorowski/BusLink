/* Vector table and reset handler. */
#include <stdint.h>

#include "regs.h"
#include "system.h"

extern uint32_t _sidata, _sdata, _edata, _sbss, _ebss, _estack;
int main(void);

__attribute__((section(".noinit"))) volatile uint32_t g_boot_request;

static void jump_to_rom_bootloader(void)
{
    uint32_t sp = *(volatile uint32_t *)SYSTEM_MEMORY_BASE;
    uint32_t pc = *(volatile uint32_t *)(SYSTEM_MEMORY_BASE + 4);
    SCB_VTOR = SYSTEM_MEMORY_BASE;
    __asm volatile("msr msp, %0\n bx %1" ::"r"(sp), "r"(pc));
    for (;;) {
    }
}

void Reset_Handler(void)
{
    /* Straight after reset the chip is clean (HSI, peripherals off): the right state for the ROM DFU. */
    if (g_boot_request == BOOT_REQUEST_MAGIC) {
        g_boot_request = 0;
        jump_to_rom_bootloader();
    }
    for (uint32_t *src = &_sidata, *dst = &_sdata; dst < &_edata;)
        *dst++ = *src++;
    for (uint32_t *dst = &_sbss; dst < &_ebss;)
        *dst++ = 0;
    main();
    for (;;) {
    }
}

void Default_Handler(void)
{
    for (;;) {
    }
}

#define WEAK __attribute__((weak, alias("Default_Handler")))
void NMI_Handler(void) WEAK;
void HardFault_Handler(void) WEAK;
void MemManage_Handler(void) WEAK;
void BusFault_Handler(void) WEAK;
void UsageFault_Handler(void) WEAK;
void SVC_Handler(void) WEAK;
void PendSV_Handler(void) WEAK;
void SysTick_Handler(void) WEAK;
void CAN1_TX_IRQHandler(void) WEAK;
void CAN1_RX0_IRQHandler(void) WEAK;
void TIM2_IRQHandler(void) WEAK;
void USART1_IRQHandler(void) WEAK;

#define IRQ_COUNT 68 /* F105/F107: up to OTG_FS (67) */
typedef void (*vector_t)(void);

__attribute__((section(".isr_vector"), used)) const vector_t g_vectors[16 + IRQ_COUNT] = {
    [0] = (vector_t)&_estack,
    [1] = Reset_Handler,
    [2] = NMI_Handler,
    [3] = HardFault_Handler,
    [4] = MemManage_Handler,
    [5] = BusFault_Handler,
    [6] = UsageFault_Handler,
    [11] = SVC_Handler,
    [14] = PendSV_Handler,
    [15] = SysTick_Handler,
    [16 + IRQ_CAN1_TX] = CAN1_TX_IRQHandler,
    [16 + IRQ_CAN1_RX0] = CAN1_RX0_IRQHandler,
    [16 + IRQ_TIM2] = TIM2_IRQHandler,
    [16 + IRQ_USART1] = USART1_IRQHandler,
};
