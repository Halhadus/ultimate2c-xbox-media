# SPDX-License-Identifier: GPL-3.0-or-later
# Flash-only subset adapted from U2C Firmware Toolkit; see SOURCES.md.
import errno, time
from .. import protocol
from ..protocol import app, boot
from .plan import OpError
BASE, SIZE, END, FLASH, BOOT_END, CAL, RECORD, CHUNK = 0x6000, 0xA000, 0x10000, 0x20000, 0x6000, 0x1E000, 0x12000, 46
_REENUMERATION_ERRNOS = frozenset((errno.EIO, errno.ENODEV, errno.ESHUTDOWN))
STAGED_MAGIC = (0xAEB14D6C).to_bytes(4, 'little')
STAGED = 'Pending receiver update; restart normally before retrying. Nothing written.'
INTERRUPTED = 'Receiver may stay in boot mode; restore your backup.' 

def _read(ch, addr: int, n: int, progress=None) -> bytes:
    out = bytearray()
    for a in range(addr, addr + n, CHUNK):
        c = app.read(ch, a, min(CHUNK, addr + n - a))
        if c is None:
            raise OpError(f"The dongle didn't answer at {a:#x}. Unplug it, plug it back in and try again.")
        out += c
        if progress and len(out) % 0x2000 < CHUNK:
            progress(len(out), n)
    return bytes(out)


def unit_of(full: bytes) -> bytes:
    """What tells this dongle from another one: its bootloader and its calibration bytes, compared, never shown."""
    return full[:BOOT_END] + full[CAL:CAL + 0x40]


def read_unit(ch, in_boot: bool = False) -> bytes:
    read = (lambda a, n: boot.read(ch, a, n)) if in_boot else (lambda a, n: _read(ch, a, n))
    try:
        return read(0, BOOT_END) + read(CAL, 0x40)
    except protocol.ProtocolError as e:
        raise OpError(str(e)) from e


def _one(find, mode):
    found = [f for f in find() if f.mode == mode]
    return found[0].info if len(found) == 1 else None


def _wait(find, mode, seconds, step):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        info = _one(find, mode)
        if info:
            return info
        time.sleep(step)
    return None


def _request_update_mode(ch):
    try:
        ch.xfer(bytes([0x81, 0x05, 0x00, 0x51, 0x00]).ljust(64, b"\0"), 0.5)
    except OSError as e:
        if e.errno not in _REENUMERATION_ERRNOS:
            raise


def staged(record: bytes) -> bool:
    """The bootloader's own test before it applies a staged update (0xd44): the magic at +0x18 and a length of 1 to
    0x3efff at +0x20. Writing bank A then would be undone at the next start."""
    return record[0x18:0x1C] == STAGED_MAGIC and 1 <= int.from_bytes(record[0x20:0x24], "little") <= 0x3EFFF


def apply(find, open_channel, unit_backup: bytes, bank: bytes, progress, wait: float = 0.3) -> bool:
    """Write bank A as described above; True if the dongle came back on its own afterwards. find and open_channel are
    cli's, so the dongle can be followed as it restarts."""
    if len(bank) != SIZE or len(unit_backup) != FLASH: raise OpError('Invalid receiver image or backup size')
    boot_info = _one(find, "boot")
    if boot_info is None:
        idle = _one(find, "dongle")
        if idle is None:
            raise OpError("The dongle isn't connected on its own. Turn the controller off and try again. Nothing was written.")
        ch = open_channel(idle, 0x81)
        try:
            if read_unit(ch) != unit_of(unit_backup):
                raise OpError("This dongle doesn't match the backup, so nothing was written.")
            if staged(_read(ch, RECORD, 0x24)):
                raise OpError(STAGED)
            _request_update_mode(ch)
        finally:
            ch.close()
        boot_info = _wait(find, "boot", 8, wait)
        if boot_info is None:
            raise OpError("The dongle didn't restart into update mode, so nothing was written. Unplug it and plug it back in.")
    ch = open_channel(boot_info, 0)
    try:
        try:
            if boot.identify(ch) != boot.DONGLE_ID:
                raise OpError("The device in update mode isn't the dongle, so nothing was written.")
            if boot.read(ch, 0, BOOT_END) != unit_backup[:BOOT_END] or boot.read(ch, CAL, 0x40) != unit_backup[CAL:CAL + 0x40]:
                raise OpError("The dongle in update mode doesn't match the backup, so nothing was written.")
            if staged(boot.read(ch, RECORD, 0x24)):
                raise OpError(STAGED)
        except protocol.ProtocolError as e:
            raise OpError(f"{e}. Nothing was written.") from e
        try:
            boot.erase(ch, BASE, SIZE)
            done = 0
            for a in range(BASE + CHUNK, END, CHUNK):
                blk = bank[a - BASE:min(a + CHUNK, END) - BASE]
                assert BASE < a and a + len(blk) <= END
                if blk != b"\xff" * len(blk):
                    boot.write_chunk(ch, a, SIZE, blk)
                done += len(blk)
                progress("write", done, SIZE)
            if boot.read(ch, BASE + CHUNK, SIZE - CHUNK) != bank[CHUNK:]:
                raise OpError("The dongle's firmware read back doesn't match what was written. " + INTERRUPTED)
            boot.write_chunk(ch, BASE, SIZE, bank[:CHUNK])
            progress("write", SIZE, SIZE)
            if boot.read(ch, BASE, SIZE) != bank:
                raise OpError("The dongle's firmware read back doesn't match what was written. " + INTERRUPTED)
        except protocol.ProtocolError as e:
            raise OpError(f"{e}. {INTERRUPTED}") from e
        try:   # written and read back: the restart may drop the device before it answers (hidraw on Linux)
            ch.xfer(boot.request(7), 0.5)
        except OSError as e:
            if e.errno not in _REENUMERATION_ERRNOS:
                raise
    finally:
        ch.close()
    return _wait(find, "dongle", 10, wait) is not None

