# Protocol (identical to AimMac)

Receiver advertises service `7E1A0001-3C2B-4F7D-9B61-2A9E5D0C4F10`.
Characteristics: `input` `…0002…` (write without response), `status` `…0003…` (read, notify).
Client subscribes to `status`, then sends `hello`.

Packets, little endian, first byte = kind:

| kind | id | fields |
|---|---|---|
| hello | 01 | uuid[16] (big-endian RFC 4122 bytes), kind:u8 (0 watch, 1 phone), name:utf8 |
| aim | 02 | t:f64, az:f32, el:f32 (degrees; az grows turning left, el grows tilting up) |
| press / release / right | 03 / 04 / 05 | t:f64 |
| scroll | 06 | dx:f32, dy:f32 (pixels, natural direction) |
| center | 07 | |
| pause | 08 | on:u8 |
| info | 09 | battery:u8 (255 unknown), model:utf8 |
| move | 0A | dx:f32, dy:f32 (pixels, trackpad mode) |

Status: `state:u8` (0 waiting, 1 approved, 2 denied), `paused:u8`, `name:utf8`.
`t` is the client's own clock; only compared with other times from the same client.
