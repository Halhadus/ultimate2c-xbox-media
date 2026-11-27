# SPDX-License-Identifier: GPL-3.0-or-later
"""Bootloader protocol (2dc8:3208), as reversed by jgus from 8BitDo's updater.

64-byte reports, no report ID: [0]=05 [1:3]=cmd [5:7]=data length [7:9]=CRC-16/MODBUS of the data [9:13]=param
[13:17]=address [17:]=data. cmd 5 read (param = length, data at reply[18]), 4 erase (param = length, 4 KB units),
3 write (<= 46 bytes), 8 identity. Reply [0]=0 [1]=5 [2]=0 [4]=cmd is success.
"""
from . import ProtocolError

CHUNK = 46
CONTROLLER_ID = 0x301B
DONGLE_ID = 0x301C             # the literal the dongle's bootloader answers with (its identify handler, read in its image)


def crc16(data: bytes) -> int:
    c = 0xFFFF
    for x in data:
        c ^= x
        for _ in range(8):
            c = c >> 1 ^ 0xA001 if c & 1 else c >> 1
    return c


def request(cmd: int, addr: int = 0, param: int = 0, data: bytes = b"", datalen: int | None = None) -> bytes:
    if len(data) > CHUNK: raise ValueError('Boot packet data exceeds 46 bytes')
    r = bytearray(64)
    r[0] = 0x05
    r[1:3] = cmd.to_bytes(2, "little")
    r[5:7] = (len(data) if datalen is None else datalen).to_bytes(2, "little")
    r[7:9] = crc16(data).to_bytes(2, "little") if data else b"\0\0"
    r[9:13] = param.to_bytes(4, "little")
    r[13:17] = addr.to_bytes(4, "little")
    r[17:17 + len(data)] = data
    return bytes(r)


def _call(ch, r: bytes, timeout=1.0, tries=3):
    """Both bootloaders build every reply from the request's first 16 bytes (controller 0x3804, dongle 0xed4), so the
    command comes back at [4] and the address at [14:18]: a late reply to another request can't pass for this one's."""
    def answers(a):
        valid = len(a) >= 18 and a[0] == 0 and a[1] == 5 and a[2] == 0 and a[4] == r[1] and a[14:18] == r[13:17]
        if valid and r[1] == 5:
            n = int.from_bytes(r[9:13], 'little')
            return len(a) >= 18 + n and int.from_bytes(a[6:8], 'little') == n
        return valid
    for _ in range(tries):
        a = ch.xfer(r, timeout, accept=answers)
        if a and answers(a):
            return a
    return None


def read(ch, addr: int, n: int, progress=None) -> bytes:
    if addr < 0 or n < 0 or addr + n > 0x80000: raise ValueError('Read outside supported flash range')
    out = bytearray()
    while len(out) < n:
        k = min(CHUNK, n - len(out))
        a = _call(ch, request(5, addr + len(out), k, datalen=k))
        if a is None:
            raise ProtocolError(f"The controller gave no valid reply while reading {addr + len(out):#x}")
        out += a[18:18 + k]
        if progress:
            progress(len(out), n)
    return bytes(out)


def erase(ch, addr: int, n: int) -> None:
    if (addr, n) not in ((0x6000, 0x13000), (0x6000, 0xA000)): raise ValueError('Erase outside supported application window')
    if _call(ch, request(4, addr, n), timeout=max(10.0, 0.3 * n / 0x1000), tries=1) is None:   # up to 0.3 s a sector
        raise ProtocolError(f"Erasing {addr:#x}-{addr + n:#x} failed")


def write_chunk(ch, addr: int, param: int, data: bytes) -> None:
    end = {0x12400: 0x19000, 0xA000: 0x10000}.get(param)
    if end is None or not 1 <= len(data) <= CHUNK or not 0x6000 <= addr < addr + len(data) <= end:
        raise ValueError('Write outside supported application window')
    if _call(ch, request(3, addr, param, data)) is None:
        raise ProtocolError(f"The controller rejected the write at {addr:#x}")


def identify(ch) -> int | None:
    """The bootloader's identity (cmd 8), or None if it doesn't answer. On the controller it is 0x301B, a constant the
    bootloader reads from its own code (at 0x3988), so damaged firmware can't change it."""
    a = _call(ch, request(8, param=4, datalen=4), tries=1)
    if a is None or len(a) < 20 or a[6:8] != b"\x02\0":
        return None
    return int.from_bytes(a[18:20], "little")


def kind(ch) -> str | None:
    return kind_from(ch, identify(ch))


def kind_from(ch, who: int | None) -> str | None:
    """Controller or dongle, given the identity already asked with identify(). Each bootloader answers with its own
    identity; a missing answer falls back to the flash, since the dongle's 128 KB reads back aliased above 0x20000
    while the controller's 0x20000 is erased."""
    if who == DONGLE_ID:
        return "dongle"
    if who not in (None, CONTROLLER_ID):
        return None
    lo, hi = read(ch, 0, 16), read(ch, 0x20000, 16)
    if hi == b"\xff" * 16:
        return "controller"
    if hi == lo and lo != b"\xff" * 16:
        return "dongle"
    return None
