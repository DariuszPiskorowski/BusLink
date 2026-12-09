/* USB full-speed CDC-ACM device on the OTG_FS core. Polled from the main loop. */
#ifndef USB_CDC_H
#define USB_CDC_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

typedef void (*usb_rx_cb_t)(const uint8_t *data, size_t len);

void usb_cdc_init(const char *serial, usb_rx_cb_t on_rx);
void usb_cdc_poll(void);
bool usb_cdc_configured(void);

/* Queues bytes for the host. All or nothing: returns false (nothing queued) if it does not fit. */
bool usb_cdc_write(const uint8_t *data, size_t len);
size_t usb_cdc_tx_free(void);
bool usb_cdc_tx_idle(void);

#endif
