#include "system.h"

#include "regs.h"

extern volatile uint32_t g_boot_request;
static volatile uint32_t s_tim2_wraps; /* TIM2 is 16-bit: software extends it */

bool clock_init(void)
{
    RCC_CR |= RCC_CR_HSEON;
    for (uint32_t i = 0; !(RCC_CR & RCC_CR_HSERDY); i++)
        if (i > 500000u)
            return false;

    FLASH_ACR = (1u << 4) | 2u; /* prefetch, 2 wait states for 72 MHz */
    RCC_CFGR2 = 0;              /* PREDIV1 = HSE / 1 */
    RCC_CFGR = (7u << 18)       /* PLLMUL x9 -> 72 MHz */
               | (1u << 16)     /* PLL source PREDIV1 */
               | (4u << 8);     /* APB1 /2 = 36 MHz; APB2 = AHB = 72 MHz; OTGFSPRE=0: 144/3 = 48 MHz */
    RCC_CR |= RCC_CR_PLLON;
    while (!(RCC_CR & RCC_CR_PLLRDY)) {
    }
    RCC_CFGR |= 2u; /* SYSCLK = PLL */
    while ((RCC_CFGR & (3u << 2)) != (2u << 2)) {
    }
    return true;
}

void timebase_init(void)
{
    RCC_APB1ENR |= RCC_APB1ENR_TIM2;
    TIM2_PSC = (2u * PCLK1_HZ) / 1000000u - 1u; /* timer clock is 2 x PCLK1 -> 1 MHz */
    TIM2_ARR = 0xFFFFu;
    TIM2_EGR = 1u; /* load prescaler */
    TIM2_SR = 0;
    TIM2_DIER = 1u;
    TIM2_CR1 = 1u;
    nvic_enable(IRQ_TIM2);
}

void TIM2_IRQHandler(void)
{
    if (TIM2_SR & 1u) {
        TIM2_SR = 0;
        s_tim2_wraps++;
    }
}

uint64_t time_us64(void)
{
    uint32_t primask = irq_save();
    uint32_t wraps = s_tim2_wraps;
    uint32_t cnt = TIM2_CNT;
    if ((TIM2_SR & 1u) && cnt < 0x8000u) /* wrapped, interrupt not served yet */
        wraps++;
    irq_restore(primask);
    return ((uint64_t)wraps << 16) | cnt;
}

uint32_t time_us(void) { return (uint32_t)time_us64(); }

void delay_us(uint32_t us)
{
    uint32_t start = time_us();
    while (time_us() - start < us) {
    }
}

void gpio_config(uint32_t port, unsigned pin, uint32_t mode)
{
    volatile uint32_t *cr = pin < 8 ? &GPIO_CRL(port) : &GPIO_CRH(port);
    unsigned shift = (pin & 7u) * 4u;
    *cr = (*cr & ~(0xFu << shift)) | (mode << shift);
}

void reset_to_bootloader(void)
{
    OTG_DCTL |= DCTL_SDIS; /* drop off the bus so the host sees the DFU device enumerate */
    delay_us(50000);
    g_boot_request = BOOT_REQUEST_MAGIC;
    __asm volatile("dsb");
    SCB_AIRCR = 0x05FA0004u;
    for (;;) {
    }
}
