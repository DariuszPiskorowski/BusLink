/*
 * BusLink wire protocol v1 - device side.
 * Spec: docs/protocol.md. Packet: type u8 | seq u8 | len u16 LE | payload | crc16 LE,
 * COBS-encoded and terminated with 0x00. No dynamic memory; safe to use from one context.
 */
#ifndef BL_PROTO_H
#define BL_PROTO_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "cobs.h"

#define BL_PROTOCOL_VERSION 1u
#define BL_MAX_PAYLOAD 256u
#define BL_HEADER_SIZE 4u
#define BL_CRC_SIZE 2u
#define BL_MAX_PACKET (BL_HEADER_SIZE + BL_MAX_PAYLOAD + BL_CRC_SIZE)
/* Encoded packet plus the 0x00 delimiter. */
#define BL_MAX_FRAME (BL_COBS_MAX_ENCODED(BL_MAX_PACKET) + 1u)

enum bl_msg_type {
    /* host -> device */
    BL_GET_INFO = 0x01,
    BL_CAN_OPEN = 0x02,
    BL_CAN_CLOSE = 0x03,
    BL_CAN_TX = 0x04,
    BL_CAN_FILTER = 0x05,
    BL_LIN_OPEN = 0x06,
    BL_LIN_CLOSE = 0x07,
    BL_LIN_HEADER = 0x08,
    BL_LIN_RESPONSE = 0x09,
    BL_GET_STATS = 0x0A,
    BL_RESET_STATS = 0x0B,
    BL_ENTER_BOOTLOADER = 0x0C,
    /* device -> host: replies (echo the command seq) */
    BL_ACK = 0x80,
    BL_NACK = 0x81,
    BL_INFO = 0x82,
    /* device -> host: events (seq = event counter) */
    BL_CAN_RX = 0x83,
    BL_CAN_TX_DONE = 0x84,
    BL_CAN_STATUS = 0x85,
    BL_LIN_RX = 0x86,
    /* reply */
    BL_STATS = 0x87,
};

enum bl_nack_code {
    BL_NACK_UNKNOWN_COMMAND = 1,
    BL_NACK_BAD_LENGTH = 2,
    BL_NACK_BAD_PARAM = 3,
    BL_NACK_NOT_OPEN = 4,
    BL_NACK_TX_FULL = 5,
    BL_NACK_NOT_SUPPORTED = 6,
    BL_NACK_BUSY = 7,
};

enum bl_can_mode { BL_CAN_NORMAL = 0, BL_CAN_LISTEN_ONLY = 1, BL_CAN_LOOPBACK = 2, BL_CAN_SILENT_LOOPBACK = 3 };
enum bl_can_state { BL_ERROR_ACTIVE = 0, BL_ERROR_WARNING = 1, BL_ERROR_PASSIVE = 2, BL_BUS_OFF = 3 };
enum bl_lin_role { BL_LIN_MASTER = 0, BL_LIN_SLAVE = 1 };
enum bl_lin_checksum { BL_LIN_CLASSIC = 0, BL_LIN_ENHANCED = 1 };
enum bl_lin_status { BL_LIN_OK = 0, BL_LIN_NO_RESPONSE = 1, BL_LIN_CHECKSUM_ERROR = 2, BL_LIN_FRAMING_ERROR = 3 };

#define BL_CAP_CAN (1u << 0)
#define BL_CAP_LIN (1u << 1)
#define BL_CAP_SLCAN (1u << 2)
#define BL_CAP_HW_TIMESTAMP (1u << 3)

#define BL_CAN_FLAG_EXT 0x01u
#define BL_CAN_FLAG_RTR 0x02u
#define BL_FILTER_CLEAR_ALL 0xFFu

typedef struct {
    uint8_t type;
    uint8_t seq;
    uint16_t len;
    const uint8_t *payload; /* points into the decoder buffer; valid until the next feed */
} bl_packet_t;

typedef struct {
    uint32_t id;
    uint8_t flags; /* BL_CAN_FLAG_* */
    uint8_t dlc;   /* 0..8 */
    uint8_t data[8];
} bl_can_frame_t;

/* ---------------------------------------------------------------- framing */

/* Builds a complete wire frame (COBS + delimiter). Returns its length, or 0 if
 * len > BL_MAX_PAYLOAD or cap is too small. cap >= BL_MAX_FRAME always suffices. */
size_t bl_frame_build(uint8_t type, uint8_t seq, const uint8_t *payload, uint16_t len,
                      uint8_t *out, size_t cap);

/* Parses a decoded (un-stuffed) packet. Returns false on bad size or CRC. */
bool bl_packet_parse(const uint8_t *raw, size_t len, bl_packet_t *pkt);

typedef struct {
    uint8_t buf[BL_MAX_FRAME];
    size_t len;
    bool overflow;
    uint32_t errors; /* dropped frames: bad COBS, size, CRC, or runaway */
} bl_decoder_t;

void bl_decoder_init(bl_decoder_t *dec);

/* Feeds one received byte. Returns true when a valid packet is in *pkt. */
bool bl_decoder_feed(bl_decoder_t *dec, uint8_t byte, bl_packet_t *pkt);

/* ---------------------------------------------------------------- payloads */

static inline void bl_put_u16(uint8_t *p, uint16_t v) { p[0] = (uint8_t)v; p[1] = (uint8_t)(v >> 8); }
static inline void bl_put_u32(uint8_t *p, uint32_t v)
{
    p[0] = (uint8_t)v; p[1] = (uint8_t)(v >> 8); p[2] = (uint8_t)(v >> 16); p[3] = (uint8_t)(v >> 24);
}
static inline uint16_t bl_get_u16(const uint8_t *p) { return (uint16_t)(p[0] | (p[1] << 8)); }
static inline uint32_t bl_get_u32(const uint8_t *p)
{
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

/* Payload length check for commands with a fixed payload size (docs/protocol.md section 3).
 * Returns 0, or BL_NACK_BAD_LENGTH when `type` has a fixed size and `len` differs. Variable-length
 * commands (CAN_TX, LIN_RESPONSE) and unknown types return 0 and are checked elsewhere. */
int bl_check_command_length(uint8_t type, uint16_t len);

/* CAN_TX payload -> frame. Returns 0 or a BL_NACK_* code. */
int bl_parse_can_tx(const bl_packet_t *pkt, bl_can_frame_t *frame);

/* CAN_RX / CAN_TX_DONE payload: ts u32 | id u32 | flags | dlc | data. Returns length (max 18). */
size_t bl_pack_can_event(uint8_t *out, uint32_t ts_us, const bl_can_frame_t *frame);

/* CAN_STATUS payload: ts u32 | state | tec | rec | lec. Returns 8. */
size_t bl_pack_can_status(uint8_t *out, uint32_t ts_us, uint8_t state, uint8_t tec, uint8_t rec, uint8_t lec);

/* LIN_RX payload: ts u32 | id | status | len | data. Returns length. */
size_t bl_pack_lin_rx(uint8_t *out, uint32_t ts_us, uint8_t id, uint8_t status, const uint8_t *data, uint8_t len);

/* LIN helpers (ISO 17987): protected identifier and checksum. */
uint8_t bl_lin_pid(uint8_t id);
uint8_t bl_lin_checksum(const uint8_t *data, size_t len, int pid); /* pid < 0: classic */

#endif
