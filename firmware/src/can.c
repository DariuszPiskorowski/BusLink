#include "can.h"

#include <string.h>

#include "board.h"
#include "can_timing.h"
#include "regs.h"
#include "system.h"

#define NUM_FILTERS 14u
#define TXQ_SIZE 32u   /* power of two */
#define EVQ_SIZE 128u  /* power of two */

typedef struct {
    bool used, extended;
    uint32_t id, mask;
} filter_t;

static struct {
    bool open;
    uint8_t mode;
    filter_t filters[NUM_FILTERS];

    bl_can_frame_t txq[TXQ_SIZE];
    uint32_t txq_head, txq_tail;    /* main only */
    bl_can_frame_t in_mailbox[3];   /* written by main before TXRQ, read by the TX ISR */

    can_event_t evq[EVQ_SIZE];
    volatile uint32_t evq_head;     /* ISRs (same priority, never nested) */
    volatile uint32_t evq_tail;     /* main */
    volatile uint32_t overruns;
    uint32_t errors;
} c;

/* ------------------------------------------------------------------ bit timing */

/* Bit timing and CAN_OPEN parameter checks live in can_timing.c (no MMIO, tested natively). */
_Static_assert(CAN_TIMING_BTR_SILM == CAN_BTR_SILM, "CAN_BTR_SILM mismatch");
_Static_assert(CAN_TIMING_BTR_LBKM == CAN_BTR_LBKM, "CAN_BTR_LBKM mismatch");
_Static_assert(CAN_TIMING_TSR_RQCP(2) == CAN_TSR_RQCP(2) && CAN_TIMING_TSR_TME(2) == CAN_TSR_TME(2),
               "CAN_TSR bit mismatch");

/* ------------------------------------------------------------------ filters */

static void apply_filters(void)
{
    CAN_FMR |= CAN_FMR_FINIT;
    CAN_FA1R = 0;
    CAN_FM1R = 0;                     /* mask mode */
    CAN_FS1R = (1u << NUM_FILTERS) - 1; /* 32-bit scale */
    CAN_FFA1R = 0;                    /* all to FIFO0 */
    uint32_t active = 0;
    for (unsigned i = 0; i < NUM_FILTERS; i++) {
        const filter_t *f = &c.filters[i];
        if (!f->used)
            continue;
        if (f->extended) {
            CAN_FR1(i) = (f->id << 3) | CAN_XIR_IDE;
            CAN_FR2(i) = (f->mask << 3) | CAN_XIR_IDE;
        } else {
            CAN_FR1(i) = f->id << 21;
            CAN_FR2(i) = (f->mask << 21) | CAN_XIR_IDE;
        }
        active |= 1u << i;
    }
    if (!active) { /* no filter: accept everything */
        CAN_FR1(0) = 0;
        CAN_FR2(0) = 0;
        active = 1;
    }
    CAN_FA1R = active;
    CAN_FMR &= ~CAN_FMR_FINIT;
}

int can_set_filter(uint8_t index, uint32_t id, uint32_t mask, bool extended)
{
    if (index == BL_FILTER_CLEAR_ALL) {
        memset(c.filters, 0, sizeof c.filters);
    } else if (index < NUM_FILTERS) {
        uint32_t limit = extended ? 0x1FFFFFFFu : 0x7FFu;
        if (id > limit || mask > limit)
            return BL_NACK_BAD_PARAM;
        c.filters[index] = (filter_t){true, extended, id, mask};
    } else {
        return BL_NACK_BAD_PARAM;
    }
    if (c.open)
        apply_filters();
    return 0;
}

/* ------------------------------------------------------------------ open / close */

static void can_stop(void)
{
    nvic_disable(IRQ_CAN1_RX0);
    nvic_disable(IRQ_CAN1_TX);
    CAN_IER = 0;
    CAN_MCR |= CAN_MCR_INRQ;
    RCC_APB1RSTR |= RCC_APB1ENR_CAN1;
    RCC_APB1RSTR &= ~RCC_APB1ENR_CAN1;
    RCC_APB1ENR &= ~RCC_APB1ENR_CAN1;
    nvic_clear_pending(IRQ_CAN1_RX0);
    nvic_clear_pending(IRQ_CAN1_TX);
    gpio_config(BOARD_CAN_PORT, BOARD_CAN_TX_PIN, GPIO_IN_FLOAT); /* MAX3051 TXD idles recessive */
    c.open = false;
}

int can_open(uint32_t bitrate, uint8_t mode)
{
    uint32_t btr;
    if (c.open)
        return BL_NACK_BUSY;
    /* Every parameter is validated before any register is touched. */
    int rc = can_timing_check_open(PCLK1_HZ, bitrate, mode, &btr);
    if (rc)
        return rc;

    RCC_APB2ENR |= RCC_APB2ENR_AFIO | RCC_APB2ENR_IOPB;
    AFIO_MAPR = (AFIO_MAPR & ~(AFIO_MAPR_CAN1_REMAP_MASK | (7u << 24))) | AFIO_MAPR_CAN1_REMAP_PB8_PB9 |
                AFIO_MAPR_SWJ_SWD_ONLY;
    gpio_config(BOARD_CAN_PORT, BOARD_CAN_RX_PIN, GPIO_IN_PULL);
    gpio_write(BOARD_CAN_PORT, BOARD_CAN_RX_PIN, true); /* pull-up */
    gpio_config(BOARD_CAN_PORT, BOARD_CAN_TX_PIN, GPIO_AF_PP_50M);

    RCC_APB1ENR |= RCC_APB1ENR_CAN1;
    RCC_APB1RSTR |= RCC_APB1ENR_CAN1;
    RCC_APB1RSTR &= ~RCC_APB1ENR_CAN1;

    CAN_MCR = CAN_MCR_INRQ; /* leave sleep, enter init */
    for (uint32_t t0 = time_us(); !(CAN_MSR & CAN_MSR_INAK);)
        if (time_us() - t0 > 10000) {
            can_stop();
            return BL_NACK_BUSY;
        }
    CAN_MCR = CAN_MCR_INRQ | CAN_MCR_ABOM | CAN_MCR_TXFP; /* auto bus-off recovery, FIFO TX order */
    CAN_BTR = btr;
    apply_filters();

    c.txq_head = c.txq_tail = 0;
    c.evq_head = c.evq_tail = 0;
    c.mode = mode;
    c.open = true;
    CAN_ESR = 7u << 4; /* LEC = "set by software" */
    CAN_IER = CAN_IER_FMPIE0 | CAN_IER_FOVIE0 | CAN_IER_TMEIE;
    nvic_enable(IRQ_CAN1_RX0);
    nvic_enable(IRQ_CAN1_TX);

    CAN_MCR &= ~CAN_MCR_INRQ; /* joins the bus after 11 recessive bits */
    return 0;
}

void can_close(void)
{
    if (c.open)
        can_stop();
}

bool can_is_open(void) { return c.open; }
uint8_t can_mode(void) { return c.mode; }

/* ------------------------------------------------------------------ transmit */

int can_send(const bl_can_frame_t *frame)
{
    if (c.txq_head - c.txq_tail >= TXQ_SIZE)
        return BL_NACK_TX_FULL;
    c.txq[c.txq_head & (TXQ_SIZE - 1)] = *frame;
    c.txq_head++;
    return 0;
}

static void fill_mailboxes(void)
{
    while (c.txq_tail != c.txq_head) {
        /* A mailbox whose completion (RQCP) the TX ISR has not consumed yet is not reused: the ISR
         * still reads c.in_mailbox[m] for the CAN_TX_DONE event of the previous frame. */
        int m = can_tx_free_mailbox(CAN_TSR);
        if (m < 0)
            return;
        const bl_can_frame_t *f = &c.txq[c.txq_tail & (TXQ_SIZE - 1)];
        c.in_mailbox[m] = *f;
        uint32_t tir = (f->flags & BL_CAN_FLAG_EXT) ? (f->id << 3) | CAN_XIR_IDE : f->id << 21;
        if (f->flags & BL_CAN_FLAG_RTR)
            tir |= CAN_XIR_RTR;
        CAN_TIR(m) = tir;
        CAN_TDTR(m) = f->dlc;
        CAN_TDLR(m) = (uint32_t)f->data[0] | (uint32_t)f->data[1] << 8 | (uint32_t)f->data[2] << 16 |
                      (uint32_t)f->data[3] << 24;
        CAN_TDHR(m) = (uint32_t)f->data[4] | (uint32_t)f->data[5] << 8 | (uint32_t)f->data[6] << 16 |
                      (uint32_t)f->data[7] << 24;
        CAN_TIR(m) = tir | CAN_XIR_TXRQ;
        c.txq_tail++;
    }
}

/* ------------------------------------------------------------------ interrupts */

static can_event_t *event_slot(void)
{
    if (c.evq_head - c.evq_tail >= EVQ_SIZE) {
        c.overruns++;
        return NULL;
    }
    return &c.evq[c.evq_head & (EVQ_SIZE - 1)];
}

void CAN1_RX0_IRQHandler(void)
{
    uint32_t ts = time_us();
    if (CAN_RF0R & CAN_RF0R_FOVR0) {
        CAN_RF0R = CAN_RF0R_FOVR0;
        c.overruns++;
    }
    while (CAN_RF0R & CAN_RF0R_FMP0) {
        uint32_t rir = CAN_RI0R, rdtr = CAN_RDT0R, lo = CAN_RDL0R, hi = CAN_RDH0R;
        CAN_RF0R = CAN_RF0R_RFOM0;
        can_event_t *ev = event_slot();
        if (!ev)
            continue;
        ev->ts_us = ts;
        ev->tx = false;
        ev->frame.flags = (uint8_t)(((rir & CAN_XIR_IDE) ? BL_CAN_FLAG_EXT : 0) | ((rir & CAN_XIR_RTR) ? BL_CAN_FLAG_RTR : 0));
        ev->frame.id = (rir & CAN_XIR_IDE) ? rir >> 3 : rir >> 21;
        ev->frame.dlc = (uint8_t)(rdtr & 0xF);
        if (ev->frame.dlc > 8)
            ev->frame.dlc = 8;
        memcpy(ev->frame.data, &lo, 4);
        memcpy(ev->frame.data + 4, &hi, 4);
        c.evq_head++;
    }
}

void CAN1_TX_IRQHandler(void)
{
    uint32_t ts = time_us();
    uint32_t tsr = CAN_TSR;
    for (unsigned m = 0; m < 3; m++) {
        if (!(tsr & CAN_TSR_RQCP(m)))
            continue;
        CAN_TSR = CAN_TSR_RQCP(m); /* also clears TXOK/ALST/TERR */
        if (!(tsr & CAN_TSR_TXOK(m)))
            continue;
        can_event_t *ev = event_slot();
        if (!ev)
            continue;
        ev->ts_us = ts;
        ev->tx = true;
        ev->frame = c.in_mailbox[m];
        c.evq_head++;
    }
}

/* ------------------------------------------------------------------ main loop side */

void can_poll(void)
{
    if (!c.open)
        return;
    fill_mailboxes();
    uint32_t lec = (CAN_ESR >> 4) & 7u;
    if (lec != 0 && lec != 7) {
        c.errors++;
        CAN_ESR = 7u << 4;
    }
}

bool can_pop_event(can_event_t *ev)
{
    if (c.evq_tail == c.evq_head)
        return false;
    *ev = c.evq[c.evq_tail & (EVQ_SIZE - 1)];
    c.evq_tail++;
    return true;
}

can_status_t can_status(void)
{
    uint32_t esr = CAN_ESR;
    can_status_t s = {BL_ERROR_ACTIVE, (uint8_t)(esr >> 16), (uint8_t)(esr >> 24), (uint8_t)((esr >> 4) & 7u)};
    if (esr & 4u)
        s.state = BL_BUS_OFF;
    else if (esr & 2u)
        s.state = BL_ERROR_PASSIVE;
    else if (esr & 1u)
        s.state = BL_ERROR_WARNING;
    if (s.lec == 7)
        s.lec = 0;
    return s;
}

uint32_t can_take_error_count(void)
{
    uint32_t n = c.errors;
    c.errors = 0;
    return n;
}

uint32_t can_take_overrun_count(void)
{
    uint32_t primask = irq_save();
    uint32_t n = c.overruns;
    c.overruns = 0;
    irq_restore(primask);
    return n;
}
