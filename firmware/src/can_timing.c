#include "can_timing.h"

#include "proto.h"

static const uint32_t k_supported[] = {10000u,  20000u,  50000u,  CAN_TIMING_83K3, 100000u,
                                       125000u, 250000u, 500000u, 800000u,         1000000u};

bool can_timing_rate_supported(uint32_t bitrate)
{
    for (unsigned i = 0; i < sizeof k_supported / sizeof k_supported[0]; i++)
        if (k_supported[i] == bitrate)
            return true;
    return false;
}

static uint32_t encode(uint32_t prescaler, uint32_t ts1, uint32_t ts2)
{
    return (prescaler - 1u) | ((ts1 - 1u) << 16) | ((ts2 - 1u) << 20) | (0u << 24); /* SJW 1 tq */
}

bool can_timing_compute(uint32_t pclk_hz, uint32_t bitrate, uint32_t *btr)
{
    /* Range checks first: they rule out a zero divisor and keep bitrate * tq (<= 1e6 * 18)
     * far below 2^32, so the modulo below can neither overflow nor alias. */
    if (bitrate == 0u || bitrate > CAN_TIMING_MAX_BITRATE || !can_timing_rate_supported(bitrate))
        return false;
    if (pclk_hz == 0u)
        return false;

    /* Exact prescaler, 18..8 time quanta per bit, sample point ~87.5 %. */
    for (uint32_t tq = 18u; tq >= 8u; tq--) {
        uint32_t quanta_rate = bitrate * tq;
        if (pclk_hz % quanta_rate)
            continue;
        uint32_t prescaler = pclk_hz / quanta_rate;
        if (prescaler < 1u || prescaler > CAN_TIMING_BRP_MAX)
            continue;
        uint32_t ts2 = (tq + 4u) / 8u; /* ~12.5 % */
        if (ts2 < 2u)
            ts2 = 2u;
        uint32_t ts1 = tq - 1u - ts2;
        if (ts1 < 1u || ts1 > CAN_TIMING_TS1_MAX || ts2 > CAN_TIMING_TS2_MAX)
            continue;
        *btr = encode(prescaler, ts1, ts2);
        return true;
    }
    /* Documented approximation, only for the 36 MHz APB1 clock it was derived for. */
    if (bitrate == CAN_TIMING_83K3 && pclk_hz == 36000000u) {
        *btr = encode(24u, 15u, 2u); /* 1 + 15 + 2 = 18 tq, sample point 88.9 % */
        return true;
    }
    return false;
}

int can_timing_check_open(uint32_t pclk_hz, uint32_t bitrate, uint8_t mode, uint32_t *btr)
{
    uint32_t timing;
    if (mode > BL_CAN_SILENT_LOOPBACK)
        return BL_NACK_BAD_PARAM;
    if (!can_timing_compute(pclk_hz, bitrate, &timing))
        return BL_NACK_BAD_PARAM;
    if (mode == BL_CAN_LISTEN_ONLY)
        timing |= CAN_TIMING_BTR_SILM;
    else if (mode == BL_CAN_LOOPBACK)
        timing |= CAN_TIMING_BTR_LBKM;
    else if (mode == BL_CAN_SILENT_LOOPBACK)
        timing |= CAN_TIMING_BTR_LBKM | CAN_TIMING_BTR_SILM;
    *btr = timing;
    return 0;
}

int can_tx_free_mailbox(uint32_t tsr)
{
    for (int m = 0; m < 3; m++)
        if ((tsr & CAN_TIMING_TSR_TME(m)) && !(tsr & CAN_TIMING_TSR_RQCP(m)))
            return m;
    return -1;
}
