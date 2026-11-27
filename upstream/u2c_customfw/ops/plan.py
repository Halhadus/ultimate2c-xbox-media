# SPDX-License-Identifier: GPL-3.0-or-later
# Flash-only subset adapted from U2C Firmware Toolkit; see SOURCES.md.


class OpError(Exception):
    """An operation refused or failed; the message says why and what to do."""

