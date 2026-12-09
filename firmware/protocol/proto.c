#include "proto.h"

#include <string.h>

#include "crc16.h"

size_t bl_frame_build(uint8_t type, uint8_t seq, const uint8_t *payload, uint16_t len,
                      uint8_t *out, size_t cap)
{
    uint8_t raw[BL_MAX_PACKET];

    if (len > BL_MAX_PAYLOAD || cap < BL_COBS_MAX_ENCODED(BL_HEADER_SIZE + len + BL_CRC_SIZE) + 1u)
        return 0;
    raw[0] = type;
    raw[1] = seq;
    bl_put_u16(&raw[2], len);
    if (len)
        memcpy(&raw[BL_HEADER_SIZE], payload, len);
    bl_put_u16(&raw[BL_HEADER_SIZE + len], bl_crc16(raw, BL_HEADER_SIZE + len, BL_CRC16_INIT));

    size_t n = bl_cobs_encode(raw, BL_HEADER_SIZE + len + BL_CRC_SIZE, out);
    out[n++] = 0x00;
    return n;
}

bool bl_packet_parse(const uint8_t *raw, size_t len, bl_packet_t *pkt)
{
    if (len < BL_HEADER_SIZE + BL_CRC_SIZE)
        return false;
    uint16_t plen = bl_get_u16(&raw[2]);
    if (plen > BL_MAX_PAYLOAD || len != (size_t)BL_HEADER_SIZE + plen + BL_CRC_SIZE)
        return false;
    if (bl_get_u16(&raw[BL_HEADER_SIZE + plen]) != bl_crc16(raw, BL_HEADER_SIZE + plen, BL_CRC16_INIT))
        return false;
    pkt->type = raw[0];
    pkt->seq = raw[1];
    pkt->len = plen;
    pkt->payload = &raw[BL_HEADER_SIZE];
    return true;
}

void bl_decoder_init(bl_decoder_t *dec)
{
    memset(dec, 0, sizeof(*dec));
}

bool bl_decoder_feed(bl_decoder_t *dec, uint8_t byte, bl_packet_t *pkt)
{
    if (byte != 0x00) {
        if (dec->len < sizeof(dec->buf)) {
            dec->buf[dec->len++] = byte;
        } else if (!dec->overflow) { /* runaway frame: drop until the next delimiter */
            dec->overflow = true;
            dec->errors++;
        }
        return false;
    }

    size_t n = dec->len;
    bool overflow = dec->overflow;
    dec->len = 0;
    dec->overflow = false;
    if (n == 0 || overflow)
        return false;

    int raw_len = bl_cobs_decode(dec->buf, n, dec->buf, sizeof(dec->buf)); /* in place */
    if (raw_len < 0 || !bl_packet_parse(dec->buf, (size_t)raw_len, pkt)) {
        dec->errors++;
        return false;
    }
    return true;
}

int bl_parse_can_tx(const bl_packet_t *pkt, bl_can_frame_t *frame)
{
    if (pkt->len < 6)
        return BL_NACK_BAD_LENGTH;
    const uint8_t *p = pkt->payload;
    frame->id = bl_get_u32(p);
    frame->flags = p[4];
    frame->dlc = p[5];
    bool ext = frame->flags & BL_CAN_FLAG_EXT;
    bool rtr = frame->flags & BL_CAN_FLAG_RTR;
    if (frame->id > (ext ? 0x1FFFFFFFu : 0x7FFu) || frame->dlc > 8 || (frame->flags & ~0x03u))
        return BL_NACK_BAD_PARAM;
    size_t data_len = rtr ? 0 : frame->dlc;
    if (pkt->len != 6 + data_len)
        return BL_NACK_BAD_LENGTH;
    memset(frame->data, 0, sizeof(frame->data));
    memcpy(frame->data, p + 6, data_len);
    return 0;
}

size_t bl_pack_can_event(uint8_t *out, uint32_t ts_us, const bl_can_frame_t *frame)
{
    size_t data_len = (frame->flags & BL_CAN_FLAG_RTR) ? 0 : frame->dlc;
    bl_put_u32(out, ts_us);
    bl_put_u32(out + 4, frame->id);
    out[8] = frame->flags;
    out[9] = frame->dlc;
    memcpy(out + 10, frame->data, data_len);
    return 10 + data_len;
}

size_t bl_pack_can_status(uint8_t *out, uint32_t ts_us, uint8_t state, uint8_t tec, uint8_t rec, uint8_t lec)
{
    bl_put_u32(out, ts_us);
    out[4] = state;
    out[5] = tec;
    out[6] = rec;
    out[7] = lec;
    return 8;
}

size_t bl_pack_lin_rx(uint8_t *out, uint32_t ts_us, uint8_t id, uint8_t status, const uint8_t *data, uint8_t len)
{
    bl_put_u32(out, ts_us);
    out[4] = id;
    out[5] = status;
    out[6] = len;
    memcpy(out + 7, data, len);
    return 7u + len;
}

uint8_t bl_lin_pid(uint8_t id)
{
    id &= 0x3F;
    uint8_t b = id;
    uint8_t p0 = (b ^ (b >> 1) ^ (b >> 2) ^ (b >> 4)) & 1u;
    uint8_t p1 = (~((b >> 1) ^ (b >> 3) ^ (b >> 4) ^ (b >> 5))) & 1u;
    return (uint8_t)(id | (p0 << 6) | (p1 << 7));
}

uint8_t bl_lin_checksum(const uint8_t *data, size_t len, int pid)
{
    uint16_t sum = pid >= 0 ? (uint8_t)pid : 0;
    for (size_t i = 0; i < len; i++) {
        sum += data[i];
        if (sum > 0xFF)
            sum -= 0xFF;
    }
    return (uint8_t)~sum;
}

int bl_check_command_length(uint8_t type, uint16_t len)
{
    int expected;
    switch (type) {
    case BL_CAN_OPEN:
    case BL_LIN_OPEN:
        expected = 5;
        break;
    case BL_CAN_FILTER:
        expected = 10;
        break;
    case BL_LIN_HEADER:
        expected = 1;
        break;
    case BL_CAN_CLOSE:
    case BL_LIN_CLOSE:
    case BL_ENTER_BOOTLOADER:
        expected = 0;
        break;
    default:
        return 0;
    }
    return len == expected ? 0 : BL_NACK_BAD_LENGTH;
}
