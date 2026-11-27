# SPDX-License-Identifier: GPL-3.0-or-later
# Flash-only subset adapted from U2C Firmware Toolkit; see SOURCES.md.
from ..protocol import app, boot
from ..firmware import image
from .plan import OpError

def _read(ch, mode: str, addr: int, n: int, progress=None) -> bytes:
    """Read n bytes by either channel; progress(done, total) is called along the way."""
    if mode == "boot":
        return boot.read(ch, addr, n, progress)
    out = bytearray()
    for a in range(addr, addr + n, boot.CHUNK):
        c = app.read(ch, a, min(boot.CHUNK, addr + n - a))
        if c is None:
            raise OpError(f"The controller didn't answer at {a:#x}.")
        out += c
        if progress and len(out) % 0x4000 < boot.CHUNK:
            progress(len(out), n)
    return bytes(out)


def check_not_dongle(ch) -> None:
    """On an open update channel: a paired dongle has the controller's USB ID, but its 0x10000 is blank."""
    head = app.read(ch, 0x10000, 16)
    if head is None:   # no answer can't show it's the controller
        raise OpError("The controller isn't answering. Unplug it, plug it back in and try again.")
    if head == b"\xff" * 16:
        raise OpError("This is the 2.4 GHz dongle with the controller connected through it. To change the dongle, turn the controller off.")


def pending_update(ch, mode: str) -> bool:
    """Whether the update record holds a staged update (+0x18 magic, +0x20 length; zero or blank means none)."""
    record = _read(ch, mode, image.UPDATE_RECORD, 0x24)
    return any(f not in (bytes(4), b"\xff" * 4) for f in (record[0x18:0x1C], record[0x20:0x24]))

