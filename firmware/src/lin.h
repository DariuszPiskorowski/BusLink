/*
 * LIN on USART1 (LIN mode, break detection) + TJA1021.
 * Every frame on the wire, including the headers we send ourselves (the transceiver echoes them),
 * goes through one receive state machine: break -> sync 0x55 -> PID -> response bytes.
 * If a response is published for the received ID, we transmit it (as master or as slave).
 */
#ifndef LIN_H
#define LIN_H

#include <stdbool.h>
#include <stdint.h>

typedef struct {
    uint32_t ts_us; /* end of frame */
    uint8_t id;
    uint8_t status; /* enum bl_lin_status */
    uint8_t len;
    uint8_t data[8];
} lin_event_t;

void lin_init(void);                       /* boot: TXD pin recessive, USART1 off */
int lin_open(uint32_t baud, uint8_t role); /* 0 or BL_NACK_* */
void lin_close(void);
bool lin_is_open(void);
uint8_t lin_role(void);
int lin_send_header(uint8_t id);
int lin_set_response(uint8_t id, const uint8_t *data, uint8_t len, uint8_t checksum_type);
void lin_clear_responses(void); /* forget every published response (USB session ended) */

void lin_poll(void); /* response timeouts */
bool lin_pop_event(lin_event_t *ev);

#endif
