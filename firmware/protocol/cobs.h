/* Consistent Overhead Byte Stuffing (canonical form, no trailing delimiter). */
#ifndef BL_COBS_H
#define BL_COBS_H

#include <stddef.h>
#include <stdint.h>

/* Worst-case encoded size of n input bytes. */
#define BL_COBS_MAX_ENCODED(n) ((n) + ((n) / 254u) + 1u)

/* Encodes len bytes from in into out (BL_COBS_MAX_ENCODED(len) bytes). Returns bytes written. */
size_t bl_cobs_encode(const uint8_t *in, size_t len, uint8_t *out);

/* Decodes one frame without its delimiter. in and out may be the same buffer.
 * Returns the decoded length, or -1 on a zero byte, truncated block or overflow. */
int bl_cobs_decode(const uint8_t *in, size_t len, uint8_t *out, size_t out_cap);

#endif
