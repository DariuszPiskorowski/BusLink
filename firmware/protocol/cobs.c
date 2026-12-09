#include "cobs.h"

size_t bl_cobs_encode(const uint8_t *in, size_t len, uint8_t *out)
{
    size_t r = 0, w = 1, code_at = 0;
    uint8_t code = 1;

    while (r < len) {
        if (in[r] == 0) {
            out[code_at] = code;
            code = 1;
            code_at = w++;
            r++;
        } else {
            out[w++] = in[r++];
            if (++code == 0xFF && r < len) { /* full block, more data follows */
                out[code_at] = code;
                code = 1;
                code_at = w++;
            }
        }
    }
    out[code_at] = code;
    return w;
}

int bl_cobs_decode(const uint8_t *in, size_t len, uint8_t *out, size_t out_cap)
{
    size_t r = 0, w = 0;

    while (r < len) {
        uint8_t code = in[r++];
        if (code == 0)
            return -1;
        for (uint8_t i = 1; i < code; i++) {
            if (r >= len || in[r] == 0 || w >= out_cap)
                return -1;
            out[w++] = in[r++];
        }
        if (code != 0xFF && r < len) {
            if (w >= out_cap)
                return -1;
            out[w++] = 0;
        }
    }
    return (int)w;
}
