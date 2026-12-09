/*
 * USB CDC-ACM on the STM32F105 OTG_FS (Synopsys DWC2) core, device mode, polled.
 * Endpoints: EP0 control, EP1 OUT bulk (host -> device), EP2 IN bulk (device -> host),
 * EP3 IN interrupt (CDC notifications, never used but required by the class).
 */
#include "usb_cdc.h"

#include <string.h>

#include "board.h"
#include "regs.h"
#include "system.h"

#define USB_VID 0x0483u
#define USB_PID 0x5740u
#define EP0_SIZE 64u
#define BULK_SIZE 64u
#define EP_OUT 1u
#define EP_IN 2u
#define EP_NOTIFY 3u

/* FIFO RAM: 320 words in total */
#define RX_FIFO_WORDS 128u
#define EP0_TX_WORDS 16u
#define EP1_TX_WORDS 16u
#define EP2_TX_WORDS 128u
#define EP3_TX_WORDS 16u
#define MAX_IN_TRANSFER (EP2_TX_WORDS * 4u - 1u) /* 511: never a multiple of 64, so no ZLP needed */

#define TX_RING_SIZE 4096u /* power of two */
#define CORE_WAIT_US 10000u /* upper bound for core reset / FIFO flush / AHB idle waits */

static const uint8_t s_device_desc[18] = {
    18, 1, 0x00, 0x02, 0x02, 0x00, 0x00, EP0_SIZE,
    USB_VID & 0xFF, USB_VID >> 8, USB_PID & 0xFF, USB_PID >> 8,
    0x00, 0x01, 1, 2, 3, 1,
};

static const uint8_t s_config_desc[67] = {
    9, 2, 67, 0, 2, 1, 0, 0x80, 50,             /* configuration: 2 interfaces, bus powered 100 mA */
    9, 4, 0, 0, 1, 0x02, 0x02, 0x01, 0,         /* interface 0: CDC communication, ACM */
    5, 0x24, 0x00, 0x10, 0x01,                  /* header, CDC 1.10 */
    5, 0x24, 0x01, 0x00, 1,                     /* call management, data interface 1 */
    4, 0x24, 0x02, 0x02,                        /* ACM: line coding + serial state */
    5, 0x24, 0x06, 0, 1,                        /* union: master 0, slave 1 */
    7, 5, 0x80 | EP_NOTIFY, 3, 16, 0, 255,      /* notification endpoint */
    9, 4, 1, 0, 2, 0x0A, 0x00, 0x00, 0,         /* interface 1: CDC data */
    7, 5, EP_OUT, 2, BULK_SIZE, 0, 0,
    7, 5, 0x80 | EP_IN, 2, BULK_SIZE, 0, 0,
};

static const char *const s_strings[] = {NULL, "BusLink", BOARD_NAME, NULL /* serial */};

static struct {
    usb_rx_cb_t on_rx;
    usb_session_end_cb_t on_session_end;
    const char *serial;
    bool configured;
    bool failed; /* core did not respond: disconnected until power-on/reset */
    uint8_t config_value;
    bool in_busy;
    uint32_t in_len;

    uint8_t setup[8];
    const uint8_t *ep0_ptr;
    uint16_t ep0_left;
    bool ep0_zlp;
    uint8_t ep0_out_request; /* class request waiting for its OUT data stage, 0 = none */
    uint8_t ep0_buf[64];
    uint8_t line_coding[7];

    uint8_t ring[TX_RING_SIZE];
    uint32_t head, tail; /* free-running */
    uint8_t chunk[MAX_IN_TRANSFER + 1];
} u;

/* ------------------------------------------------------------------ FIFO access */

static void fifo_read(uint8_t *dst, uint32_t len)
{
    for (uint32_t i = 0; i < len; i += 4) {
        uint32_t word = OTG_FIFO(0);
        uint32_t n = len - i < 4 ? len - i : 4;
        if (dst)
            memcpy(dst + i, &word, n);
    }
}

static void ep_in_start(unsigned ep, const uint8_t *src, uint32_t len, uint32_t mps)
{
    uint32_t packets = len ? (len + mps - 1) / mps : 1;
    OTG_DIEPTSIZ(ep) = DEPTSIZ_PKTCNT(packets) | len;
    OTG_DIEPCTL(ep) |= DEPCTL_EPENA | DEPCTL_CNAK;
    for (uint32_t i = 0; i < len; i += 4) {
        uint32_t word = 0;
        memcpy(&word, src + i, len - i < 4 ? len - i : 4);
        OTG_FIFO(ep) = word;
    }
}

static void ep0_out_arm(void)
{
    OTG_DOEPTSIZ(0) = DOEPTSIZ0_STUPCNT3 | DEPTSIZ_PKTCNT(1) | EP0_SIZE;
    OTG_DOEPCTL(0) |= DEPCTL_EPENA | DEPCTL_CNAK;
}

static void ep_out_arm(unsigned ep)
{
    OTG_DOEPTSIZ(ep) = DEPTSIZ_PKTCNT(1) | BULK_SIZE;
    OTG_DOEPCTL(ep) |= DEPCTL_EPENA | DEPCTL_CNAK;
}

static void usb_fail(void);

/* Waits until (GRSTCTL & mask) is set (want_set) or clear. Bounded; on timeout the core is
 * considered failed and the device disconnects (usb_fail). */
static bool wait_grstctl(uint32_t mask, bool want_set)
{
    uint32_t t0 = time_us();
    while (((OTG_GRSTCTL & mask) != 0u) != want_set) {
        if (time_us() - t0 > CORE_WAIT_US) {
            usb_fail();
            return false;
        }
    }
    return true;
}

/* fifo: GRSTCTL.TXFNUM value, 0..3 for one IN endpoint FIFO or 0x10 for all of them. */
static bool flush_tx_fifo(uint32_t fifo)
{
    OTG_GRSTCTL = GRSTCTL_TXFFLSH | (fifo << 6);
    return wait_grstctl(GRSTCTL_TXFFLSH, false);
}

/* ------------------------------------------------------------------ control endpoint */

static void ep0_stall(void)
{
    OTG_DIEPCTL(0) |= DEPCTL_STALL;
    OTG_DOEPCTL(0) |= DEPCTL_STALL;
}

static void ep0_status_in(void) { ep_in_start(0, NULL, 0, EP0_SIZE); }

static void ep0_send_next(void)
{
    uint16_t n = u.ep0_left < EP0_SIZE ? u.ep0_left : EP0_SIZE;
    ep_in_start(0, u.ep0_ptr, n, EP0_SIZE);
    u.ep0_ptr += n;
    u.ep0_left = (uint16_t)(u.ep0_left - n);
}

static void ep0_send(const uint8_t *data, uint16_t len, uint16_t requested)
{
    if (len > requested)
        len = requested;
    u.ep0_ptr = data;
    u.ep0_left = len;
    u.ep0_zlp = len < requested && len % EP0_SIZE == 0 && len > 0;
    ep0_send_next();
}

static uint16_t string_desc(uint8_t index, uint8_t *out)
{
    if (index == 0) {
        static const uint8_t langid[4] = {4, 3, 0x09, 0x04};
        memcpy(out, langid, 4);
        return 4;
    }
    const char *s = index == 3 ? u.serial : (index < 3 ? s_strings[index] : NULL);
    if (!s)
        return 0;
    uint16_t n = 0;
    while (s[n] && n < 31) {
        out[2 + 2 * n] = (uint8_t)s[n];
        out[3 + 2 * n] = 0;
        n++;
    }
    out[0] = (uint8_t)(2 + 2 * n);
    out[1] = 3;
    return out[0];
}

static void configure_endpoints(void)
{
    OTG_DIEPCTL(EP_IN) = DEPCTL_USBAEP | (2u << 18) | ((uint32_t)EP_IN << 22) | DEPCTL_SD0PID | DEPCTL_SNAK | BULK_SIZE;
    OTG_DIEPCTL(EP_NOTIFY) = DEPCTL_USBAEP | (3u << 18) | ((uint32_t)EP_NOTIFY << 22) | DEPCTL_SD0PID | DEPCTL_SNAK | 16u;
    OTG_DOEPCTL(EP_OUT) = DEPCTL_USBAEP | (2u << 18) | DEPCTL_SD0PID | BULK_SIZE;
    ep_out_arm(EP_OUT);
    u.in_busy = false;
}

static void end_session(void)
{
    u.configured = false;
    u.config_value = 0;
    u.in_busy = false;
    u.in_len = 0;
    u.head = u.tail;
    if (u.on_session_end)
        u.on_session_end();
}

/* Hardware timeout: release D+ (soft disconnect), power the transceiver and VBUS comparator down
 * and stop all USB processing until power-on/reset. PA9 is not touched (stays an input). */
static void usb_fail(void)
{
    if (u.failed)
        return;
    u.failed = true;
    OTG_DCTL |= DCTL_SDIS;
    OTG_GCCFG = 0;
    end_session();
}

static void handle_setup(void)
{
    const uint8_t *s = u.setup;
    uint8_t type = s[0], request = s[1];
    uint16_t value = (uint16_t)(s[2] | (s[3] << 8));
    uint16_t length = (uint16_t)(s[6] | (s[7] << 8));
    static uint8_t reply[64];

    u.ep0_out_request = 0;
    if ((type & 0x60) == 0x00) { /* standard */
        switch (request) {
        case 0x06: { /* GET_DESCRIPTOR */
            uint8_t kind = (uint8_t)(value >> 8);
            if (kind == 1)
                ep0_send(s_device_desc, sizeof s_device_desc, length);
            else if (kind == 2)
                ep0_send(s_config_desc, sizeof s_config_desc, length);
            else if (kind == 3 && string_desc((uint8_t)value, reply))
                ep0_send(reply, reply[0], length);
            else
                ep0_stall(); /* incl. device qualifier: full-speed only */
            return;
        }
        case 0x05: /* SET_ADDRESS: DWC2 takes the address before the status stage */
            OTG_DCFG = (OTG_DCFG & ~DCFG_DAD_MASK) | ((uint32_t)(value & 0x7F) << 4);
            ep0_status_in();
            return;
        case 0x09: /* SET_CONFIGURATION */
            if (value > 1u) {
                ep0_stall();
                return;
            }
            end_session();
            if (value == 1u) {
                u.config_value = 1;
                u.configured = true;
                configure_endpoints();
            }
            ep0_status_in();
            return;
        case 0x08: /* GET_CONFIGURATION */
            reply[0] = u.config_value;
            ep0_send(reply, 1, length);
            return;
        case 0x00: /* GET_STATUS */
            reply[0] = reply[1] = 0;
            ep0_send(reply, 2, length);
            return;
        case 0x0A: /* GET_INTERFACE */
            reply[0] = 0;
            ep0_send(reply, 1, length);
            return;
        case 0x01: /* CLEAR_FEATURE */
        case 0x03: /* SET_FEATURE */
        case 0x0B: /* SET_INTERFACE */
            ep0_status_in();
            return;
        }
    } else if ((type & 0x60) == 0x20) { /* class (CDC) */
        switch (request) {
        case 0x20: /* SET_LINE_CODING: data stage follows */
            u.ep0_out_request = request;
            return;
        case 0x21: /* GET_LINE_CODING */
            ep0_send(u.line_coding, sizeof u.line_coding, length);
            return;
        case 0x22: /* SET_CONTROL_LINE_STATE */
        case 0x23: /* SEND_BREAK */
            ep0_status_in();
            return;
        }
    }
    ep0_stall();
}

static void ep0_in_done(void)
{
    if (u.ep0_left)
        ep0_send_next();
    else if (u.ep0_zlp) {
        u.ep0_zlp = false;
        ep0_status_in();
    }
}

/* ------------------------------------------------------------------ bus events */

static void bus_reset(void)
{
    end_session(); /* stop CAN/LIN before waiting for the USB FIFOs */
    for (unsigned ep = 0; ep < 4; ep++) {
        OTG_DIEPCTL(ep) = (ep ? 0 : OTG_DIEPCTL(0)) | DEPCTL_SNAK;
        OTG_DOEPCTL(ep) |= DEPCTL_SNAK;
        OTG_DIEPINT(ep) = 0xFFu;
        OTG_DOEPINT(ep) = 0xFFu;
    }
    if (!flush_tx_fifo(0x10u)) /* all IN FIFOs */
        return;
    OTG_GRSTCTL = GRSTCTL_RXFFLSH;
    if (!wait_grstctl(GRSTCTL_RXFFLSH, false))
        return;
    OTG_GRXFSIZ = RX_FIFO_WORDS;
    OTG_DIEPTXF0 = (EP0_TX_WORDS << 16) | RX_FIFO_WORDS;
    OTG_DIEPTXF(1) = (EP1_TX_WORDS << 16) | (RX_FIFO_WORDS + EP0_TX_WORDS);
    OTG_DIEPTXF(2) = (EP2_TX_WORDS << 16) | (RX_FIFO_WORDS + EP0_TX_WORDS + EP1_TX_WORDS);
    OTG_DIEPTXF(3) = (EP3_TX_WORDS << 16) | (RX_FIFO_WORDS + EP0_TX_WORDS + EP1_TX_WORDS + EP2_TX_WORDS);
    OTG_DCFG &= ~DCFG_DAD_MASK;
    OTG_DIEPMSK = DEPINT_XFRC;
    OTG_DOEPMSK = 0;
    OTG_DAINTMSK = 0x000F000Fu;
    u.ep0_out_request = 0;
    u.ep0_left = 0;
    u.ep0_zlp = false;
    ep0_out_arm();
}

static void handle_rx_fifo(void)
{
    uint32_t status = OTG_GRXSTSP;
    unsigned ep = status & 0xFu;
    uint32_t count = (status >> 4) & 0x7FFu;
    unsigned kind = (status >> 17) & 0xFu;

    switch (kind) {
    case 6: /* SETUP data */
        /* Stale EP0 IN data from an aborted control transfer: flush the EP0 TX FIFO only (TXFNUM 0).
         * Flushing all FIFOs would also drop a bulk IN transfer in progress on EP2, whose completion
         * would then never arrive and leave u.in_busy set. */
        if (OTG_DIEPTSIZ(0) & DEPTSIZ_PKTCNT(3))
            if (!flush_tx_fifo(0u))
                return;
        u.ep0_left = 0;
        u.ep0_zlp = false;
        fifo_read(u.setup, count < 8 ? count : 8);
        if (count > 8)
            fifo_read(NULL, count - 8);
        break;
    case 4: /* SETUP complete */
        handle_setup();
        ep0_out_arm();
        break;
    case 2: /* OUT data */
        if (ep == 0) {
            uint32_t n = count < sizeof u.ep0_buf ? count : sizeof u.ep0_buf;
            fifo_read(u.ep0_buf, n);
            fifo_read(NULL, count - n);
            if (u.ep0_out_request == 0x20) {
                memcpy(u.line_coding, u.ep0_buf, n < 7 ? n : 7);
                u.ep0_out_request = 0;
                ep0_status_in();
            }
        } else if (ep == EP_OUT && count) {
            uint8_t buf[BULK_SIZE];
            uint32_t n = count < sizeof buf ? count : sizeof buf;
            fifo_read(buf, n);
            fifo_read(NULL, count - n);
            if (u.configured && u.on_rx)
                u.on_rx(buf, n);
        } else {
            fifo_read(NULL, count);
        }
        break;
    case 3: /* OUT transfer complete */
        if (ep == 0)
            ep0_out_arm();
        else if (ep == EP_OUT && u.configured)
            ep_out_arm(EP_OUT);
        break;
    default:
        break;
    }
}

static uint32_t ring_used(void) { return u.head - u.tail; }

static void start_in_transfer(void)
{
    uint32_t len = ring_used();
    if (!u.configured || u.in_busy || len == 0)
        return;
    if (len > MAX_IN_TRANSFER)
        len = MAX_IN_TRANSFER;
    if (len % BULK_SIZE == 0)
        len--; /* keep every transfer short-terminated: no ZLP bookkeeping */
    for (uint32_t i = 0; i < len; i++)
        u.chunk[i] = u.ring[(u.tail + i) & (TX_RING_SIZE - 1)];
    ep_in_start(EP_IN, u.chunk, len, BULK_SIZE);
    u.in_len = len;
    u.in_busy = true;
}

/* ------------------------------------------------------------------ API */

void usb_cdc_init(const char *serial, usb_rx_cb_t on_rx, usb_session_end_cb_t on_session_end)
{
    static const uint8_t default_coding[7] = {0x00, 0xC2, 0x01, 0x00, 0, 0, 8}; /* 115200 8N1, cosmetic */
    memcpy(u.line_coding, default_coding, sizeof default_coding);
    u.serial = serial;
    u.on_rx = on_rx;
    u.on_session_end = on_session_end;

    /* VBUS sensing on PA9 (pin 42): B-device VBUS comparator (RM0008 OTG_FS_GCCFG.VBUSBSEN, bit 19).
     * PA9 stays a plain input and is never driven or pulled. The core requires a valid B-session.
     * A floating or unrouted PA9 is not a valid hardware configuration and there is no bypass;
     * see docs/hardware/first-bringup.md. */
    RCC_APB2ENR |= RCC_APB2ENR_IOPA;
    gpio_config(BOARD_VBUS_PORT, BOARD_VBUS_PIN, GPIO_IN_FLOAT);

    RCC_AHBENR |= RCC_AHBENR_OTGFS;
    delay_us(10);
    OTG_DCTL |= DCTL_SDIS; /* no D+ pull-up until the core is fully set up */
    if (!wait_grstctl(GRSTCTL_AHBIDL, true))
        return;
    OTG_GRSTCTL = GRSTCTL_CSRST;
    if (!wait_grstctl(GRSTCTL_CSRST, false))
        return;
    OTG_DCTL |= DCTL_SDIS; /* the core reset restores the default; keep D+ released */
    delay_us(10);
    OTG_GUSBCFG = GUSBCFG_FDMOD | GUSBCFG_PHYSEL | GUSBCFG_TRDT(9);
    delay_us(25000); /* forced device mode takes effect after 25 ms */
    OTG_GCCFG = GCCFG_PWRDWN | GCCFG_VBUSBSEN;
    OTG_PCGCCTL = 0;
    OTG_DCFG = (OTG_DCFG & ~3u) | DCFG_DSPD_FS;
    OTG_GINTSTS = 0xFFFFFFFFu;
    OTG_GINTMSK = GINTSTS_OTGINT | GINTSTS_RXFLVL | GINTSTS_USBSUSP | GINTSTS_USBRST | GINTSTS_ENUMDNE |
                  GINTSTS_IEPINT | GINTSTS_WKUPINT;
    OTG_GAHBCFG = 0; /* polled: no interrupt line */
    OTG_DCTL &= ~DCTL_SDIS; /* D+ pull-up on */
}

void usb_cdc_poll(void)
{
    if (u.failed)
        return;
    uint32_t status = OTG_GINTSTS;

    if (status & GINTSTS_OTGINT) {
        uint32_t otg = OTG_GOTGINT;
        OTG_GOTGINT = otg; /* write-1-to-clear */
        if (otg & GOTGINT_SEDET)
            end_session();
    }
    /* Reject stale endpoint work when VBUS has dropped, even if a session-end event was missed. */
    if (!(OTG_GOTGCTL & GOTGCTL_BSVLD)) {
        if (u.configured)
            end_session();
        return;
    }
    if (status & GINTSTS_USBRST) {
        OTG_GINTSTS = GINTSTS_USBRST;
        bus_reset();
        if (u.failed)
            return;
    }
    if (status & GINTSTS_ENUMDNE) {
        OTG_GINTSTS = GINTSTS_ENUMDNE;
        OTG_DIEPCTL(0) &= ~3u; /* EP0 max packet 64 */
        OTG_DCTL |= DCTL_CGINAK;
    }
    for (int guard = 0; !u.failed && (OTG_GINTSTS & GINTSTS_RXFLVL) && guard < 16; guard++)
        handle_rx_fifo();
    if (u.failed)
        return;

    if (OTG_DIEPINT(0) & DEPINT_XFRC) {
        OTG_DIEPINT(0) = DEPINT_XFRC;
        ep0_in_done();
    }
    if (OTG_DIEPINT(EP_IN) & DEPINT_XFRC) {
        OTG_DIEPINT(EP_IN) = DEPINT_XFRC;
        u.tail += u.in_len;
        u.in_len = 0;
        u.in_busy = false;
    }
    if (status & (GINTSTS_USBSUSP | GINTSTS_WKUPINT))
        OTG_GINTSTS = status & (GINTSTS_USBSUSP | GINTSTS_WKUPINT);

    start_in_transfer();
}

bool usb_cdc_configured(void) { return u.configured; }

bool usb_cdc_failed(void) { return u.failed; }

size_t usb_cdc_tx_free(void) { return TX_RING_SIZE - ring_used(); }

bool usb_cdc_tx_idle(void) { return !u.in_busy && ring_used() == 0; }

bool usb_cdc_write(const uint8_t *data, size_t len)
{
    if (!u.configured || len > usb_cdc_tx_free())
        return false;
    for (size_t i = 0; i < len; i++)
        u.ring[(u.head + i) & (TX_RING_SIZE - 1)] = data[i];
    u.head += (uint32_t)len;
    return true;
}
