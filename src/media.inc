/* r0 bits 0=R4 (next), 1=L4 (previous); both -> neutral. EP2 is the
 * existing keyboard/consumer interface: Report 2, one 16-bit usage array.
 * USB sender needs no state RAM: Linux HID suppresses duplicate key states.
 */
 .global media_send, media_usage
media_send:
 tpush {lr}
 tjl media_usage
 tj media_ready
media_usage:
 tmovs r1,#3
 tand r0,r1
 tmovs r2,#0
 tcmp r0,#1
 tjne media_left
 tmovs r2,#0xb5
media_left:
 tcmp r0,#2
 tjne usage_return
 tmovs r2,#0xb6
usage_return:
 tjex lr
media_ready:
 tloadr r3,=0x800122
 tloadrb r0,[r3,#0]
 tmovs r1,#1
 tand r0,r1
 tjne media_return
 tloadr r0,=0x800112
 tmovs r1,#0
 tstorerb r1,[r0,#0]
 tloadr r0,=0x80011a
 tmovs r1,#2
 tstorerb r1,[r0,#0]
 tstorerb r2,[r0,#0]
 tmovs r1,#0
 tstorerb r1,[r0,#0]
 tmovs r1,#1
 tstorerb r1,[r3,#0]
media_return:
 tpop {pc}
 .align 2
 .pool
