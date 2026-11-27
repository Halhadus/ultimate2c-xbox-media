# SPDX-License-Identifier: GPL-3.0-or-later
# Flash-only subset adapted from U2C Firmware Toolkit; see SOURCES.md.
SESSION_START = bytes([0x81,0x05,0x00,0x21,0x01]).ljust(64,b'\0')

def _req(addr: int, n: int) -> bytes:
    r = bytearray(64)
    r[0:3] = b"\x81\x05\x05"
    r[6:8] = n.to_bytes(2, "little")
    r[14:18] = addr.to_bytes(4, "little")
    return bytes(r)


def read(ch, addr: int, n: int, tries: int = 3) -> bytes | None:
    """One chunk, accepted only if the reply echoes status 0, the read command, the length and the address."""
    def answers(r):
        return (len(r) >= 18 + n and r[0:3] == b"\x02\x05\x00" and r[4] == 0x05
                and int.from_bytes(r[6:8], "little") == n and int.from_bytes(r[14:18], "little") == addr)
    for _ in range(tries):
        r = ch.xfer(_req(addr, n), accept=answers)
        if r and answers(r):
            return r[18:18 + n]
    return None

