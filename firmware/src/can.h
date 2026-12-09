/* bxCAN1 driver: classic CAN 2.0B, hardware filters, interrupt RX/TX-complete, software TX queue. */
#ifndef CAN_H
#define CAN_H

#include <stdbool.h>
#include <stdint.h>

#include "proto.h"

typedef struct {
    uint32_t ts_us;
    bool tx; /* true: our frame went out (CAN_TX_DONE) */
    bl_can_frame_t frame;
} can_event_t;

typedef struct {
    uint8_t state; /* enum bl_can_state */
    uint8_t tec, rec, lec;
} can_status_t;

/* Returns 0 or a BL_NACK_* code. */
int can_open(uint32_t bitrate, uint8_t mode);
void can_close(void);
bool can_is_open(void);
uint8_t can_mode(void);

/* Queues a frame. Returns 0 or BL_NACK_TX_FULL. */
int can_send(const bl_can_frame_t *frame);
/* Filter bank 0..13; index BL_FILTER_CLEAR_ALL clears every filter (= accept all). */
int can_set_filter(uint8_t index, uint32_t id, uint32_t mask, bool extended);

/* Main-loop side. */
void can_poll(void);
bool can_pop_event(can_event_t *ev);
can_status_t can_status(void);
uint32_t can_take_error_count(void);  /* bus errors seen since the last call */
uint32_t can_take_overrun_count(void);

#endif
