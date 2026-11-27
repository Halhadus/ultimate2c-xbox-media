#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline TC32 interpreter adapted from U2C Firmware Toolkit's test_longrumble.py.
Used for media reports, Xbox input and the stock button scan.
"""
import struct
import sys
from pathlib import Path

from u2c_customfw.firmware import image

TC32_TO_THUMB = {0x0: 0x4, 0x1: 0x5, 0x2: 0x8, 0x3: 0x9, 0x4: 0x7, 0x5: 0x6, 0x6: 0xB, 0x7: 0xA,
                 0x8: 0xE, 0x9: 0xF, 0xA: 0x2, 0xB: 0x3, 0xC: 0xD, 0xD: 0xC, 0xE: 0x1, 0xF: 0x0}
RET, SP0 = 0xFFFFFFF0, 0x847F00


class Controller:
    def __init__(self, img: bytes):
        self.img, self.ram = img, {}

    # memory
    def rd8(self, a):
        if image.BASE <= a < image.BASE + len(self.img):
            return self.img[a - image.BASE]
        return self.ram.get(a, 0)

    def wr8(self, a, v):
        if a < 0x800000:
            raise AssertionError(f"write to flash {a:#x}")
        self.ram[a] = v & 0xFF

    def rd(self, a, n):
        return sum(self.rd8(a + i) << 8 * i for i in range(n))

    def wr(self, a, v, n):
        for i in range(n):
            self.wr8(a + i, v >> 8 * i)

    def wr32(self, a, v):
        self.wr(a, v, 4)

    # Thumb-1 interpreter (the instructions these routines use, and the rest of their classes)
    def call(self, pc, *args):
        r = list(args) + [0] * (16 - len(args))
        r[4:8] = [0x44444444, 0x55555555, 0x66666666, 0x77777777]
        r[13], r[14] = SP0, RET
        saved = r[4:12]
        n = z = c = v = False

        def addsub(a, b, sub):
            nonlocal n, z, c, v
            res = (a - b if sub else a + b) & 0xFFFFFFFF
            n, z = bool(res >> 31), res == 0
            c = a >= b if sub else a + b > 0xFFFFFFFF
            v = bool(((a ^ b) & (a ^ res) if sub else ~(a ^ b) & (a ^ res)) >> 31 & 1)
            return res

        def nz(res):
            nonlocal n, z
            n, z = bool(res >> 31 & 1), (res & 0xFFFFFFFF) == 0
            return res & 0xFFFFFFFF

        steps = 0
        lowest_sp = SP0
        pc &= ~1
        while pc != RET:
            steps += 1
            assert steps < 5000, "runaway"
            t = self.thumb(pc)
            nxt = pc + 2
            lo3, mid3 = t & 7, t >> 3 & 7
            if t >> 11 == 0b00000:                                   # lsls rd, rm, #imm
                sh, a = t >> 6 & 31, r[mid3]
                if sh:
                    c = bool(a >> (32 - sh) & 1)
                r[lo3] = nz(a << sh)
            elif t >> 11 == 0b00001:                                 # lsrs rd, rm, #imm
                sh, a = t >> 6 & 31 or 32, r[mid3]
                c = bool(a >> (sh - 1) & 1)
                r[lo3] = nz(a >> sh)
            elif t >> 9 == 0b0001100:                                # adds rd, rn, rm
                r[lo3] = addsub(r[mid3], r[t >> 6 & 7], False)
            elif t >> 9 == 0b0001101:                                # subs rd, rn, rm
                r[lo3] = addsub(r[mid3], r[t >> 6 & 7], True)
            elif t >> 9 == 0b0001110:                                # adds rd, rn, #imm3
                r[lo3] = addsub(r[mid3], t >> 6 & 7, False)
            elif t >> 9 == 0b0001111:                                # subs rd, rn, #imm3
                r[lo3] = addsub(r[mid3], t >> 6 & 7, True)
            elif t >> 11 == 0b00100:                                 # movs rd, #imm8
                r[t >> 8 & 7] = nz(t & 0xFF)
            elif t >> 11 == 0b00101:                                 # cmp rn, #imm8
                addsub(r[t >> 8 & 7], t & 0xFF, True)
            elif t >> 11 == 0b00110:                                 # adds rd, #imm8
                r[t >> 8 & 7] = addsub(r[t >> 8 & 7], t & 0xFF, False)
            elif t >> 11 == 0b00111:                                 # subs rd, #imm8
                r[t >> 8 & 7] = addsub(r[t >> 8 & 7], t & 0xFF, True)
            elif t >> 10 == 0b010000:                                # ALU rd, rm
                op, a, b = t >> 6 & 15, r[lo3], r[mid3]
                if op == 0x0: r[lo3] = nz(a & b)
                elif op == 0x1: r[lo3] = nz(a ^ b)
                elif op == 0x2:
                    sh = b & 255
                    if sh: c = bool(a >> (32-sh) & 1) if sh <= 32 else False
                    r[lo3] = nz(a << sh if sh < 32 else 0)
                elif op == 0x3:
                    sh = b & 255
                    if sh: c = bool(a >> (sh-1) & 1) if sh <= 32 else False
                    r[lo3] = nz(a >> sh if sh < 32 else 0)
                elif op == 0x8: nz(a & b)
                elif op == 0x9: r[lo3] = addsub(0, b, True)
                elif op == 0xA: addsub(a, b, True)
                elif op == 0xC: r[lo3] = nz(a | b)
                elif op == 0xD: r[lo3] = nz(a * b)
                elif op == 0xE: r[lo3] = nz(a & ~b)
                elif op == 0xF: r[lo3] = nz(~b)
                else: raise AssertionError(f"ALU op {op:#x} at {pc:#x}")
            elif t & 0xFC00 == 0x4400 and (t >> 8 & 3) != 3:
                op = t >> 8 & 3; dst = (t & 7) | (t >> 4 & 8); src = t >> 3 & 15
                if op == 0: r[dst] = (r[dst] + r[src]) & 0xffffffff
                elif op == 1: addsub(r[dst], r[src], True)
                else: r[dst] = r[src]
            elif t & 0xFF00 == 0xB000:
                r[13] += (-1 if t & 0x80 else 1) * (t & 127) * 4
            elif t >> 12 == 0x9:
                a = r[13] + (t & 255) * 4; dst = t >> 8 & 7
                if t & 0x800: r[dst] = self.rd(a,4)
                else: self.wr(a,r[dst],4)
            elif t >> 12 == 0xA:
                r[t >> 8 & 7] = (r[13] if t & 0x800 else (pc+4)&~3) + (t&255)*4
            elif t >> 12 == 0x5:
                op=t >> 9 & 7; addr=r[mid3]+r[t >> 6 & 7]
                if op < 3: self.wr(addr,r[lo3],(4,2,1)[op])
                else:
                    size = {3:1,4:4,5:2,6:1,7:2}[op]; val=self.rd(addr,size)
                    if op in (3,7) and val >> (size*8-1): val -= 1 << (size*8)
                    r[lo3]=val & 0xffffffff
            elif t & 0xFF87 == 0x4700:                               # bx rm
                nxt = r[t >> 3 & 15] & ~1
            elif t == 0x46C0:                                        # nop (mov r8, r8)
                pass
            elif t >> 11 == 0b01001:                                 # ldr rd, [pc, #imm]
                r[t >> 8 & 7] = self.rd((pc + 4 & ~3) + (t & 0xFF) * 4, 4)
            elif t >> 11 in (0b01100, 0b01101, 0b01110, 0b01111, 0b10000, 0b10001):   # str/ldr, strb/ldrb, strh/ldrh #imm5
                kind, load = t >> 13, t >> 11 & 1
                size = {0b011: 4 if not t >> 12 & 1 else 1, 0b100: 2}[kind]
                a = r[mid3] + (t >> 6 & 31) * size
                if load:
                    r[lo3] = self.rd(a, size)
                else:
                    self.wr(a, r[lo3], size)
            elif t >> 9 == 0b1011010:                                # push {rlist, lr?}
                for i in reversed([i for i in range(8) if t >> i & 1] + ([14] if t & 0x100 else [])):
                    r[13] -= 4
                    self.wr32(r[13], r[i])
            elif t >> 9 == 0b1011110:                                # pop {rlist, pc?}
                for i in [i for i in range(8) if t >> i & 1] + ([15] if t & 0x100 else []):
                    val = self.rd(r[13], 4)
                    r[13] += 4
                    if i == 15:
                        nxt = val & ~1
                    else:
                        r[i] = val
            elif t >> 12 == 0b1101 and t >> 8 & 15 < 14:             # b<cond>
                cond, off = t >> 8 & 15, (t & 0xFF) - (t & 0x80) * 2
                take = (z, not z, c, not c, n, not n, v, not v, c and not z, not c or z,
                        n == v, n != v, not z and n == v, z or n != v)[cond]
                if take:
                    nxt = pc + 4 + off * 2
            elif t >> 11 == 0b11100:                                 # b
                nxt = pc + 4 + ((t & 0x7FF) - (t & 0x400) * 2) * 2
            elif t >> 11 == 0b11110:                                 # bl (two halves)
                t2 = self.thumb(pc + 2)
                assert t2 >> 11 == 0b11111, f"bl second half at {pc + 2:#x}"
                off = (t & 0x7FF) << 12 | (t2 & 0x7FF) << 1
                to = pc + 4 + off - (off & 1 << 22) * 2
                if to in getattr(self, 'hooks', {}):
                    self.hooks[to](r)
                    nxt = pc + 4
                else:
                    r[14] = pc + 4 | 1
                    nxt = to
            else:
                raise AssertionError(f"unhandled instruction {t:04x} at {pc:#x}")
            pc = nxt
            lowest_sp = min(lowest_sp, r[13])
            assert SP0 - 0x400 <= r[13] <= SP0, 'stack outside test guard'
        assert r[4:12] == saved, f"r4-r11 not kept by the call at {hex(steps)}"
        assert r[13] == SP0, 'stack pointer not restored'
        self.last_steps, self.last_stack_bytes = steps, SP0-lowest_sp
        return r[0]

    def thumb(self, pc):
        hw = self.rd(pc, 2)
        return TC32_TO_THUMB[hw >> 12] << 12 | hw & 0xFFF

