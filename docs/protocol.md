# BusLink host ↔ device protocol, version 1

The device is a USB CDC-ACM (virtual COM port). The baud rate set by the host is ignored.
All multi-byte fields are **little-endian**.

## 1. Framing

```
frame   = COBS(packet) 0x00
packet  = type:u8 | seq:u8 | len:u16 | payload[len] | crc:u16
```

- **COBS** (Consistent Overhead Byte Stuffing) removes every `0x00` from the packet, so `0x00` only
  ever appears as the frame delimiter. A receiver that loses sync simply waits for the next `0x00`.
- **crc** is CRC-16/CCITT-FALSE (poly `0x1021`, init `0xFFFF`, no reflection, xorout `0x0000`)
  over `type | seq | len | payload`. Check value for ASCII `123456789` is `0x29B1`.
- `len` ≤ 256. A frame with a bad CRC, bad COBS or a length mismatch is dropped silently.

## 2. Sequence numbers

- Every **command** (host → device) carries a host sequence number `0..255`.
- Every **reply** (`ACK`, `NACK`, `INFO`, `STATS`) echoes the sequence number of the command it answers.
- Every **event** (`CAN_RX`, `CAN_TX_DONE`, `CAN_STATUS`, `LIN_RX`) carries the device's own event
  counter (`0..255`, wrapping). A gap tells the host that events were lost.

## 3. Commands (host → device)

| Type | Name | Payload | Reply |
|---|---|---|---|
| `0x01` | `GET_INFO` | — | `INFO` |
| `0x02` | `CAN_OPEN` | `bitrate:u32, mode:u8` | `ACK` / `NACK` |
| `0x03` | `CAN_CLOSE` | — | `ACK` |
| `0x04` | `CAN_TX` | `id:u32, flags:u8, dlc:u8, data[dlc]` | `ACK` (queued) / `NACK` |
| `0x05` | `CAN_FILTER` | `index:u8, id:u32, mask:u32, flags:u8` | `ACK` / `NACK` |
| `0x06` | `LIN_OPEN` | `baud:u32, role:u8` | `ACK` / `NACK` |
| `0x07` | `LIN_CLOSE` | — | `ACK` |
| `0x08` | `LIN_HEADER` | `id:u8` | `ACK`, then a `LIN_RX` event |
| `0x09` | `LIN_RESPONSE` | `id:u8, checksum:u8, len:u8, data[len]` | `ACK` / `NACK` |
| `0x0A` | `GET_STATS` | — | `STATS` |
| `0x0B` | `RESET_STATS` | — | `ACK` |
| `0x0C` | `ENTER_BOOTLOADER` | — | `ACK`, then the device resets |

Field values:

- **CAN mode:** `0` normal, `1` listen-only, `2` loopback, `3` silent loopback.
- **CAN bitrates:** 10 000, 20 000, 50 000, 83 333, 100 000, 125 000, 250 000, 500 000, 800 000,
  1 000 000 bit/s. Anything else → `NACK BAD_PARAM`.
- **CAN flags:** bit 0 = extended (29-bit) ID, bit 1 = remote frame (RTR).
  `dlc` 0..8. A remote frame carries `dlc` but no data bytes.
- **CAN_FILTER:** `index` 0..13 selects a filter bank; `index = 0xFF` clears all filters
  (accept everything). A frame passes when `(frame_id & mask) == (id & mask)` and its ID type
  matches `flags` bit 0.
- **LIN role:** `0` master (sends headers), `1` slave / monitor.
- **LIN baud:** 1 000 – 20 000 bit/s.
- **LIN checksum:** `0` classic (data only), `1` enhanced (protected ID + data).
- **LIN_RESPONSE:** the device answers headers for `id` with `data`. `len = 0` removes the response.

## 4. Replies (device → host)

| Type | Name | Payload |
|---|---|---|
| `0x80` | `ACK` | — |
| `0x81` | `NACK` | `code:u8` |
| `0x82` | `INFO` | `proto:u8, fw_major:u8, fw_minor:u8, fw_patch:u8, caps:u16, uid[12], name[...]` |
| `0x87` | `STATS` | `uptime_ms, can_rx, can_tx, can_err, lin_rx, lin_err, rx_overrun, usb_drop` — 8 × `u32` |

- **NACK codes:** `1` unknown command, `2` bad length, `3` bad parameter, `4` interface not open,
  `5` TX queue full, `6` not supported, `7` busy (already open).
- **caps** bits: 0 CAN, 1 LIN, 2 SLCAN mode, 3 hardware timestamps.
- **uid:** the MCU's 96-bit unique ID. **name:** UTF-8 device name, rest of the payload.

## 5. Events (device → host)

| Type | Name | Payload |
|---|---|---|
| `0x83` | `CAN_RX` | `ts_us:u32, id:u32, flags:u8, dlc:u8, data[dlc]` |
| `0x84` | `CAN_TX_DONE` | same layout as `CAN_RX`: the frame that was actually sent |
| `0x85` | `CAN_STATUS` | `ts_us:u32, state:u8, tec:u8, rec:u8, lec:u8` |
| `0x86` | `LIN_RX` | `ts_us:u32, id:u8, status:u8, len:u8, data[len]` |

- **ts_us:** device time in microseconds (32-bit, wraps after ~71.6 minutes).
- **CAN state:** `0` error-active, `1` error-warning, `2` error-passive, `3` bus-off.
- **lec:** bxCAN last error code (`0` none, `1` stuff, `2` form, `3` ack, `4` bit recessive,
  `5` bit dominant, `6` CRC).
- **LIN status:** `0` OK, `1` no response, `2` checksum error, `3` framing error.

## 6. Test vectors

`protocol/vectors.json` holds reference encodings. The Python library and the C firmware
module are both tested against the same file, so the two sides cannot drift apart.
