/* USB full-speed CDC-ACM device on the OTG_FS core. Polled from the main loop. */
#ifndef USB_CDC_H
#define USB_CDC_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

typedef void (*usb_rx_cb_t)(const uint8_t *data, size_t len);
/* Called when a USB session ends: bus reset, SET_CONFIGURATION, session end (VBUS lost) or core
 * failure - not on suspend. */
typedef void (*usb_session_end_cb_t)(void);

void usb_cdc_init(const char *serial, usb_rx_cb_t on_rx, usb_session_end_cb_t on_session_end);
void usb_cdc_poll(void);
bool usb_cdc_configured(void);
/* True after a core timeout: the device has disconnected and stays inactive until reset. */
bool usb_cdc_failed(void);

/* Queues bytes for the host. All or nothing: returns false (nothing queued) if it does not fit. */
bool usb_cdc_write(const uint8_t *data, size_t len);
size_t usb_cdc_tx_free(void);
bool usb_cdc_tx_idle(void);

#endif
