/*
 * Pure bxCAN helpers used by can.c: CAN_OPEN parameter validation, bit timing and transmit mailbox
 * selection. No register access, so the production code can be built and regression-tested natively
 * (firmware/protocol CTest) with register values passed in.
 */
#ifndef CAN_TIMING_H
#define CAN_TIMING_H

#include <stdbool.h>
#include <stdint.h>

/* CAN_BTR mode bits (RM0008 bxCAN CAN_BTR), identical to CAN_BTR_SILM / CAN_BTR_LBKM in regs.h. */
#define CAN_TIMING_BTR_SILM (1u << 31)
#define CAN_TIMING_BTR_LBKM (1u << 30)

/* bxCAN limits (RM0008): BRP 1..1024, TS1 1..16 tq, TS2 1..8 tq, SJW 1..4 tq; classic CAN <= 1 Mbit/s. */
#define CAN_TIMING_MAX_BITRATE 1000000u
#define CAN_TIMING_BRP_MAX 1024u
#define CAN_TIMING_TS1_MAX 16u
#define CAN_TIMING_TS2_MAX 8u

/* The one documented non-exact rate: 83 333 bit/s is approximated (36 MHz / (24 * 18) = 83 333.3). */
#define CAN_TIMING_83K3 83333u

/* True for the bit rates listed in docs/protocol.md (CAN_OPEN). */
bool can_timing_rate_supported(uint32_t bitrate);

/*
 * Bit timing for a supported rate at the given CAN peripheral clock (APB1). Writes BRP/TS1/TS2/SJW
 * fields of CAN_BTR (no mode bits). Returns false for unsupported rates or when no timing within the
 * bxCAN bounds exists. Never divides by zero and never overflows for any 32-bit input.
 */
bool can_timing_compute(uint32_t pclk_hz, uint32_t bitrate, uint32_t *btr);

/*
 * Validates CAN_OPEN parameters exactly as the firmware does before touching any register.
 * Returns 0 and the complete CAN_BTR value (timing + mode bits), or BL_NACK_BAD_PARAM.
 */
int can_timing_check_open(uint32_t pclk_hz, uint32_t bitrate, uint8_t mode, uint32_t *btr);

/* CAN_TSR bits (RM0008 bxCAN), identical to CAN_TSR_RQCP(m) / CAN_TSR_TME(m) in regs.h. */
#define CAN_TIMING_TSR_RQCP(m) (1u << (8u * (m)))
#define CAN_TIMING_TSR_TME(m) (1u << (26u + (m)))

/*
 * Transmit mailbox that may be refilled, given a CAN_TSR snapshot: the mailbox must be empty (TME)
 * and its previous completion (RQCP) must already have been consumed by the TX interrupt, which
 * reads the frame copy kept for that mailbox. Returns 0..2, or -1 if no mailbox may be used.
 */
int can_tx_free_mailbox(uint32_t tsr);

#endif
