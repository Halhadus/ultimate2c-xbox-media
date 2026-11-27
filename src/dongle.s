/* SPDX-License-Identifier: GPL-3.0-or-later
 * Ultimate 2C receiver 1.03. Hook only the XInput report submission.
 * r4 points at RF input; no alteration of stock XInput bytes.
 */
.section .code,"ax"
.global dongle_hook
dongle_hook:
 tpush {r0,r1,r2,r3,r4,lr}
 tloadrb r0,[r4,#6]
 tshftr r0,r0,#1
 tjl media_send
 tpop {r0,r1,r2,r3,r4}
 tjl stock_send
 tpop {pc}
.include "media.inc"
.section .send_hook,"ax"
 tjl dongle_hook
