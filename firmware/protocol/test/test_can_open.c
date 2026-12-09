/*
 * Native regression tests for the production CAN_OPEN parameter gating (firmware/src/can_timing.c)
 * and the fixed-length command check used by the firmware dispatcher (bl_check_command_length).
 * No register access: these are the exact functions can_open() and dispatch() call before any MMIO.
 */
#include <stdint.h>
#include <stdio.h>

#include "../proto.h"
#include "../../src/can_timing.h"

#define PCLK1 36000000u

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

static const uint32_t documented[] = {10000u, 20000u, 50000u, 83333u, 100000u,
                                      125000u, 250000u, 500000u, 800000u, 1000000u};

typedef struct {
    uint32_t brp, ts1, ts2, sjw;
    int silm, lbkm;
} btr_t;

static btr_t decode(uint32_t btr)
{
    btr_t b = {(btr & 0x3FFu) + 1u, ((btr >> 16) & 0xFu) + 1u, ((btr >> 20) & 0x7u) + 1u,
               ((btr >> 24) & 0x3u) + 1u, (btr >> 31) & 1u, (btr >> 30) & 1u};
    return b;
}

static void test_documented_rates_and_modes(void)
{
    for (unsigned i = 0; i < sizeof documented / sizeof documented[0]; i++) {
        uint32_t rate = documented[i];
        for (uint8_t mode = BL_CAN_NORMAL; mode <= BL_CAN_SILENT_LOOPBACK; mode++) {
            uint32_t btr = 0xDEADBEEFu;
            int rc = can_timing_check_open(PCLK1, rate, mode, &btr);
            CHECK(rc == 0, "rate %u mode %u rejected (%d)", (unsigned)rate, mode, rc);
            if (rc)
                continue;
            btr_t b = decode(btr);
            /* bxCAN bounds (RM0008): reserved bits clear, BRP 1..1024, TS1 1..16, TS2 1..8, SJW 1..4 */
            CHECK((btr & 0x3C80FC00u) == 0, "rate %u: reserved BTR bits set: %08x", (unsigned)rate, (unsigned)btr);
            CHECK(b.brp >= 1 && b.brp <= 1024 && b.ts1 >= 1 && b.ts1 <= 16 && b.ts2 >= 1 && b.ts2 <= 8 &&
                      b.sjw >= 1 && b.sjw <= b.ts2,
                  "rate %u: BTR fields out of bounds", (unsigned)rate);
            uint32_t tq = 1u + b.ts1 + b.ts2;
            double actual = (double)PCLK1 / ((double)b.brp * tq);
            if (rate == 83333u)
                CHECK(actual > 83333.0 && actual < 83334.0, "83333 approximation gives %f", actual);
            else
                CHECK(PCLK1 % (b.brp * tq) == 0 && PCLK1 / (b.brp * tq) == rate,
                      "rate %u: timing gives %f bit/s", (unsigned)rate, actual);
            double sample = (1.0 + b.ts1) / tq;
            CHECK(sample >= 0.75 && sample <= 0.90, "rate %u: sample point %f", (unsigned)rate, sample);
            CHECK(b.silm == (mode == BL_CAN_LISTEN_ONLY || mode == BL_CAN_SILENT_LOOPBACK),
                  "rate %u mode %u: SILM wrong", (unsigned)rate, mode);
            CHECK(b.lbkm == (mode == BL_CAN_LOOPBACK || mode == BL_CAN_SILENT_LOOPBACK),
                  "rate %u mode %u: LBKM wrong", (unsigned)rate, mode);
        }
    }
    /* The known-good encodings used since the first firmware build stay unchanged. */
    uint32_t btr;
    CHECK(can_timing_check_open(PCLK1, 500000u, BL_CAN_NORMAL, &btr) == 0 && btr == 0x001E0003u,
          "500k BTR %08x", (unsigned)btr);
    CHECK(can_timing_check_open(PCLK1, 83333u, BL_CAN_NORMAL, &btr) == 0 && btr == 0x001E0017u,
          "83.3k BTR %08x", (unsigned)btr);
}

static void expect_bad_param(uint32_t rate, uint8_t mode, const char *why)
{
    uint32_t btr = 0x12345678u;
    int rc = can_timing_check_open(PCLK1, rate, mode, &btr);
    CHECK(rc == BL_NACK_BAD_PARAM, "%s: rate %u mode %u -> %d", why, (unsigned)rate, mode, rc);
    CHECK(btr == 0x12345678u, "%s: BTR written on rejection", why);
}

static void test_rejections(void)
{
    expect_bad_param(0u, BL_CAN_NORMAL, "zero bitrate");
    /* bitrate * tq overflowing to exactly 0 (old code: division by zero) */
    expect_bad_param(0x80000000u, BL_CAN_NORMAL, "2^31 (x16 == 0 mod 2^32)");
    expect_bad_param(0x40000000u, BL_CAN_NORMAL, "2^30");
    expect_bad_param(0x20000000u, BL_CAN_NORMAL, "2^29 (x8 == 0 mod 2^32)");
    expect_bad_param(0xFFFFFFFFu, BL_CAN_NORMAL, "UINT32_MAX");
    /* high alias: 16 * (2^28 + 2250) == 36000 (mod 2^32), divides 36 MHz with prescaler 1000 */
    expect_bad_param(0x10000000u + 2250u, BL_CAN_NORMAL, "modular alias of 2250 bit/s");
    /* alias with tq 9: 9 * 477218589 == 36000027 - 2^32*k? brute-force any alias the old code accepted */
    unsigned aliases = 0;
    for (uint32_t tq = 8; tq <= 18; tq++)
        for (uint32_t k = 1; k < tq; k++) {
            uint64_t wrap = (uint64_t)k << 32;
            for (uint32_t d = 1000; d <= 40000; d++) {
                if ((wrap + d) % tq)
                    continue;
                uint64_t rate64 = (wrap + d) / tq;
                if (rate64 > 0xFFFFFFFFu || PCLK1 % d || PCLK1 / d > 1024)
                    continue;
                aliases++;
                expect_bad_param((uint32_t)rate64, BL_CAN_NORMAL, "brute-force modular alias");
            }
        }
    CHECK(aliases > 0, "alias search found no case");
    /* exact divisors of 36 MHz that the protocol does not list */
    expect_bad_param(2000000u, BL_CAN_NORMAL, "2 Mbit/s exceeds classic bxCAN");
    expect_bad_param(1500000u, BL_CAN_NORMAL, "above 1 Mbit/s");
    expect_bad_param(40000u, BL_CAN_NORMAL, "unlisted exact rate");
    expect_bad_param(5000u, BL_CAN_NORMAL, "unlisted low rate");
    expect_bad_param(83334u, BL_CAN_NORMAL, "near the 83.3k approximation");
    expect_bad_param(83000u, BL_CAN_NORMAL, "83k (host maps it to 83333)");
    expect_bad_param(1u, BL_CAN_NORMAL, "1 bit/s");
    /* invalid modes, with an otherwise valid rate */
    expect_bad_param(500000u, 4u, "mode 4");
    expect_bad_param(500000u, 0xFFu, "mode 255");
    /* raw timing: unsupported clock or rate never yields a value */
    uint32_t btr;
    CHECK(!can_timing_compute(0u, 500000u, &btr), "zero clock accepted");
    CHECK(!can_timing_compute(PCLK1, 0u, &btr), "zero rate accepted");
    CHECK(!can_timing_compute(48000000u, 83333u, &btr), "83.3k approximation outside 36 MHz");
}

static void test_command_lengths(void)
{
    static const struct {
        uint8_t type;
        uint16_t len;
    } fixed[] = {{BL_CAN_OPEN, 5}, {BL_LIN_OPEN, 5}, {BL_CAN_FILTER, 10}, {BL_LIN_HEADER, 1},
                 {BL_CAN_CLOSE, 0}, {BL_LIN_CLOSE, 0}, {BL_ENTER_BOOTLOADER, 0}};
    for (unsigned i = 0; i < sizeof fixed / sizeof fixed[0]; i++) {
        CHECK(bl_check_command_length(fixed[i].type, fixed[i].len) == 0, "type %02x len %u rejected",
              fixed[i].type, fixed[i].len);
        CHECK(bl_check_command_length(fixed[i].type, (uint16_t)(fixed[i].len + 1)) == BL_NACK_BAD_LENGTH,
              "type %02x len+1 accepted", fixed[i].type);
        if (fixed[i].len)
            CHECK(bl_check_command_length(fixed[i].type, (uint16_t)(fixed[i].len - 1)) == BL_NACK_BAD_LENGTH,
                  "type %02x len-1 accepted", fixed[i].type);
        CHECK(bl_check_command_length(fixed[i].type, 256) == BL_NACK_BAD_LENGTH, "type %02x len 256", fixed[i].type);
    }
    /* ENTER_BOOTLOADER with any payload must not reset the device */
    CHECK(bl_check_command_length(BL_ENTER_BOOTLOADER, 1) == BL_NACK_BAD_LENGTH, "bootloader with payload");
    /* variable-length and unknown commands are left to their own checks */
    CHECK(bl_check_command_length(BL_CAN_TX, 3) == 0, "CAN_TX handled elsewhere");
    CHECK(bl_check_command_length(BL_LIN_RESPONSE, 2) == 0, "LIN_RESPONSE handled elsewhere");
    CHECK(bl_check_command_length(0x7F, 9) == 0, "unknown type handled as unknown command");
}

static void test_mailbox_selection(void)
{
#define TME(m) CAN_TIMING_TSR_TME(m)
#define RQCP(m) CAN_TIMING_TSR_RQCP(m)
#define TXOK(m) (2u << (8u * (m)))
    /* all three empty, nothing pending: lowest mailbox */
    CHECK(can_tx_free_mailbox(TME(0) | TME(1) | TME(2)) == 0, "all empty");
    /* none empty */
    CHECK(can_tx_free_mailbox(0) == -1, "all busy");
    /* the race: mailbox 0 finished (TME + RQCP + TXOK) but the TX ISR has not run yet.
     * It must not be reused while its frame copy is still needed for CAN_TX_DONE. */
    CHECK(can_tx_free_mailbox(TME(0) | RQCP(0) | TXOK(0)) == -1, "unserviced completion reused");
    CHECK(can_tx_free_mailbox(TME(0) | RQCP(0) | TXOK(0) | TME(1)) == 1, "skip unserviced mailbox 0");
    CHECK(can_tx_free_mailbox(TME(0) | RQCP(0) | TME(1) | RQCP(1) | TME(2)) == 2, "skip 0 and 1");
    /* failed transmission (RQCP without TXOK) also waits for the ISR */
    CHECK(can_tx_free_mailbox(TME(2) | RQCP(2)) == -1, "unserviced failed completion");
    /* after the ISR cleared RQCP the mailbox is free again */
    CHECK(can_tx_free_mailbox(TME(0) | RQCP(1)) == 0, "serviced mailbox 0, RQCP elsewhere");
    /* RQCP set but transmission request still pending (TME clear) is not free */
    CHECK(can_tx_free_mailbox(RQCP(0) | RQCP(1) | RQCP(2)) == -1, "pending mailboxes");
    /* exhaustive: result is free and lowest-numbered among free ones */
    for (uint32_t bits = 0; bits < 64; bits++) {
        uint32_t tsr = 0;
        for (int m = 0; m < 3; m++) {
            if (bits & (1u << m))
                tsr |= TME(m);
            if (bits & (8u << m))
                tsr |= RQCP(m);
        }
        int expect = -1;
        for (int m = 2; m >= 0; m--)
            if ((tsr & TME(m)) && !(tsr & RQCP(m)))
                expect = m;
        CHECK(can_tx_free_mailbox(tsr) == expect, "tsr %08x", (unsigned)tsr);
    }
#undef TME
#undef RQCP
#undef TXOK
}

int main(void)
{
    test_mailbox_selection();
    test_documented_rates_and_modes();
    test_rejections();
    test_command_lengths();
    printf("%d checks, %d failures\n", checks, failures);
    return failures ? 1 : 0;
}
