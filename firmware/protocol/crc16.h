/* CRC-16/CCITT-FALSE: poly 0x1021, init 0xFFFF, no reflection, no xorout. */
#ifndef BL_CRC16_H
#define BL_CRC16_H

#include <stddef.h>
#include <stdint.h>

#define BL_CRC16_INIT 0xFFFFu

uint16_t bl_crc16(const uint8_t *data, size_t len, uint16_t crc);

#endif
