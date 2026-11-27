# Sources and licenses

- [U2C Firmware Toolkit](https://github.com/arithon-f/8bitdo-ultimate-2c-toolkit), formerly carlosbrownef-source — GPL-3.0-or-later. Xbox BLE input encoder, report descriptor integration, rumble callback, long-rumble state machine, firmware recipes, flash protocols and transport implementation. Included under `upstream/`; selected firmware recipes are `bt_xbox`, `bt_rumble` and `bt_rumble_long`. Local changes cover media controls, Linux packaging and transfer validation. Original credits are retained in [upstream/CREDITS.md](upstream/CREDITS.md).
- [jgus-org/8bitdo-2c-re-flake](https://github.com/jgus-org/8bitdo-2c-re-flake) — MIT. Update/bootloader protocol, flash layout, recovery and physical paddle/RF research. Reference; its source is not copied here.
- [xpadneo](https://github.com/atar-axis/xpadneo) — Xbox Series X|S Bluetooth HID descriptor captured in its documentation; attribution retained through the toolkit. See the upstream project's licensing files.
- [Crazyawk/8bitdo-ultimate2c-macos-rumble](https://github.com/Crazyawk/8bitdo-ultimate2c-macos-rumble) — MIT. Bluetooth output callback and bootloader identity research. Reference.
- [Linux HID sources](https://github.com/torvalds/linux/tree/master/drivers/hid) — HID report handling, Consumer usages and Microsoft rumble protocol. Reference; no Linux source is distributed here.
- [Bluetooth HID over GATT Profile](https://www.bluetooth.com/wp-content/uploads/Files/Specification/HTML/HOGP_v1.0/out/en/index-en.html) — Report Reference and ATT notification format. Reference.
- [Telink TC32 tools](https://github.com/flyskywhy/tc32/tree/8ec375bb95ef63b6d0a4b18008913c03e7928710/bin) — assembler/linker/objcopy used for the media overlay; tool executables are not included. Their upstream licensing applies separately.

## Firmware inputs

Vendor firmware belongs to 8BitDo and is not covered by this repository's GPL license. `prepare.py` downloads the following exact stock files and verifies SHA-256 before applying patches. Stock files and generated vendor images are excluded from Git.

| Device | Version | SHA-256 |
|---|---|---|
| Controller | 1.09 | `87349e603bb92d6ae9ff6defb6f32b10de2f2d3252fe4e442fa7993f982f2a5a` |
| Receiver | 1.03 | `e6dd2565e200e647e47982f42eb88ecae99d34ab1e1ab2018b49a2ce5f91a1d9` |

- [Controller stock download](http://dl.8bitdo.com:8080/firmwareFile/upload/3652c29e-7b6c-4521-9426-abf153e7298b.dat)
- [Receiver stock download](http://dl.8bitdo.com:8080/firmwareFile/upload/8c7285c9-e169-4f22-8e3b-928d08599151.dat)

## Toolchain hashes

Pinned TC32 revision: `8ec375bb95ef63b6d0a4b18008913c03e7928710`.

| Tool | SHA-256 |
|---|---|
| tc32-elf-as | `4787d1e6ee1284439a470ca9bb9802dd892f2d86a575bc38ce6ffd5cc52ce4e1` |
| tc32-elf-ld | `6a5105f48b9823a1447459dcb6dcb74b393c5bc4884657ee16210409243598b3` |
| tc32-elf-objcopy | `c5af19533455fba5f23b1bdece73af461213a90ac92d6db1250173d574283a9b` |

The patch builder and manifest record the generated firmware hashes. Original upstream source, license identifiers and credits are retained. Local source is GPL-3.0-or-later.
