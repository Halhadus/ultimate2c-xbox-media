#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Pinned stock + upstream Xbox/rumble recipes + native media overlay."""
import argparse, hashlib, json, pathlib, struct, subprocess, sys, zlib
from elf import elf_symbols
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'upstream'))
from u2c_customfw.firmware import recipes
STOCK_SHA = '87349e603bb92d6ae9ff6defb6f32b10de2f2d3252fe4e442fa7993f982f2a5a'
KEYS = ['bt_xbox', 'bt_rumble', 'bt_rumble_long']

def sha(data): return hashlib.sha256(data).hexdigest()

def build(stock_dir, tools):
    dat = (stock_dir / 'controller-1.09.dat').read_bytes()
    if sha(dat) != STOCK_SHA: raise ValueError('Unsupported stock controller hash')
    original = dat[28:].ljust(0x13000, b'\xff')
    raw = bytearray(recipes.build(dat[28:], KEYS)); baseline_sha = sha(raw)
    if raw[0x18400-0x6000:0x18404-0x6000] != b'\xff'*4: raise ValueError('Optional ring dispatch sentinel is not blank')
    elf = ROOT / 'src/controller.elf'
    subprocess.run([str(tools/'tc32-elf-as'), '-I', str(ROOT/'src'), str(ROOT/'src/controller.s'), '-o', str(elf.with_suffix('.o'))], check=True)
    subprocess.run([str(tools/'tc32-elf-ld'), '-T', str(ROOT/'src/controller.ld'), str(elf.with_suffix('.o')), '-o', str(elf)], check=True)
    symbols = elf_symbols(elf)
    def section(name):
        p = ROOT/'src'/f'controller-{name[1:]}.bin'
        subprocess.run([str(tools/'tc32-elf-objcopy'), '-O', 'binary', '--only-section='+name, str(elf), str(p)], check=True)
        return p.read_bytes()
    overlays = []
    def edit(addr, old, new, label):
        off = addr-0x6000
        if len(old) != len(new) or bytes(raw[off:off+len(old)]) != old: raise ValueError(f'{label}: mismatch at {addr:#x}')
        raw[off:off+len(new)] = new
        overlays.append({'address':hex(addr),'size':len(new),'label':label,'before_sha256':sha(old),'after':new.hex()})
    code = section('.code')+section('.ble_data')
    if 0x18404+len(code) > 0x19000: raise ValueError('Media overlay exceeds application erase window')
    edit(0x18404,b'\xff'*len(code),code,'Native media overlay and combined Xbox/Consumer report map')
    edit(0xc910,bytes.fromhex('ff974a9d'),section('.scan_hook'),'Suppress onboard paddle aliases')
    edit(0xa45c,bytes.fromhex('04908c9f'),section('.usb_hook'),'USB native media hook')
    edit(0xa2e4,bytes.fromhex('0190109b'),section('.bt_hook'),'Bluetooth Consumer + Xbox input hook')
    edit(0x176c6,b'\x03',b'\x01','Consumer Report Reference permission')
    edit(0x176d0,struct.pack('<I',0x842e10),struct.pack('<I',symbols['ble_report_ref']),'Consumer Report Reference pointer')
    edit(0x177a0,struct.pack('<I',283),struct.pack('<I',symbols['ble_report_ref']-symbols['ble_report_map']),'Combined HID map length')
    edit(0x177a8,struct.pack('<I',0x18274),struct.pack('<I',symbols['ble_report_map']),'Combined HID map pointer')
    size=struct.unpack_from('<I',raw,24)[0]
    edit(0x6000+size-4,bytes(raw[size-4:size]),struct.pack('<I',~zlib.crc32(raw[:size-4])&0xffffffff),'Vendor internal CRC32')
    outputs={}
    for suffix, data in [('',raw),('-swap',bytearray(raw))]:
        if suffix:
            for old,new in [(bytes.fromhex('b5a2'),bytes.fromhex('b6a2')),(bytes.fromhex('b6a2'),bytes.fromhex('b5a2'))]:
                off=bytes(raw).index(old,0x18404-0x6000,0x18404-0x6000+len(code));data[off:off+2]=new
            struct.pack_into('<I',data,size-4,~zlib.crc32(data[:size-4])&0xffffffff)
        name=f'controller-1.09-linux{suffix}.bin';(ROOT/'firmware'/name).write_bytes(data)
        outputs[name]={'size':len(data),'sha256':sha(data)}
    changes=[];i=0
    while i<len(raw):
        if raw[i]==original[i]:i+=1;continue
        start=i
        while i<len(raw) and raw[i]!=original[i]:i+=1
        changes.append({'address':hex(start+0x6000),'size':i-start,'before_sha256':sha(original[start:i]),'after':raw[start:i].hex()})
    manifest=json.loads((ROOT/'firmware/manifest.json').read_text())
    manifest.update({'format':2,'scope':'Xbox BLE rumble and media controls','upstream_recipes':KEYS,'vendor_crc_coverage_end_exclusive':hex(0x6000+size)})
    manifest['devices']['controller']={'stock_version':'1.09','stock_dat_sha256':STOCK_SHA,'stock_payload_sha256':sha(dat[28:]),'upstream_baseline_sha256':baseline_sha,'outputs':outputs,'edits':changes,'media_overlay_edits':overlays,'changed_byte_count':sum(x['size'] for x in changes),'symbols':{k:hex(v) for k,v in symbols.items() if k in {'scan_hook','usb_hook','bt_hook','media_send','media_usage','ble_report_map','ble_report_ref'}},'accepted_previous_bank_sha256':json.loads((ROOT/'src/accepted_previous.json').read_text())['controller']}
    (ROOT/'firmware/manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    print(f'Built controller firmware, overlay {len(code)} bytes.')

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--stock',type=pathlib.Path,required=True);p.add_argument('--tools',type=pathlib.Path,required=True)
    a=p.parse_args();build(a.stock.resolve(),a.tools.resolve())
