#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Download pinned stock images and apply the checked firmware patches."""
import hashlib, json, os, pathlib, struct, tempfile, urllib.request, zlib
ROOT = pathlib.Path(__file__).resolve().parent
STOCK = {'controller': ('1.09', 74780, 'http://dl.8bitdo.com:8080/firmwareFile/upload/3652c29e-7b6c-4521-9426-abf153e7298b.dat'), 'dongle': ('1.03', 40988, 'http://dl.8bitdo.com:8080/firmwareFile/upload/8c7285c9-e169-4f22-8e3b-928d08599151.dat')}

def sha(data): return hashlib.sha256(data).hexdigest()

def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=path.name+'.', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as out: out.write(data); out.flush(); os.fsync(out.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name): os.unlink(name)

def prepare(root=ROOT):
    manifest = json.loads((root/'firmware/manifest.json').read_text())
    pending = []
    for kind, (version, size, url) in STOCK.items():
        info = manifest['devices'][kind]; path = root/'stock'/f'{kind}-{version}.dat'
        if path.exists(): dat = path.read_bytes()
        else:
            print(f'Downloading {kind} {version}...', flush=True)
            with urllib.request.urlopen(url, timeout=30) as response: dat = response.read(size+1)
        if len(dat) != size or sha(dat) != info['stock_dat_sha256']: raise ValueError(f'{kind}: stock size/SHA256 mismatch')
        original = dat[28:]
        if sha(original) != info['stock_payload_sha256']: raise ValueError(f'{kind}: payload SHA256 mismatch')
        raw = bytearray(original.ljust(0x13000 if kind == 'controller' else 0xa000, b'\xff'))
        occupied = set()
        for edit in info['edits']:
            offset = int(edit['address'],16)-0x6000; n = edit['size']; data = bytes.fromhex(edit['after'])
            if offset < 0 or n != len(data) or offset+n > len(raw) or occupied.intersection(range(offset,offset+n)):
                raise ValueError(f'{kind}: invalid or overlapping edit')
            if sha(raw[offset:offset+n]) != edit['before_sha256']: raise ValueError(f'{kind}: edit source mismatch')
            raw[offset:offset+n] = data; occupied.update(range(offset,offset+n))
        swapped = bytearray(raw); start = int(info['symbols']['media_usage'],16)-0x6000
        for old,new in [(bytes.fromhex('b5a2'),bytes.fromhex('b6a2')),(bytes.fromhex('b6a2'),bytes.fromhex('b5a2'))]:
            positions = [i for i in range(start,start+32,2) if raw[i:i+2] == old]
            if len(positions) != 1: raise ValueError(f'{kind}: media instruction mismatch')
            swapped[positions[0]:positions[0]+2] = new
        crc_size = struct.unpack_from('<I',raw,24)[0]
        if not 28 <= crc_size <= len(raw): raise ValueError(f'{kind}: invalid CRC range')
        struct.pack_into('<I',swapped,crc_size-4,~zlib.crc32(swapped[:crc_size-4])&0xffffffff)
        for suffix,data in [('',raw),('-swap',swapped)]:
            for ext,body in [('bin',bytes(data)),('dat',dat[:28]+bytes(data))]:
                name = f'{kind}-{version}-linux{suffix}.{ext}'
                if name not in info['outputs']: continue
                spec = info['outputs'][name]
                if len(body) != spec['size'] or sha(body) != spec['sha256']: raise ValueError(f'{name}: output mismatch')
                pending.append((root/'firmware'/name,body))
        pending.append((path,dat))
    for path,data in pending: save(path,data)
    print('Firmware files prepared.')

if __name__ == '__main__': prepare()
