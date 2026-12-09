/* Host-side unit test: the C protocol module must match the shared vectors bit for bit. */
#include <stdio.h>
#include <string.h>

#include "../cobs.h"
#include "../crc16.h"
#include "../proto.h"
#include "vectors.h" /* generated into the build directory */

static int failures, checks;

#define CHECK(cond, ...)                                  \
    do {                                                  \
        checks++;                                         \
        if (!(cond)) {                                    \
            failures++;                                   \
            printf("FAIL %s:%d: ", __FILE__, __LINE__);   \
            printf(__VA_ARGS__);                          \
            printf("\n");                                 \
        }                                                 \
    } while (0)

static void test_crc(void)
{
    for (int i = 0; i < N_CRC16; i++) {
        const vec_t *v = &crc16_vectors[i];
        CHECK(bl_crc16(v->a, v->a_len, BL_CRC16_INIT) == v->crc, "crc %s", v->name);
    }
}

static void test_cobs(void)
{
    uint8_t enc[BL_COBS_MAX_ENCODED(1024)], dec[1024];
    for (int i = 0; i < N_COBS; i++) {
        const vec_t *v = &cobs_vectors[i];
        size_t n = bl_cobs_encode(v->a, v->a_len, enc);
        CHECK(n == v->b_len && memcmp(enc, v->b, n) == 0, "cobs encode %s (len %zu)", v->name, v->a_len);
        int m = bl_cobs_decode(v->b, v->b_len, dec, sizeof dec);
        CHECK(m == (int)v->a_len && memcmp(dec, v->a, v->a_len) == 0, "cobs decode %s", v->name);
    }
    const uint8_t bad_zero[] = {0x03, 0x11, 0x00};
    const uint8_t bad_short[] = {0x05, 0x11, 0x22};
    CHECK(bl_cobs_decode(bad_zero, sizeof bad_zero, dec, sizeof dec) < 0, "zero inside frame");
    CHECK(bl_cobs_decode(bad_short, sizeof bad_short, dec, sizeof dec) < 0, "truncated block");
    const uint8_t ok[] = {0x03, 0x11, 0x22, 0x02, 0x33};
    CHECK(bl_cobs_decode(ok, sizeof ok, dec, 3) < 0, "output overflow");
}

static void test_packets(void)
{
    uint8_t frame[BL_MAX_FRAME];
    for (int i = 0; i < N_PACKETS; i++) {
        const vec_t *v = &packets_vectors[i];
        size_t n = bl_frame_build((uint8_t)v->type, (uint8_t)v->seq, v->a, (uint16_t)v->a_len, frame, sizeof frame);
        CHECK(n == v->b_len && memcmp(frame, v->b, n) == 0, "build %s", v->name);

        bl_decoder_t dec;
        bl_packet_t pkt;
        int got = 0;
        bl_decoder_init(&dec);
        for (size_t k = 0; k < v->b_len; k++)
            got += bl_decoder_feed(&dec, v->b[k], &pkt);
        CHECK(got == 1 && pkt.type == v->type && pkt.seq == v->seq && pkt.len == v->a_len &&
                  memcmp(pkt.payload, v->a, v->a_len) == 0,
              "decode %s", v->name);

        if (got && v->type == BL_CAN_TX) {
            bl_can_frame_t f;
            CHECK(bl_parse_can_tx(&pkt, &f) == 0, "parse_can_tx %s", v->name);
            uint8_t ev[32];
            size_t evn = bl_pack_can_event(ev, 0x12345678u, &f);
            CHECK(evn == 4 + v->a_len && memcmp(ev + 4, v->a, v->a_len) == 0, "can event body %s", v->name);
        }
    }
    CHECK(bl_frame_build(0x01, 0, NULL, BL_MAX_PAYLOAD + 1, frame, sizeof frame) == 0, "oversize payload");
    CHECK(bl_frame_build(0x01, 0, NULL, 0, frame, 4) == 0, "small buffer");
}

static void test_stream(void)
{
    /* noise, then every packet back to back, a corrupted copy, and a runaway frame */
    static uint8_t stream[8192];
    size_t n = 0;
    const uint8_t noise[] = {0x13, 0x37, 0x00, 0x00};
    memcpy(stream + n, noise, sizeof noise), n += sizeof noise;
    for (int i = 0; i < N_PACKETS; i++)
        memcpy(stream + n, packets_vectors[i].b, packets_vectors[i].b_len), n += packets_vectors[i].b_len;
    size_t bad_at = n;
    memcpy(stream + n, packets_vectors[1].b, packets_vectors[1].b_len), n += packets_vectors[1].b_len;
    stream[bad_at + 3] ^= 0x40; /* flips a byte of payload; COBS stays valid, CRC must catch it */
    for (int i = 0; i < 600; i++)
        stream[n++] = 0x55;
    stream[n++] = 0x00;
    memcpy(stream + n, packets_vectors[0].b, packets_vectors[0].b_len), n += packets_vectors[0].b_len;

    bl_decoder_t dec;
    bl_packet_t pkt;
    int got = 0;
    bl_decoder_init(&dec);
    for (size_t k = 0; k < n; k++)
        got += bl_decoder_feed(&dec, stream[k], &pkt);
    CHECK(got == N_PACKETS + 1, "stream packets %d != %d", got, N_PACKETS + 1);
    CHECK(dec.errors == 3, "stream errors %lu != 3 (noise, crc, runaway)", (unsigned long)dec.errors);
}

static void test_stream_session_reset(void)
{
    uint8_t frame[BL_MAX_FRAME];
    size_t n = bl_frame_build(BL_GET_INFO, 17, NULL, 0, frame, sizeof frame);
    bl_decoder_t dec;
    bl_packet_t pkt;
    bl_decoder_init(&dec);
    CHECK(n > 2, "GET_INFO frame for session test");
    if (n <= 2)
        return;

    for (size_t i = 0; i < n - 1; i++)
        CHECK(!bl_decoder_feed(&dec, frame[i], &pkt), "unterminated frame dispatched");
    bl_decoder_init(&dec); /* same reset the firmware uses between USB sessions */
    CHECK(!bl_decoder_feed(&dec, frame[n - 1], &pkt), "old frame survived a session reset");

    int got = 0;
    for (size_t i = 0; i < n; i++)
        got += bl_decoder_feed(&dec, frame[i], &pkt);
    CHECK(got == 1 && pkt.type == BL_GET_INFO && pkt.seq == 17, "new session did not decode independently");
}

static void test_can_tx_validation(void)
{
    uint8_t p[16] = {0};
    bl_packet_t pkt = {BL_CAN_TX, 0, 0, p};
    bl_can_frame_t f;

    bl_put_u32(p, 0x800); p[4] = 0; p[5] = 0; pkt.len = 6;
    CHECK(bl_parse_can_tx(&pkt, &f) == BL_NACK_BAD_PARAM, "std id > 0x7FF");
    p[4] = BL_CAN_FLAG_EXT;
    CHECK(bl_parse_can_tx(&pkt, &f) == 0, "ext id 0x800");
    bl_put_u32(p, 0x123); p[4] = 0; p[5] = 9;
    CHECK(bl_parse_can_tx(&pkt, &f) == BL_NACK_BAD_PARAM, "dlc 9");
    p[5] = 2; pkt.len = 7;
    CHECK(bl_parse_can_tx(&pkt, &f) == BL_NACK_BAD_LENGTH, "dlc/len mismatch");
    p[4] = BL_CAN_FLAG_RTR; p[5] = 8; pkt.len = 6;
    CHECK(bl_parse_can_tx(&pkt, &f) == 0 && f.dlc == 8, "rtr dlc 8 without data");
    pkt.len = 5;
    CHECK(bl_parse_can_tx(&pkt, &f) == BL_NACK_BAD_LENGTH, "short");
}

static void test_lin(void)
{
    const uint8_t data[] = {0x4A, 0x55, 0x93, 0xE5};
    CHECK(bl_lin_checksum(data, 4, -1) == 0xE6, "classic checksum");
    CHECK(bl_lin_pid(0x00) == 0x80 && bl_lin_pid(0x3C) == 0x3C && bl_lin_pid(0x3D) == 0x7D &&
              bl_lin_pid(0x10) == 0x50 && bl_lin_pid(0x21) == 0x61,
          "protected ids");
}

int main(void)
{
    test_crc();
    test_cobs();
    test_packets();
    test_stream();
    test_stream_session_reset();
    test_can_tx_validation();
    test_lin();
    printf("%d checks, %d failures\n", checks, failures);
    return failures != 0;
}
