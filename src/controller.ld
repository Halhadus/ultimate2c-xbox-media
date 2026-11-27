stock_scan = 0xc3a8; stock_usb = 0xf378; stock_bt = 0xb908; ble_notify = 0x1458c; bt_paddles_end = 0xb9de;
SECTIONS { .code 0x18404 : { *(.code) } .ble_data : { *(.ble_data) } .scan_hook 0xc910 : { *(.scan_hook) } .usb_hook 0xa45c : { *(.usb_hook) } .bt_hook 0xa2e4 : { *(.bt_hook) } }
