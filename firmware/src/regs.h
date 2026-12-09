/* Minimal STM32F105 (connectivity line) register map, from RM0008. Only what this firmware uses. */
#ifndef REGS_H
#define REGS_H

#include <stdint.h>

#define REG32(addr) (*(volatile uint32_t *)(uintptr_t)(addr))

/* ---- core */
#define SCB_AIRCR REG32(0xE000ED0Cu)
#define SCB_VTOR REG32(0xE000ED08u)
#define NVIC_ISER(n) REG32(0xE000E100u + 4u * (n))
#define NVIC_ICER(n) REG32(0xE000E180u + 4u * (n))
#define NVIC_ICPR(n) REG32(0xE000E280u + 4u * (n))

/* ---- RCC */
#define RCC_BASE 0x40021000u
#define RCC_CR REG32(RCC_BASE + 0x00)
#define RCC_CFGR REG32(RCC_BASE + 0x04)
#define RCC_APB2RSTR REG32(RCC_BASE + 0x0C)
#define RCC_APB1RSTR REG32(RCC_BASE + 0x10)
#define RCC_AHBENR REG32(RCC_BASE + 0x14)
#define RCC_APB2ENR REG32(RCC_BASE + 0x18)
#define RCC_APB1ENR REG32(RCC_BASE + 0x1C)
#define RCC_CFGR2 REG32(RCC_BASE + 0x2C)

#define RCC_CR_HSEON (1u << 16)
#define RCC_CR_HSERDY (1u << 17)
#define RCC_CR_PLLON (1u << 24)
#define RCC_CR_PLLRDY (1u << 25)
#define RCC_AHBENR_OTGFS (1u << 12)
#define RCC_APB2ENR_AFIO (1u << 0)
#define RCC_APB2ENR_IOPA (1u << 2)
#define RCC_APB2ENR_IOPB (1u << 3)
#define RCC_APB2ENR_IOPC (1u << 4)
#define RCC_APB2ENR_USART1 (1u << 14)
#define RCC_APB1ENR_TIM2 (1u << 0)
#define RCC_APB1ENR_CAN1 (1u << 25)

/* ---- FLASH */
#define FLASH_ACR REG32(0x40022000u)

/* ---- GPIO / AFIO */
#define GPIOA 0x40010800u
#define GPIOB 0x40010C00u
#define GPIOC 0x40011000u
#define GPIO_CRL(p) REG32((p) + 0x00)
#define GPIO_CRH(p) REG32((p) + 0x04)
#define GPIO_IDR(p) REG32((p) + 0x08)
#define GPIO_ODR(p) REG32((p) + 0x0C)
#define GPIO_BSRR(p) REG32((p) + 0x10)
#define GPIO_BRR(p) REG32((p) + 0x14)

/* CNF|MODE nibbles */
#define GPIO_IN_FLOAT 0x4u
#define GPIO_IN_PULL 0x8u /* up/down chosen by ODR */
#define GPIO_OUT_PP_2M 0x2u
#define GPIO_AF_PP_50M 0xBu

#define AFIO_MAPR REG32(0x40010004u)
#define AFIO_MAPR_USART1_REMAP (1u << 2)
#define AFIO_MAPR_CAN1_REMAP_PB8_PB9 (2u << 13)
#define AFIO_MAPR_CAN1_REMAP_MASK (3u << 13)
#define AFIO_MAPR_SWJ_SWD_ONLY (2u << 24)

/* ---- TIM2 (16-bit on F1) */
#define TIM2_BASE 0x40000000u
#define TIM2_CR1 REG32(TIM2_BASE + 0x00)
#define TIM2_DIER REG32(TIM2_BASE + 0x0C)
#define TIM2_SR REG32(TIM2_BASE + 0x10)
#define TIM2_EGR REG32(TIM2_BASE + 0x14)
#define TIM2_CNT REG32(TIM2_BASE + 0x24)
#define TIM2_PSC REG32(TIM2_BASE + 0x28)
#define TIM2_ARR REG32(TIM2_BASE + 0x2C)

/* ---- USART1 */
#define USART1_BASE 0x40013800u
#define USART1_SR REG32(USART1_BASE + 0x00)
#define USART1_DR REG32(USART1_BASE + 0x04)
#define USART1_BRR REG32(USART1_BASE + 0x08)
#define USART1_CR1 REG32(USART1_BASE + 0x0C)
#define USART1_CR2 REG32(USART1_BASE + 0x10)
#define USART1_CR3 REG32(USART1_BASE + 0x14)
#define USART_SR_FE (1u << 1)
#define USART_SR_NE (1u << 2)
#define USART_SR_ORE (1u << 3)
#define USART_SR_RXNE (1u << 5)
#define USART_SR_TXE (1u << 7)
#define USART_SR_LBD (1u << 8)
#define USART_CR1_SBK (1u << 0)
#define USART_CR1_RE (1u << 2)
#define USART_CR1_TE (1u << 3)
#define USART_CR1_RXNEIE (1u << 5)
#define USART_CR1_TXEIE (1u << 7)
#define USART_CR1_UE (1u << 13)
#define USART_CR2_LBDL (1u << 5)
#define USART_CR2_LBDIE (1u << 6)
#define USART_CR2_LINEN (1u << 14)
#define USART_CR3_EIE (1u << 0)

/* ---- bxCAN1 */
#define CAN1_BASE 0x40006400u
#define CAN_MCR REG32(CAN1_BASE + 0x000)
#define CAN_MSR REG32(CAN1_BASE + 0x004)
#define CAN_TSR REG32(CAN1_BASE + 0x008)
#define CAN_RF0R REG32(CAN1_BASE + 0x00C)
#define CAN_IER REG32(CAN1_BASE + 0x014)
#define CAN_ESR REG32(CAN1_BASE + 0x018)
#define CAN_BTR REG32(CAN1_BASE + 0x01C)
#define CAN_TIR(m) REG32(CAN1_BASE + 0x180 + 0x10 * (m))
#define CAN_TDTR(m) REG32(CAN1_BASE + 0x184 + 0x10 * (m))
#define CAN_TDLR(m) REG32(CAN1_BASE + 0x188 + 0x10 * (m))
#define CAN_TDHR(m) REG32(CAN1_BASE + 0x18C + 0x10 * (m))
#define CAN_RI0R REG32(CAN1_BASE + 0x1B0)
#define CAN_RDT0R REG32(CAN1_BASE + 0x1B4)
#define CAN_RDL0R REG32(CAN1_BASE + 0x1B8)
#define CAN_RDH0R REG32(CAN1_BASE + 0x1BC)
#define CAN_FMR REG32(CAN1_BASE + 0x200)
#define CAN_FM1R REG32(CAN1_BASE + 0x204)
#define CAN_FS1R REG32(CAN1_BASE + 0x20C)
#define CAN_FFA1R REG32(CAN1_BASE + 0x214)
#define CAN_FA1R REG32(CAN1_BASE + 0x21C)
#define CAN_FR1(b) REG32(CAN1_BASE + 0x240 + 8 * (b))
#define CAN_FR2(b) REG32(CAN1_BASE + 0x244 + 8 * (b))

#define CAN_MCR_INRQ (1u << 0)
#define CAN_MCR_SLEEP (1u << 1)
#define CAN_MCR_TXFP (1u << 2)
#define CAN_MCR_ABOM (1u << 6)
#define CAN_MCR_RESET (1u << 15)
#define CAN_MSR_INAK (1u << 0)
#define CAN_TSR_RQCP(m) (1u << (8 * (m)))
#define CAN_TSR_TXOK(m) (2u << (8 * (m)))
#define CAN_TSR_TME(m) (1u << (26 + (m)))
#define CAN_RF0R_FMP0 3u
#define CAN_RF0R_FOVR0 (1u << 4)
#define CAN_RF0R_RFOM0 (1u << 5)
#define CAN_IER_TMEIE (1u << 0)
#define CAN_IER_FMPIE0 (1u << 1)
#define CAN_IER_FOVIE0 (1u << 3)
#define CAN_BTR_LBKM (1u << 30)
#define CAN_BTR_SILM (1u << 31)
#define CAN_FMR_FINIT 1u
#define CAN_XIR_TXRQ (1u << 0)
#define CAN_XIR_RTR (1u << 1)
#define CAN_XIR_IDE (1u << 2)

/* ---- USB OTG FS */
#define OTG_BASE 0x50000000u
#define OTG(off) REG32(OTG_BASE + (off))
#define OTG_GOTGCTL OTG(0x000)
#define OTG_GOTGINT OTG(0x004)
#define OTG_GAHBCFG OTG(0x008)
#define OTG_GUSBCFG OTG(0x00C)
#define OTG_GRSTCTL OTG(0x010)
#define OTG_GINTSTS OTG(0x014)
#define OTG_GINTMSK OTG(0x018)
#define OTG_GRXSTSP OTG(0x020)
#define OTG_GRXFSIZ OTG(0x024)
#define OTG_DIEPTXF0 OTG(0x028)
#define OTG_GCCFG OTG(0x038)
#define OTG_DIEPTXF(n) OTG(0x104 + 4 * ((n) - 1))
#define OTG_DCFG OTG(0x800)
#define OTG_DCTL OTG(0x804)
#define OTG_DIEPMSK OTG(0x810)
#define OTG_DOEPMSK OTG(0x814)
#define OTG_DAINTMSK OTG(0x81C)
#define OTG_DIEPCTL(n) OTG(0x900 + 0x20 * (n))
#define OTG_DIEPINT(n) OTG(0x908 + 0x20 * (n))
#define OTG_DIEPTSIZ(n) OTG(0x910 + 0x20 * (n))
#define OTG_DTXFSTS(n) OTG(0x918 + 0x20 * (n))
#define OTG_DOEPCTL(n) OTG(0xB00 + 0x20 * (n))
#define OTG_DOEPINT(n) OTG(0xB08 + 0x20 * (n))
#define OTG_DOEPTSIZ(n) OTG(0xB10 + 0x20 * (n))
#define OTG_PCGCCTL OTG(0xE00)
#define OTG_FIFO(n) OTG(0x1000 + 0x1000 * (n))

#define GRSTCTL_CSRST (1u << 0)
#define GRSTCTL_RXFFLSH (1u << 4)
#define GRSTCTL_TXFFLSH (1u << 5)
#define GRSTCTL_TXFNUM_ALL (0x10u << 6)
#define GRSTCTL_AHBIDL (1u << 31)
#define GUSBCFG_PHYSEL (1u << 6)
#define GUSBCFG_TRDT(x) ((uint32_t)(x) << 10)
#define GUSBCFG_FDMOD (1u << 30)
#define GINTSTS_OTGINT (1u << 2)
#define GINTSTS_RXFLVL (1u << 4)
#define GOTGCTL_BSVLD (1u << 19) /* B-session valid */
#define GOTGINT_SEDET (1u << 2) /* session end: VBUS below B-session valid */
#define GINTSTS_USBSUSP (1u << 11)
#define GINTSTS_USBRST (1u << 12)
#define GINTSTS_ENUMDNE (1u << 13)
#define GINTSTS_IEPINT (1u << 18)
#define GINTSTS_WKUPINT (1u << 31)
#define GCCFG_PWRDWN (1u << 16)
#define GCCFG_VBUSBSEN (1u << 19)
#define DCFG_DSPD_FS 3u
#define DCFG_DAD_MASK (0x7Fu << 4)
#define DCTL_SDIS (1u << 1)
#define DCTL_CGINAK (1u << 8)
#define DEPCTL_USBAEP (1u << 15)
#define DEPCTL_STALL (1u << 21)
#define DEPCTL_CNAK (1u << 26)
#define DEPCTL_SNAK (1u << 27)
#define DEPCTL_SD0PID (1u << 28)
#define DEPCTL_EPENA (1u << 31)
#define DEPINT_XFRC (1u << 0)
#define DEPTSIZ_PKTCNT(n) ((uint32_t)(n) << 19)
#define DOEPTSIZ0_STUPCNT3 (3u << 29)

/* ---- device ID */
#define UID_BASE 0x1FFFF7E8u
#define SYSTEM_MEMORY_BASE 0x1FFFB000u /* ROM bootloader, connectivity line */

/* ---- IRQ numbers (F105/F107) */
#define IRQ_CAN1_TX 19
#define IRQ_CAN1_RX0 20
#define IRQ_TIM2 28
#define IRQ_USART1 37

static inline void nvic_enable(int irq) { NVIC_ISER(irq >> 5) = 1u << (irq & 31); }
static inline void nvic_disable(int irq) { NVIC_ICER(irq >> 5) = 1u << (irq & 31); }
static inline void nvic_clear_pending(int irq) { NVIC_ICPR(irq >> 5) = 1u << (irq & 31); }

static inline uint32_t irq_save(void)
{
    uint32_t primask;
    __asm volatile("mrs %0, primask\n cpsid i" : "=r"(primask)::"memory");
    return primask;
}
static inline void irq_restore(uint32_t primask) { __asm volatile("msr primask, %0" ::"r"(primask) : "memory"); }

#endif
