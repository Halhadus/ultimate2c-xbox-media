# SPDX-License-Identifier: GPL-3.0-or-later
import struct
def elf_symbols(path):
    data = path.read_bytes()
    shoff = struct.unpack_from('<I', data, 32)[0]
    shentsize, count = struct.unpack_from('<HH', data, 46)
    sections = [struct.unpack_from('<10I', data, shoff + i * shentsize) for i in range(count)]
    symbols = {}
    for sec in sections:
        if sec[1] != 2: continue
        strings = sections[sec[6]]; table = data[strings[4]:strings[4] + strings[5]]
        for offset in range(sec[4], sec[4] + sec[5], sec[9]):
            name, value, _, info, _, _ = struct.unpack_from('<IIIBBH', data, offset)
            if name:
                label = table[name:].split(b'\0', 1)[0].decode()
                symbols[label] = value
    return symbols
