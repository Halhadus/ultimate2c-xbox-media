#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Linux-only, explicit-target backup/plan/flash/restore for this package."""
import argparse, hashlib, json, os, pathlib, select, sys, time
ROOT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'upstream'))
from u2c_customfw.ops import devices, probe, dongle
from u2c_customfw.protocol import app, boot
from u2c_customfw.transport import open_channel as upstream_open
from u2c_customfw.transport.hidraw import HidrawChannel

SPECS = {'controller': {'size': 0x80000, 'end': 0x19000, 'payload': 0x12400, 'version': '1.09'}, 'dongle': {'size': 0x20000, 'end': 0x10000, 'payload': 0xa000, 'version': '1.03'}}

class BootChannel(HidrawChannel):
    """Unnumbered HID reports need a zero prefix on Linux write(), not on USB wire."""
    def xfer(self, report, timeout=0.5, accept=None):
        if len(report) != 64: raise ValueError('Boot protocol requires 64 data bytes')
        # Descriptor of these bootloaders has no Report ID item. The hidraw
        # transport consumes this leading zero; firmware receives exactly 64 bytes.
        data = b'\0' + report
        if os.write(self.fd, data) != len(data): raise OSError('Short bootloader write')
        until = time.monotonic() + timeout
        while time.monotonic() < until:
            ready, _, _ = select.select([self.fd], [], [], max(0, until - time.monotonic()))
            if not ready: return None
            response = os.read(self.fd, 4096)
            if report[1] == 5 and len(response) < 18 + int.from_bytes(report[9:13], 'little'): continue
            if response and (accept is None or accept(response)): return response
        return None

def channel(info, rid):
    return BootChannel(info, 0) if info.product == 0x3208 else upstream_open(info, rid)

def pick(target):
    found = [f for f in devices.find() if f.mode in ('cable', 'cable_360', 'dongle', 'dongle_paired', 'boot')]
    if len(found) != 1: raise RuntimeError('Connect exactly one USB controller OR idle dongle; unplug the other.')
    f = found[0]
    if f.mode == 'dongle_paired': raise RuntimeError('Turn controller off; receiver must be idle.')
    ch = channel(f.info, 0 if f.mode == 'boot' else 0x81)
    try:
        if f.mode == 'boot': kind = boot.kind(ch)
        elif f.mode == 'dongle': kind = 'dongle'
        else:
            # Read-only requests; unlike open_session(), never unprotect flash.
            ch.xfer(app.SESSION_START, 0.5)
            probe.check_not_dongle(ch); kind = 'controller'
        if kind != target: raise RuntimeError(f'Target mismatch: requested {target}, detected {kind}')
        return f, ch
    except BaseException: ch.close(); raise

def read(ch, mode, a, n):
    return probe._read(ch, mode, a, n)

def progress(label, done, total):
    percent = done * 100 // total
    if percent != getattr(progress, 'last', None) and percent % 10 == 0:
        print(f'{label}: {percent}%', flush=True); progress.last = percent

def backup(target, output):
    spec = SPECS[target]; f, ch = pick(target)
    try:
        a = read(ch, f.mode, 0, spec['size']); print('Backup pass 1 complete', flush=True)
        b = read(ch, f.mode, 0, spec['size'])
        if a != b: raise RuntimeError('Backup reads differ; no backup accepted')
    finally: ch.close()
    output.parent.mkdir(parents=True, exist_ok=True)
    # Refuse to overwrite an existing recovery file.
    with os.fdopen(os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as out: out.write(a); out.flush(); os.fsync(out.fileno())
    meta = {'target': target, 'size': len(a), 'sha256': hashlib.sha256(a).hexdigest()}
    with output.with_suffix(output.suffix + '.json').open('x') as out: json.dump(meta, out, indent=2)
    print(f'Backup: {output}\nSHA256: {meta["sha256"]}')

def load_backup(path, target):
    b = path.read_bytes(); meta = json.loads(path.with_suffix(path.suffix + '.json').read_text())
    if len(b) != SPECS[target]['size'] or meta['target'] != target or meta['sha256'] != hashlib.sha256(b).hexdigest(): raise RuntimeError('Backup size/target/SHA256 mismatch')
    return b

def same_unit(ch, mode, target, backup):
    if read(ch, mode, 0, 0x6000) != backup[:0x6000]: raise RuntimeError('Bootloader differs from backup')
    if target == 'controller':
        from u2c_customfw.firmware.image import same_unit as same_address
        if not same_address(read(ch, mode, 0x76000, 0x1000), backup[0x76000:0x77000]): raise RuntimeError('Controller address/calibration differs from backup')
        if probe.pending_update(ch, mode): raise RuntimeError('Pending controller update; restart normally before retrying')
    else:
        if read(ch, mode, 0x1e000, 0x40) != backup[0x1e000:0x1e040]: raise RuntimeError('Dongle calibration differs from backup')
        if dongle.staged(read(ch, mode, 0x12000, 0x24)): raise RuntimeError('Dongle has pending update; restart normally before retrying')

def expected_bank(target, swap=False):
    spec = SPECS[target]; manifest = json.loads((ROOT / 'firmware/manifest.json').read_text())['devices'][target]
    name = f'{target}-{spec["version"]}-linux{"-swap" if swap else ""}.bin'; payload = (ROOT / 'firmware' / name).read_bytes()
    if hashlib.sha256(payload).hexdigest() != manifest['outputs'][name]['sha256'] or len(payload) not in (spec['payload'], spec['end'] - 0x6000): raise RuntimeError('Package firmware hash/length mismatch')
    return payload.ljust(spec['end'] - 0x6000, b'\xff'), manifest

def change(args):
    target = args.target; spec = SPECS[target]; b = load_backup(args.backup, target)
    end = spec['end']; package, manifest = expected_bank(target, args.swap_media)
    if args.command == 'restore': new = b[0x6000:end]
    elif args.stock: new = (ROOT / 'stock' / f'{target}-{spec["version"]}.dat').read_bytes()[28:].ljust(end - 0x6000, b'\xff')
    else: new = package
    if args.command == 'restore' and not args.stock:
        import struct, zlib
        size = struct.unpack_from('<I', new, 0x18)[0]
        if new[8:12] != b'KNLT' or not 4 <= size <= len(new) or struct.unpack_from('<I', new, size-4)[0] != (~zlib.crc32(new[:size-4]) & 0xffffffff):
            raise RuntimeError('Backup app layout/CRC does not fit this target window; no erase sent. Full backup retained.')
    stock = (ROOT / 'stock' / f'{target}-{spec["version"]}.dat').read_bytes()
    if hashlib.sha256(stock).hexdigest() != manifest['stock_dat_sha256']: raise RuntimeError('Stock firmware hash mismatch')
    stock_bank = stock[28:].ljust(end - 0x6000, b'\xff')
    f, ch = pick(target)
    try:
        same_unit(ch, f.mode, target, b)
        current = read(ch, f.mode, 0x6000, end - 0x6000)
        if args.command != 'restore' and current not in (stock_bank, expected_bank(target)[0], expected_bank(target, True)[0]) and hashlib.sha256(current).hexdigest() not in manifest.get('accepted_previous_bank_sha256', []):
            raise RuntimeError(f'Unsupported current firmware; requires exact stock {spec["version"]} or this package. Nothing erased. Use restore --stock to install pinned stock, then flash.')
        if args.stock: new = stock_bank
        print(f'{target}: app 0x6000..{end:#x}, {sum(a != c for a,c in zip(current,new))} changed bytes; SHA256 {hashlib.sha256(new).hexdigest()}', flush=True)
        if not args.write: print('PLAN ONLY; add --write to apply.'); return
        if current == new: print('Already installed.'); return
        if target == 'dongle':
            ch.close(); ch = None
            dongle.apply(devices.find, channel, b, new, progress)
            print('Dongle firmware written and read back.'); return
        if f.mode != 'boot':
            raise RuntimeError('Controller flash requires manual boot mode: power off, hold LB+RB, connect USB, repeat command. No erase sent.')
        # Keep first chunk (application header) erased until body verification.
        boot.erase(ch, 0x6000, end - 0x6000)
        for addr in range(0x6000 + boot.CHUNK, end, boot.CHUNK):
            block = new[addr - 0x6000:min(addr + boot.CHUNK, end) - 0x6000]
            if block != b'\xff' * len(block): boot.write_chunk(ch, addr, spec['payload'], block)
            progress('write', addr - 0x6000 + len(block), end - 0x6000)
        if boot.read(ch, 0x6000 + boot.CHUNK, len(new) - boot.CHUNK) != new[boot.CHUNK:]: raise RuntimeError('Body readback mismatch; header stays erased. Retry in boot mode.')
        boot.write_chunk(ch, 0x6000, spec['payload'], new[:boot.CHUNK])
        if boot.read(ch, 0x6000, len(new)) != new: raise RuntimeError('Full readback mismatch; retry in boot mode')
        # Prove the protected data still matches after this operation.
        same_unit(ch, 'boot', target, b)
        print('Verified. Unplug USB; power on normally.')
    finally:
        if ch: ch.close()

def main():
    p = argparse.ArgumentParser(description=__doc__); sub = p.add_subparsers(dest='command', required=True)
    sub.add_parser('inspect')
    b = sub.add_parser('backup'); b.add_argument('--target', choices=SPECS, required=True); b.add_argument('--output', type=pathlib.Path, required=True)
    for name in ('flash', 'restore'):
        q = sub.add_parser(name); q.add_argument('--target', choices=SPECS, required=True); q.add_argument('--backup', type=pathlib.Path, required=True); q.add_argument('--write', action='store_true'); q.add_argument('--swap-media', action='store_true');
        if name == 'restore': q.add_argument('--stock', action='store_true')
    a = p.parse_args(); a.stock = getattr(a, 'stock', False)
    try:
        if a.command == 'inspect':
            for f in devices.find():
                print(f'{f.mode}: {f.info.vendor:04x}:{f.info.product:04x} {f.info.handle} {f.info.name}')
                if f.mode in ('cable', 'cable_360', 'dongle', 'boot'):
                    target = 'dongle' if f.mode == 'dongle' else 'controller'
                    if f.mode == 'boot':
                        ch = channel(f.info, 0)
                        try: print('  boot identity:', boot.kind(ch))
                        finally: ch.close()
                    else:
                        try:
                            _, ch = pick(target)
                            try:
                                data = read(ch, f.mode, 0x6000, SPECS[target]['payload'])
                                manifest = json.loads((ROOT / 'firmware/manifest.json').read_text())['devices'][target]
                                sha = hashlib.sha256(data).hexdigest(); print('  app SHA256:', sha)
                                print('  firmware:', manifest['stock_version'] if sha == manifest['stock_payload_sha256'] else 'modified/other; flash will check exact bytes')
                            finally: ch.close()
                        except RuntimeError as e: print(' ', e)
        elif a.command == 'backup': backup(a.target, a.output)
        else: change(a)
    except (Exception, KeyboardInterrupt) as e:
        print(f'ERROR: {e or "Interrupted"}', file=sys.stderr); return 1
    return 0
if __name__ == '__main__': sys.exit(main())
