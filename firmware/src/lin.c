#include "lin.h"

#include <string.h>

#include "board.h"
#include "proto.h"
#include "regs.h"
#include "system.h"

#define EVQ_SIZE 32u /* power of two */

enum rx_state { RX_IDLE, RX_SYNC, RX_PID, RX_DATA };

typedef struct {
    uint8_t len; /* 0 = not published */
    uint8_t checksum_type;
    uint8_t data[8];
} response_t;

static struct {
    bool open;
    uint8_t role;
    uint32_t bit_us;
    response_t responses[64];

    /* receive state machine (ISR; main touches it only with interrupts off) */
    volatile uint8_t state;
    uint8_t pid;
    uint8_t buf[9];
    uint8_t n;
    bool framing_error;
    uint32_t t_pid, t_last;

    /* transmit queue (main writes with interrupts off, ISR drains) */
    uint8_t tx[12];
    volatile uint8_t tx_n, tx_i;

    lin_event_t evq[EVQ_SIZE];
    uint32_t evq_head, evq_tail;
} l;

static void tx_queue(const uint8_t *data, uint8_t len)
{
    memcpy(l.tx, data, len);
    l.tx_i = 0;
    l.tx_n = len;
    USART1_CR1 |= USART_CR1_TXEIE;
}

/* Called with interrupts disabled (from the ISR or from main inside a critical section). */
static void finish_frame(void)
{
    uint8_t id = l.pid & 0x3F;
    lin_event_t *ev = &l.evq[l.evq_head & (EVQ_SIZE - 1)];
    if (l.evq_head - l.evq_tail >= EVQ_SIZE) {
        l.state = RX_IDLE;
        return; /* host not keeping up: drop */
    }
    ev->ts_us = time_us();
    ev->id = id;
    ev->len = 0;
    if (l.framing_error) {
        ev->status = BL_LIN_FRAMING_ERROR;
    } else if (l.n == 0) {
        ev->status = BL_LIN_NO_RESPONSE;
    } else {
        uint8_t dlen = (uint8_t)(l.n - 1);
        uint8_t cs = l.buf[dlen];
        bool classic_ok = bl_lin_checksum(l.buf, dlen, -1) == cs;
        bool enhanced_ok = id < 0x3C && bl_lin_checksum(l.buf, dlen, l.pid) == cs;
        ev->status = (dlen && (classic_ok || enhanced_ok)) ? BL_LIN_OK : BL_LIN_CHECKSUM_ERROR;
        ev->len = dlen;
        memcpy(ev->data, l.buf, dlen);
    }
    l.evq_head++;
    l.state = RX_IDLE;
}

static void on_break(void)
{
    if (l.state == RX_DATA)
        finish_frame();
    l.state = RX_SYNC;
    l.t_last = time_us();
}

static void on_byte(uint8_t byte, bool framing_error)
{
    uint32_t now = time_us();
    if (framing_error && byte == 0x00) { /* the break itself */
        on_break();
        return;
    }
    switch (l.state) {
    case RX_SYNC:
        l.state = (byte == 0x55 && !framing_error) ? RX_PID : RX_IDLE;
        break;
    case RX_PID: {
        if (framing_error || bl_lin_pid(byte & 0x3F) != byte) {
            l.state = RX_IDLE; /* parity error: not a valid header */
            break;
        }
        l.pid = byte;
        l.n = 0;
        l.framing_error = false;
        l.t_pid = l.t_last = now;
        l.state = RX_DATA;
        const response_t *r = &l.responses[byte & 0x3F];
        if (r->len) {
            uint8_t out[9];
            memcpy(out, r->data, r->len);
            out[r->len] = bl_lin_checksum(r->data, r->len, r->checksum_type == BL_LIN_ENHANCED ? byte : -1);
            tx_queue(out, (uint8_t)(r->len + 1));
        }
        break;
    }
    case RX_DATA:
        l.buf[l.n++] = byte;
        l.t_last = now;
        if (framing_error)
            l.framing_error = true;
        if (l.n == sizeof l.buf)
            finish_frame();
        break;
    default:
        break;
    }
}

void USART1_IRQHandler(void)
{
    uint32_t sr = USART1_SR;
    if (sr & USART_SR_LBD) {
        USART1_SR = ~USART_SR_LBD;
        on_break();
    }
    if (sr & (USART_SR_RXNE | USART_SR_ORE)) {
        uint8_t byte = (uint8_t)USART1_DR; /* SR then DR read clears RXNE/FE/NE/ORE */
        on_byte(byte, (sr & USART_SR_FE) != 0);
    }
    if ((USART1_CR1 & USART_CR1_TXEIE) && (sr & USART_SR_TXE)) {
        if (l.tx_i < l.tx_n)
            USART1_DR = l.tx[l.tx_i++];
        else
            USART1_CR1 &= ~USART_CR1_TXEIE;
    }
}

/* TJA1021 SLP_N is hard-wired high (normal mode): the transceiver drives the bus from TXD whenever
 * the board is powered. While USART1 is off, PB6 is a push-pull output held high (recessive). */
static void tx_pin_recessive(void)
{
    gpio_write(BOARD_LIN_PORT, BOARD_LIN_TX_PIN, true);
    gpio_config(BOARD_LIN_PORT, BOARD_LIN_TX_PIN, GPIO_OUT_PP_2M);
}

static void usart1_reset_and_stop(void)
{
    RCC_APB2RSTR |= RCC_APB2ENR_USART1;
    RCC_APB2RSTR &= ~RCC_APB2ENR_USART1;
    RCC_APB2ENR &= ~RCC_APB2ENR_USART1;
}

void lin_init(void)
{
    RCC_APB2ENR |= RCC_APB2ENR_IOPB;
    tx_pin_recessive();
}

int lin_open(uint32_t baud, uint8_t role)
{
    if (l.open)
        return BL_NACK_BUSY;
    if (baud < 1000 || baud > 20000 || role > BL_LIN_SLAVE)
        return BL_NACK_BAD_PARAM;

    nvic_disable(IRQ_USART1);
    tx_pin_recessive(); /* stays recessive until USART1 drives an idle (high) line */
    RCC_APB2ENR |= RCC_APB2ENR_AFIO | RCC_APB2ENR_IOPB | RCC_APB2ENR_USART1;
    RCC_APB2RSTR |= RCC_APB2ENR_USART1; /* clean USART state, no stale flags */
    RCC_APB2RSTR &= ~RCC_APB2ENR_USART1;
    AFIO_MAPR = (AFIO_MAPR & ~(7u << 24)) | AFIO_MAPR_USART1_REMAP | AFIO_MAPR_SWJ_SWD_ONLY;
    gpio_config(BOARD_LIN_PORT, BOARD_LIN_RX_PIN, GPIO_IN_PULL);
    gpio_write(BOARD_LIN_PORT, BOARD_LIN_RX_PIN, true);

    l.state = RX_IDLE;
    l.tx_n = l.tx_i = 0;
    l.evq_head = l.evq_tail = 0;
    l.bit_us = 1000000u / baud;
    l.role = role;

    USART1_CR1 = 0;
    USART1_BRR = (PCLK2_HZ + baud / 2) / baud;
    USART1_CR2 = USART_CR2_LINEN | USART_CR2_LBDL | USART_CR2_LBDIE; /* 11-bit break detection */
    USART1_CR3 = 0;
    USART1_CR1 = USART_CR1_UE | USART_CR1_TE | USART_CR1_RE | USART_CR1_RXNEIE;
    gpio_config(BOARD_LIN_PORT, BOARD_LIN_TX_PIN, GPIO_AF_PP_50M); /* USART TX idles high */
    nvic_clear_pending(IRQ_USART1);
    l.open = true;
    nvic_enable(IRQ_USART1);
    return 0;
}

void lin_close(void)
{
    if (!l.open)
        return;
    nvic_disable(IRQ_USART1);
    tx_pin_recessive(); /* before the USART stops driving the pin */
    USART1_CR1 = 0;
    usart1_reset_and_stop();
    nvic_clear_pending(IRQ_USART1);
    uint32_t primask = irq_save();
    l.state = RX_IDLE;
    l.tx_n = l.tx_i = 0;
    l.open = false;
    irq_restore(primask);
}

bool lin_is_open(void) { return l.open; }
uint8_t lin_role(void) { return l.role; }

int lin_send_header(uint8_t id)
{
    if (!l.open)
        return BL_NACK_NOT_OPEN;
    if (l.role != BL_LIN_MASTER)
        return BL_NACK_NOT_SUPPORTED;
    if (id > 0x3F)
        return BL_NACK_BAD_PARAM;
    uint32_t primask = irq_save();
    bool busy = l.state != RX_IDLE || l.tx_i < l.tx_n;
    if (!busy) {
        const uint8_t header[2] = {0x55, bl_lin_pid(id)};
        USART1_CR1 |= USART_CR1_SBK; /* break first, then the queued sync + PID */
        tx_queue(header, 2);
    }
    irq_restore(primask);
    return busy ? BL_NACK_BUSY : 0;
}

int lin_set_response(uint8_t id, const uint8_t *data, uint8_t len, uint8_t checksum_type)
{
    if (id > 0x3F || len > 8 || checksum_type > BL_LIN_ENHANCED)
        return BL_NACK_BAD_PARAM;
    uint32_t primask = irq_save();
    response_t *r = &l.responses[id];
    r->len = len;
    r->checksum_type = checksum_type;
    memcpy(r->data, data, len);
    irq_restore(primask);
    return 0;
}

void lin_clear_responses(void)
{
    uint32_t primask = irq_save();
    memset(l.responses, 0, sizeof l.responses);
    irq_restore(primask);
}

void lin_poll(void)
{
    if (!l.open)
        return;
    uint32_t primask = irq_save();
    if (l.state == RX_DATA) {
        uint32_t now = time_us();
        /* no answer within ~10 byte times, or a gap of 3 byte times after the last byte */
        bool timeout = l.n == 0 ? now - l.t_pid > 140u * l.bit_us : now - l.t_last > 30u * l.bit_us;
        if (timeout)
            finish_frame();
    } else if (l.state != RX_IDLE && l.tx_i >= l.tx_n) {
        /* stuck half-way through a header (noise): reset after a frame time */
        if (time_us() - l.t_last > 200u * l.bit_us)
            l.state = RX_IDLE;
    }
    irq_restore(primask);
}

bool lin_pop_event(lin_event_t *ev)
{
    uint32_t primask = irq_save();
    bool any = l.evq_tail != l.evq_head;
    if (any) {
        *ev = l.evq[l.evq_tail & (EVQ_SIZE - 1)];
        l.evq_tail++;
    }
    irq_restore(primask);
    return any;
}
