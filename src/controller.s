/* SPDX-License-Identifier: GPL-3.0-or-later
 * Ultimate 2C Wireless 1.09. TC32 (not ARM). Raw paddles: R4=25 L4=26.
 * Stock scan still handles all normal buttons. Only paddle aliases are bypassed.
 */
.section .code,"ax"
.global scan_hook, usb_hook, bt_hook
scan_hook:
 tpush {r4,r5,r6,lr}
 /* Reset the existing two-byte GATT input value to neutral while disconnected. */
 tloadr r3,=0x8436bc
 tloadrb r3,[r3,#0]
 tcmp r3,#0
 tjne scan_media
 tloadr r3,=0x843170
 tmovs r4,#0
 tstorerh r4,[r3,#0]
scan_media:
 tmov r4,r0
 tloadr r5,[r0,#0]
 tloadr r6,=0x06000000
 tand r5,r6
 tloadr r3,[r0,#0]
 tbclr r3,r6
 tstorer r3,[r0,#0]
 tjl stock_scan
 tloadr r3,[r4,#0]
 tor r3,r5
 tstorer r3,[r4,#0]
 tpop {r4,r5,r6,pc}
usb_hook:
 tpush {lr}
 tloadr r3,=0x8434d9
 tloadrb r3,[r3,#0]
 tcmp r3,#2
 tjne usb_done
 tloadr r3,=0x842e38
 tloadrb r3,[r3,#0]
 tcmp r3,#0
 tjne usb_done
 tloadr r3,=0x84344c
 tloadr r0,[r3,#0]
 tshftr r0,r0,#25
 tjl media_send
usb_done:
 tjl stock_usb
 tpop {pc}
bt_hook:
 tpush {r4,r5,lr}
 tsub sp,#4
 /* Only an enabled Consumer Control notification subscription may send. */
 tloadr r3,=0x843164
 tloadrb r0,[r3,#0]
 tmovs r1,#1
 tand r0,r1
 tjeq bt_stock
 tloadr r3,=0x84344c
 tloadr r0,[r3,#0]
 tshftr r0,r0,#25
 tjl media_usage
 tmov r5,r2
 tloadr r4,=0x843170
 tloadrh r3,[r4,#0]
 tcmp r5,r3
 tjeq bt_stock
 tmov r2,sp
 tstorerh r5,[r2,#0]
 tmovs r0,#0x40
 tmovs r1,#0x19
 tmovs r3,#2
 tjl ble_notify
 tcmp r0,#0
 tjne bt_stock
 tstorerh r5,[r4,#0]
bt_stock:
 tjl stock_bt
 tadd sp,#4
 tpop {r4,r5,pc}
.include "media.inc"
.section .scan_hook,"ax"
 tjl scan_hook
.section .usb_hook,"ax"
 tjl usb_hook

.section .bt_hook,"ax"
 tjl bt_hook
.section .ble_data,"a"
.global ble_report_map, ble_report_ref
ble_report_map:
.incbin "bt-report-map.bin"
ble_report_ref:
.byte 2,1
