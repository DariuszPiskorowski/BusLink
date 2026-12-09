/* BusLink firmware: USB CDC <-> protocol v1 <-> bxCAN / LIN. */
#include <string.h>

#include "board.h"
#include "can.h"
#include "lin.h"
#include "proto.h"
#include "regs.h"
#include "system.h"
#include "usb_cdc.h"

#define FW_MAJOR 0
#define FW_MINOR 1
#define FW_PATCH 0
#define EVENT_RESERVE 512u /* events leave this much TX room for command replies */

static struct {
    uint32_t uptime_ms, can_rx, can_tx, can_err, lin_rx, lin_err, rx_overrun, usb_drop;
} stats;

static bl_decoder_t s_decoder;
static uint8_t s_event_seq;
static uint8_t s_uid[12];
static char s_serial[25];
static uint32_t s_led_act_until;
static bool s_bootloader_pending;

/* ------------------------------------------------------------------ output */

static void led(unsigned pin, bool on) { gpio_write(BOARD_LED_PORT, pin, on == BOARD_LED_ACTIVE_HIGH); }

static bool send_packet(uint8_t type, uint8_t seq, const uint8_t *payload, uint16_t len, size_t reserve)
{
    static uint8_t frame[BL_MAX_FRAME];
    size_t n = bl_frame_build(type, seq, payload, len, frame, sizeof frame);
    if (!n || usb_cdc_tx_free() < n + reserve || !usb_cdc_write(frame, n)) {
        stats.usb_drop++;
        return false;
    }
    return true;
}

static void reply(uint8_t seq, uint8_t type, const uint8_t *payload, uint16_t len)
{
    send_packet(type, seq, payload, len, 0);
}

static void ack_or_nack(uint8_t seq, int code)
{
    uint8_t c = (uint8_t)code;
    if (code)
        reply(seq, BL_NACK, &c, 1);
    else
        reply(seq, BL_ACK, NULL, 0);
}

/* Event sequence numbers advance even when an event is dropped, so the host can count losses. */
static void event(uint8_t type, const uint8_t *payload, uint16_t len)
{
    send_packet(type, s_event_seq++, payload, len, EVENT_RESERVE);
}

static void send_can_status(void)
{
    can_status_t s = can_status();
    uint8_t p[8];
    bl_pack_can_status(p, time_us(), s.state, s.tec, s.rec, s.lec);
    event(BL_CAN_STATUS, p, 8);
}

/* ------------------------------------------------------------------ commands */

static void cmd_get_info(uint8_t seq)
{
    uint8_t p[18 + sizeof BOARD_NAME];
    p[0] = BL_PROTOCOL_VERSION;
    p[1] = FW_MAJOR;
    p[2] = FW_MINOR;
    p[3] = FW_PATCH;
    bl_put_u16(&p[4], BL_CAP_CAN | BL_CAP_LIN | BL_CAP_HW_TIMESTAMP);
    memcpy(&p[6], s_uid, 12);
    memcpy(&p[18], BOARD_NAME, sizeof BOARD_NAME - 1);
    reply(seq, BL_INFO, p, (uint16_t)(18 + sizeof BOARD_NAME - 1));
}

static void cmd_get_stats(uint8_t seq)
{
    uint8_t p[32];
    stats.uptime_ms = (uint32_t)(time_us64() / 1000u);
    const uint32_t *v = &stats.uptime_ms;
    for (int i = 0; i < 8; i++)
        bl_put_u32(&p[4 * i], v[i]);
    reply(seq, BL_STATS, p, sizeof p);
}

static void dispatch(const bl_packet_t *pkt)
{
    const uint8_t *p = pkt->payload;
    uint16_t len = pkt->len;
    uint8_t seq = pkt->seq;

    /* Fixed-size commands (incl. ENTER_BOOTLOADER, which must carry no payload) are length-checked
     * before anything acts on them. */
    int length_rc = bl_check_command_length(pkt->type, len);
    if (length_rc) {
        ack_or_nack(seq, length_rc);
        return;
    }

    switch (pkt->type) {
    case BL_GET_INFO:
        cmd_get_info(seq);
        return;
    case BL_CAN_OPEN: {
        int rc = can_open(bl_get_u32(p), p[4]);
        ack_or_nack(seq, rc);
        if (!rc)
            send_can_status();
        return;
    }
    case BL_CAN_CLOSE:
        can_close();
        ack_or_nack(seq, 0);
        return;
    case BL_CAN_TX: {
        bl_can_frame_t f;
        int rc = bl_parse_can_tx(pkt, &f);
        if (!rc && !can_is_open())
            rc = BL_NACK_NOT_OPEN;
        if (!rc && can_mode() == BL_CAN_LISTEN_ONLY)
            rc = BL_NACK_NOT_SUPPORTED;
        if (!rc)
            rc = can_send(&f);
        ack_or_nack(seq, rc);
        return;
    }
    case BL_CAN_FILTER:
        ack_or_nack(seq, can_set_filter(p[0], bl_get_u32(p + 1), bl_get_u32(p + 5), p[9] & BL_CAN_FLAG_EXT));
        return;
    case BL_LIN_OPEN:
        ack_or_nack(seq, lin_open(bl_get_u32(p), p[4]));
        return;
    case BL_LIN_CLOSE:
        lin_close();
        ack_or_nack(seq, 0);
        return;
    case BL_LIN_HEADER:
        ack_or_nack(seq, lin_send_header(p[0]));
        return;
    case BL_LIN_RESPONSE:
        if (len < 3 || len != 3u + p[2]) {
            ack_or_nack(seq, BL_NACK_BAD_LENGTH);
            return;
        }
        ack_or_nack(seq, lin_set_response(p[0], p + 3, p[2], p[1]));
        return;
    case BL_GET_STATS:
        cmd_get_stats(seq);
        return;
    case BL_RESET_STATS:
        memset(&stats, 0, sizeof stats);
        ack_or_nack(seq, 0);
        return;
    case BL_ENTER_BOOTLOADER:
        s_bootloader_pending = send_packet(BL_ACK, seq, NULL, 0, 0);
        return;
    default:
        ack_or_nack(seq, BL_NACK_UNKNOWN_COMMAND);
        return;
    }
}

static void on_usb_rx(const uint8_t *data, size_t len)
{
    bl_packet_t pkt;
    for (size_t i = 0; i < len && !s_bootloader_pending; i++)
        if (bl_decoder_feed(&s_decoder, data[i], &pkt))
            dispatch(&pkt);
}

/* The USB session is gone (bus reset, new configuration, VBUS lost or USB core failure; not on
 * suspend). Nobody can see events or stop the interfaces any more, so the device goes quiet: CAN and
 * LIN are closed (LIN TXD recessive, CAN TXD released), published LIN responses are dropped and the
 * host must open the interfaces again after re-enumeration. */
static void on_usb_session_end(void)
{
    bl_decoder_init(&s_decoder);
    s_bootloader_pending = false;
    can_close();
    lin_close();
    lin_clear_responses();
}

/* ------------------------------------------------------------------ event pump */

static void pump_events(void)
{
    can_event_t ce;
    for (int budget = 32; budget-- && can_pop_event(&ce);) {
        uint8_t p[18];
        size_t n = bl_pack_can_event(p, ce.ts_us, &ce.frame);
        if (ce.tx)
            stats.can_tx++;
        else
            stats.can_rx++;
        event(ce.tx ? BL_CAN_TX_DONE : BL_CAN_RX, p, (uint16_t)n);
        s_led_act_until = time_us() + 20000u;
    }
    lin_event_t le;
    while (lin_pop_event(&le)) {
        uint8_t p[15];
        size_t n = bl_pack_lin_rx(p, le.ts_us, le.id, le.status, le.data, le.len);
        if (le.status == BL_LIN_OK)
            stats.lin_rx++;
        else
            stats.lin_err++;
        event(BL_LIN_RX, p, (uint16_t)n);
        s_led_act_until = time_us() + 20000u;
    }
    stats.can_err += can_take_error_count();
    stats.rx_overrun += can_take_overrun_count();
}

static void watch_can_status(void)
{
    static can_status_t last;
    static uint32_t last_us;
    if (!can_is_open())
        return;
    uint32_t now = time_us();
    if (now - last_us < 10000u)
        return;
    can_status_t s = can_status();
    bool changed = s.state != last.state;
    bool counters = s.tec != last.tec || s.rec != last.rec;
    if (changed || (counters && now - last_us >= 250000u)) {
        send_can_status();
        last = s;
        last_us = now;
    } else if (!counters) {
        last_us = now;
    }
}

/* ------------------------------------------------------------------ boot */

static void board_init(void)
{
    RCC_APB2ENR |= RCC_APB2ENR_AFIO | RCC_APB2ENR_IOPA | RCC_APB2ENR_IOPB | RCC_APB2ENR_IOPC;
    AFIO_MAPR = AFIO_MAPR_SWJ_SWD_ONLY; /* frees PA15, PB3, PB4; SWD stays */
    gpio_config(BOARD_LED_PORT, BOARD_LED_POWER_PIN, GPIO_OUT_PP_2M);
    gpio_config(BOARD_LED_PORT, BOARD_LED_ACT_PIN, GPIO_OUT_PP_2M);
    led(BOARD_LED_POWER_PIN, false);
    led(BOARD_LED_ACT_PIN, false);
    lin_init(); /* TJA1021 is always awake (SLP_N pulled high): hold LIN TXD recessive */
    gpio_config(BOARD_CAN_PORT, BOARD_CAN_TX_PIN, GPIO_IN_FLOAT);

    static const char hex[] = "0123456789ABCDEF";
    memcpy(s_uid, (const void *)UID_BASE, 12);
    for (int i = 0; i < 12; i++) {
        s_serial[2 * i] = hex[s_uid[i] >> 4];
        s_serial[2 * i + 1] = hex[s_uid[i] & 0xF];
    }
}

int main(void)
{
    bool clock_ok = clock_init();
    board_init(); /* GPIO only: LEDs off, LIN TXD recessive, CAN TXD released */

    if (!clock_ok) {
        /* Crystal, PLL or clock switch failed: no clock-derived setting is valid.
         * No time base, USB, CAN or LIN is started and no interrupt source is enabled. Steady indication
         * without any timing assumption: activity LED on, power LED off. */
        led(BOARD_LED_POWER_PIN, false);
        led(BOARD_LED_ACT_PIN, true);
        for (;;) {
        }
    }

    timebase_init();
    __asm volatile("cpsie i");

    bl_decoder_init(&s_decoder);
    usb_cdc_init(s_serial, on_usb_rx, on_usb_session_end);

    for (;;) {
        usb_cdc_poll();
        if (s_bootloader_pending) {
            uint32_t t0 = time_us();
            while (s_bootloader_pending && !usb_cdc_tx_idle() && time_us() - t0 < 100000u)
                usb_cdc_poll();
            if (s_bootloader_pending && usb_cdc_tx_idle()) {
                can_close();
                lin_close();
                reset_to_bootloader();
            }
            s_bootloader_pending = false;
        }
        can_poll();
        lin_poll();
        if (usb_cdc_configured()) {
            pump_events();
            watch_can_status();
        } else {
            can_event_t ce;
            lin_event_t le;
            while (can_pop_event(&ce)) /* nobody listening */
                ;
            while (lin_pop_event(&le))
                ;
        }

        uint32_t now = time_us();
        if (usb_cdc_failed()) { /* USB core timeout: disconnected until reset, both LEDs steady on */
            led(BOARD_LED_POWER_PIN, true);
            led(BOARD_LED_ACT_PIN, true);
            continue;
        }
        led(BOARD_LED_POWER_PIN, usb_cdc_configured() || ((now >> 19) & 1u)); /* slow blink until enumerated */
        led(BOARD_LED_ACT_PIN, (int32_t)(s_led_act_until - now) > 0);
    }
}
