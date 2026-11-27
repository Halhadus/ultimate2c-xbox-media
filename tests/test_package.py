# SPDX-License-Identifier: GPL-3.0-or-later
import hashlib, importlib.util, json, pathlib, struct, sys, unittest, zlib
from unittest import mock
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'upstream'), str(ROOT / 'tests')]
from tc32 import Controller
import u2c

def load(kind='controller'):
    v = '1.09' if kind == 'controller' else '1.03'
    return (ROOT / 'firmware' / f'{kind}-{v}-linux.bin').read_bytes()

def entry(kind, name):
    return int(json.loads((ROOT/'firmware/manifest.json').read_text())['devices'][kind]['symbols'][name],16)

class Bus(Controller):
    def __init__(self, img):
        super().__init__(img); self.writes = []; self.hooks = {}; self.calls = []; self.wr8(0x8434ec,1)
    def wr8(self, a, v):
        super().wr8(a, v)
        if hasattr(self, 'writes'): self.writes.append((a, v & 255))
    def packet(self): return [v for a,v in self.writes if a == 0x80011a]
    def send(self, where, value, busy=False):
        self.wr32(0x800122, int(busy)); self.writes.clear(); self.call(where, value)

class FirmwareTests(unittest.TestCase):
    def test_hashes_crc_and_exact_edit_boundaries(self):
        manifest = json.loads((ROOT / 'firmware/manifest.json').read_text())
        for kind, info in manifest['devices'].items():
            original = (ROOT / 'stock' / f'{kind}-{info["stock_version"]}.dat').read_bytes()[28:]
            modified = load(kind); original = original.ljust(len(modified), b"\xff"); rebuilt = bytearray(original)
            for e in info['edits']:
                a = int(e['address'], 16) - 0x6000; n = e['size']
                self.assertEqual(hashlib.sha256(original[a:a+n]).hexdigest(),e['before_sha256'])
                rebuilt[a:a+n] = bytes.fromhex(e['after'])
            self.assertEqual(bytes(rebuilt), modified)
            n = struct.unpack_from('<I', modified, 24)[0]
            self.assertEqual(struct.unpack_from('<I', modified, n-4)[0], ~zlib.crc32(modified[:n-4]) & 0xffffffff)
            for name, spec in info['outputs'].items():
                raw = (ROOT / 'firmware' / name).read_bytes()
                self.assertEqual(hashlib.sha256(raw).hexdigest(), spec['sha256']); self.assertEqual(len(raw), spec['size'])
    def test_native_consumer_media_and_busy(self):
        for kind, where in [('controller',entry('controller','media_send')),('dongle',entry('dongle','media_send'))]:
            for bits, expected in [(0,0),(1,0xb5),(2,0xb6),(3,0),(0xff,0)]:
                b=Bus(load(kind)); b.send(where,bits); self.assertEqual(b.packet(),[2,expected,0])
                self.assertEqual(b.ram[0x800112],0); self.assertEqual(b.ram[0x800122],1)
            b.send(where,2,True); self.assertEqual(b.packet(),[])
    def test_usb_hook_personality_and_preservation(self):
        for configured, mode, expected in [(2,0,[2,0xb6,0]),(0,0,[]),(2,1,[])]:
            b=Bus(load()); b.wr8(0x8434d9,configured); b.wr8(0x842e38,mode); b.wr32(0x84344c,1<<26)
            b.hooks[0xf378]=lambda r: b.calls.append('usb')
            b.call(entry('controller','usb_hook')); self.assertEqual(b.packet(),expected); self.assertEqual(b.calls,['usb'])
    def test_dongle_preserves_original_send_arguments(self):
        b=Bus(load('dongle')); ptr=0x845100
        # Run the emitted wrapper reached from 0x74c8; it reads r4,
        # which the interpreter seeds with 0x44444444 for ABI checking.
        b.wr8(0x44444444+6,4)
        b.hooks[0x7288]=lambda r: b.calls.append(tuple(r[:4]))
        b.call(entry('dongle','dongle_hook'),0x845200,19,0,123)
        self.assertEqual(b.packet(),[2,0xb6,0]); self.assertEqual(b.calls,[(0x845200,19,0,123)])
    def test_scan_masks_alias_inputs_restores_paddles(self):
        b=Bus(load()); addr=0x845100; word=(1<<26)|(1<<25)|0x2010; b.wr32(addr,word)
        def scan(r):
            self.assertEqual(b.rd(r[0],4),0x2010)
            self.assertEqual(r[1:3],[0x845200,0x845204]); b.wr32(r[0],0x2011)
        b.hooks[0xc3a8]=scan; b.call(entry('controller','scan_hook'),addr,0x845200,0x845204)
        self.assertEqual(b.rd(addr,4),word|1)
    def test_xbox_identity_native_output_and_ring_sentinel(self):
        raw=load();at=lambda a,n:raw[a-0x6000:a-0x6000+n]
        self.assertEqual(at(0x173c0,7),bytes.fromhex('025e04130b0905'))
        self.assertEqual(at(0x18098,2),b'\3\2');self.assertEqual(at(0x18400,4),b'\xff'*4)
        self.assertNotEqual(int.from_bytes(at(0x17764,4),'little'),0)
        self.assertEqual(len(raw),0x13000)


class LinuxTests(unittest.TestCase):
    def test_boot_hidraw_zero_prefix_and_readback(self):
        ch=object.__new__(u2c.BootChannel);ch.fd=10; report=bytes([5])+bytes(63)
        with mock.patch.object(os_mod:=u2c.os,'write',return_value=65) as w, mock.patch.object(u2c.select,'select',return_value=([10],[],[])), mock.patch.object(os_mod,'read',return_value=b'reply'):
            self.assertEqual(ch.xfer(report),b'reply');w.assert_called_once_with(10,b'\0'+report)
    def test_flash_rejects_bad_package_or_backup(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p=pathlib.Path(d)/'backup.bin'; p.write_bytes(bytes(10));p.with_suffix('.bin.json').write_text(json.dumps({'target':'controller','sha256':'bad'}))
            with self.assertRaises(RuntimeError): u2c.load_backup(p,'controller')
        data,m=u2c.expected_bank('controller');self.assertEqual(len(data),0x13000)



class FlashDevice:
    def __init__(self, data, target, fail_write=None):
        self.data=bytearray(data); self.target=target; self.commands=[];self.written=[];self.fail_write=fail_write
    def close(self):pass
    def xfer(self, req, timeout=0.5, accept=None):
        cmd=int.from_bytes(req[1:3],'little');addr=int.from_bytes(req[13:17],'little');param=int.from_bytes(req[9:13],'little');n=int.from_bytes(req[5:7],'little')
        self.commands.append((cmd,addr,param));reply=bytearray(64);reply[1]=5;reply[4]=cmd;reply[14:18]=req[13:17]
        if cmd==5:
            reply[6:8]=param.to_bytes(2,'little');reply[18:18+param]=self.data[addr:addr+param]
        elif cmd==8:
            reply[6:8]=b'\2\0';reply[18:20]=(0x301b if self.target=='controller' else 0x301c).to_bytes(2,'little')
        elif cmd==4:
            assert 0x6000<=addr<addr+param<=u2c.SPECS[self.target]['end'];self.data[addr:addr+param]=b'\xff'*param
        elif cmd==3:
            assert 0x6000<=addr<addr+n<=u2c.SPECS[self.target]['end']
            assert boot_crc(req[17:17+n])==int.from_bytes(req[7:9],'little')
            if self.fail_write is not None and len(self.written)>=self.fail_write:raise OSError('Injected power loss')
            self.written.append((addr,n));self.data[addr:addr+n]=req[17:17+n]
        if accept is not None:assert accept(bytes(reply))
        return bytes(reply)

def boot_crc(b):
    from u2c_customfw.protocol.boot import crc16
    return crc16(b)

class FlashTests(unittest.TestCase):
    def exercise(self,target,write,fail=None):
        import tempfile,contextlib,io,types
        spec=u2c.SPECS[target];data=bytearray(b'\xff'*spec['size']);stock=(ROOT/'stock'/f'{target}-{spec["version"]}.dat').read_bytes()[28:]
        data[0x6000:0x6000+len(stock)]=stock;device=FlashDevice(data,target,fail)
        with tempfile.TemporaryDirectory() as d:
            path=pathlib.Path(d)/'backup.bin';path.write_bytes(data);path.with_suffix('.bin.json').write_text(json.dumps({'target':target,'sha256':hashlib.sha256(data).hexdigest()}))
            args=types.SimpleNamespace(target=target,backup=path,command='flash',stock=False,write=write,swap_media=False)
            found=types.SimpleNamespace(mode='boot',info=mock.Mock())
            with mock.patch.object(u2c,'pick',return_value=(found,device)),mock.patch.object(u2c.devices,'find',return_value=[found]),mock.patch.object(u2c,'channel',return_value=device),mock.patch.object(u2c.dongle,'_wait',return_value=None),contextlib.redirect_stdout(io.StringIO()):
                if fail is None:u2c.change(args)
                else:
                    with self.assertRaises(OSError):u2c.change(args)
        return bytes(data),device
    def test_controller_full_protocol_write_readback_and_protected_ranges(self):
        old,d=self.exercise('controller',True);end=u2c.SPECS['controller']['end']
        self.assertEqual(d.data[0x6000:end],u2c.expected_bank('controller')[0]);self.assertEqual(d.data[:0x6000],old[:0x6000]);self.assertEqual(d.data[end:],old[end:]);self.assertEqual(d.written[-1][0],0x6000)
    def test_dongle_full_protocol_write_readback_and_protected_ranges(self):
        old,d=self.exercise('dongle',True);end=u2c.SPECS['dongle']['end']
        self.assertEqual(d.data[0x6000:end],u2c.expected_bank('dongle')[0]);self.assertEqual(d.data[:0x6000],old[:0x6000]);self.assertEqual(d.data[end:],old[end:]);self.assertEqual(d.written[-1][0],0x6000)
    def test_plan_never_erases_writes_or_restarts(self):
        for target in u2c.SPECS:
            old,d=self.exercise(target,False);self.assertEqual(bytes(d.data),old);self.assertTrue(all(cmd==5 for cmd,_,_ in d.commands))
    def test_controller_interruption_keeps_header_erased(self):
        old,d=self.exercise('controller',True,3);self.assertEqual(d.data[0x6000:0x6000+46],b'\xff'*46);self.assertEqual(d.data[:0x6000],old[:0x6000]);self.assertEqual(d.data[0x19000:],old[0x19000:])

class IntegrationFirmwareTests(unittest.TestCase):
    def configured(self, word, lt=0, rt=0):
        b=Bus(load());ptr=0x845100;b.wr32(ptr,word);b.wr8(ptr+4,lt);b.wr8(ptr+5,rt)
        table=[(13,13),(12,12),(4,4),(5,5),(10,10),(11,11),(14,14),(15,15),(1,1),(2,2),(25,1),(26,2)]
        for i,(src,dest) in enumerate(table):
            data=struct.pack('<II',1<<src,1<<dest)+bytes([0,0,0,int(i>=10),0])
            for j,v in enumerate(data):b.wr8(0x843874+i*13+j,v)
        return b,ptr
    def test_real_stock_scan_aliases_suppressed_normal_buttons_triggers_preserved(self):
        for word in [0]+[1<<i for i in range(14)]+[0x2010,0x3fff]:
            for lt,rt in [(0,0),(255,0),(0,255),(255,255)]:
                baseline,p=self.configured(word,lt,rt);baseline.call(0xc3a8,p,p+4,p+5)
                expected=baseline.rd(p,4)
                for paddles in (1<<25,1<<26,3<<25):
                    fixed,p=self.configured(word|paddles,lt,rt);fixed.call(entry('controller','scan_hook'),p,p+4,p+5)
                    self.assertEqual(fixed.rd(p,4),expected|paddles)
                    self.assertEqual((fixed.rd8(p+4),fixed.rd8(p+5)),(baseline.rd8(p+4),baseline.rd8(p+5)))
        stock,p=self.configured((1<<25)|(1<<26)|0x2000);stock.call(0xc3a8,p,p+4,p+5);self.assertEqual(stock.rd(p,4),0x2006)
    def test_bluetooth_scan_suppresses_onboard_aliases_and_resets_media_state(self):
        word=(1<<25)|(1<<26)|0x2000
        fixed,p=self.configured(word);fixed.wr8(0x8434ec,0);fixed.wr8(0x8436bc,0);fixed.wr(0x843170,0xb6,2)
        fixed.call(entry('controller','scan_hook'),p,p+4,p+5)
        self.assertEqual(fixed.rd(p,4),word);self.assertEqual(fixed.rd(0x843170,2),0)
    def test_rf_transport_retains_physical_paddles_without_aliases(self):
        for flag,mode_bit in [(1,0),(0,1<<28)]:
            word=(1<<25)|(1<<26)|0x2000|mode_bit
            fixed,p=self.configured(word);fixed.wr8(0x8434ec,0);fixed.wr8(0x843468,flag);fixed.call(entry('controller','scan_hook'),p,p+4,p+5)
            self.assertEqual(fixed.rd(p,4),word)
    def test_swap_variants_native_media_and_crc(self):
        for kind,where in [('controller',entry('controller','media_send')),('dongle',entry('dongle','media_send'))]:
            version='1.09' if kind=='controller' else '1.03';raw=(ROOT/'firmware'/f'{kind}-{version}-linux-swap.bin').read_bytes()
            b=Bus(raw);b.send(where,2);self.assertEqual(b.packet(),[2,0xb5,0]);b.send(where,1);self.assertEqual(b.packet(),[2,0xb6,0])
            n=struct.unpack_from('<I',raw,24)[0];self.assertEqual(struct.unpack_from('<I',raw,n-4)[0],~zlib.crc32(raw[:n-4])&0xffffffff)
    def test_callsite_instructions_reach_wrapper_symbols(self):
        from tc32 import TC32_TO_THUMB
        for kind,sites in [('controller',[(0xc910,entry('controller','scan_hook')),(0xa45c,entry('controller','usb_hook')),(0xa2e4,entry('controller','bt_hook'))]),('dongle',[(0x74c8,entry('dongle','dongle_hook'))])]:
            raw=load(kind)
            for at,dest in sites:
                a,b=struct.unpack_from('<HH',raw,at-0x6000);a=(TC32_TO_THUMB[a>>12]<<12)|(a&4095);b=(TC32_TO_THUMB[b>>12]<<12)|(b&4095)
                off=(a&2047)<<12|(b&2047)<<1;actual=at+4+off-(off&(1<<22))*2
                self.assertEqual(actual,dest)


class BluetoothTests(unittest.TestCase):
    def bus(self,word=0,subscribed=1,status=0,stock=False):
        b=Bus((ROOT/'stock/controller-1.09.dat').read_bytes()[28:] if stock else load())
        b.wr32(0x84342c,word);b.wr32(0x84344c,word);b.wr(0x843164,subscribed,2)
        b.wr8(0x8436bc,1);b.notifications=[];b.notify_status=status
        for a,v in [(0x8433ec,0x7f00),(0x8433f6,0x7f00),(0x8433e4,0x7f00),(0x8433e6,0x7f00),(0x8433e8,65),(0x84340e,125)]:b.wr(a,v,2)
        def copy(r):
            raw=bytes(b.rd8(r[1]+i) for i in range(r[2]))
            for i,v in enumerate(raw):b.wr8(r[0]+i,v)
        def notify(r):
            b.notifications.append((r[0],r[1],bytes(b.rd8(r[2]+i) for i in range(r[3]))))
            r[0]=b.notify_status if r[1]==0x19 else 0
        b.hooks[0x1040c]=copy;b.hooks[0x1458c]=notify;b.hooks[0x1abc]=lambda r:None
        return b
    def test_native_ble_media_payload_no_report_id_on_air(self):
        for bits,usage in [(0,0),(1,0xb5),(2,0xb6),(3,0)]:
            b=self.bus(bits<<25);b.wr(0x843170,0x1234,2);b.call(entry('controller','bt_hook'))
            self.assertEqual(b.notifications[0],(0x40,0x19,usage.to_bytes(2,'little')))
            self.assertEqual(b.notifications[1][1],0x1d);self.assertEqual(len(b.notifications[1][2]),16)
            self.assertEqual(b.rd(0x843170,2),usage)
    def test_unsubscribed_and_indication_only_skip_media_keep_gamepad(self):
        for sub in (0,2):
            b=self.bus(1<<26,subscribed=sub);b.call(entry('controller','bt_hook'))
            self.assertEqual([n[1] for n in b.notifications],[0x1d]);self.assertEqual(b.rd(0x843170,2),0)
    def test_held_button_not_resent_release_is_sent(self):
        b=self.bus(1<<26);b.call(entry('controller','bt_hook'));b.call(entry('controller','bt_hook'))
        self.assertEqual([n[1] for n in b.notifications],[0x19,0x1d,0x1d])
        b.wr32(0x84344c,0);b.call(entry('controller','bt_hook'))
        self.assertEqual(b.notifications[-2],(0x40,0x19,b'\0\0'))
    def test_failed_notify_keeps_cache_for_retry(self):
        b=self.bus(1<<26,status=0x85);b.call(entry('controller','bt_hook'))
        self.assertEqual(b.rd(0x843170,2),0);self.assertEqual([n[1] for n in b.notifications],[0x19,0x1d])
        b.notify_status=0;b.call(entry('controller','bt_hook'));self.assertEqual(b.rd(0x843170,2),0xb6)
        self.assertEqual([n[1] for n in b.notifications],[0x19,0x1d,0x19,0x1d])
    def test_actual_gamepad_packer_preserves_normal_controls_omits_paddles(self):
        for word in [0,0x2010,0x3fff]:
            baseline=self.bus(word);baseline.call(0xb908)
            for paddles in [1<<25,1<<26,3<<25]:
                fixed=self.bus(word|paddles);fixed.call(entry('controller','bt_hook'))
                self.assertEqual(fixed.notifications[-1],baseline.notifications[-1])
                self.assertEqual(len(fixed.notifications[-1][2]),16)
    def test_reconnect_resets_cache_then_reports_held_paddle(self):
        b=self.bus(1<<26);b.call(entry('controller','bt_hook'));b.wr8(0x8436bc,0)
        p=0x845100;b.wr32(p,1<<26);b.call(entry('controller','scan_hook'),p,p+4,p+5)
        self.assertEqual(b.rd(0x843170,2),0);b.wr8(0x8436bc,1);b.call(entry('controller','bt_hook'))
        self.assertEqual(b.notifications[-2],(0x40,0x19,b'\xb6\0'))
    def test_gatt_report_reference_descriptor_and_lengths(self):
        b=Bus(load());ref=entry('controller','ble_report_ref');report=entry('controller','ble_report_map')
        self.assertEqual(b.rd(0x176d0,4),ref);self.assertEqual(bytes(b.rd8(ref+i) for i in range(2)),b'\2\1')
        self.assertEqual(b.rd8(0x176c6),1);self.assertEqual(b.rd(0x17698,4),2);self.assertEqual(b.rd(0x176a0,4),0x843170)
        self.assertEqual(b.rd(0x177a8,4),report);self.assertEqual(b.rd(0x177a0,4),ref-report)
        raw=bytes(b.rd8(report+i) for i in range(ref-report));old=(ROOT/'stock/controller-1.09.dat').read_bytes()[28:]
        self.assertEqual(raw[:283],(ROOT/'upstream/u2c_customfw/firmware/blobs/report-map.bin').read_bytes())
        self.assertEqual(raw[283:],bytes.fromhex('05 0c 09 01 a1 01 85 02 65 00 45 00 15 00 25 b6 19 00 29 b6 75 10 95 01 81 00 c0'))
        self.assertLessEqual(ref+2,0x19000)
    def test_swap_variant_applies_to_ble_too(self):
        raw=(ROOT/'firmware/controller-1.09-linux-swap.bin').read_bytes();b=self.bus(1<<26);b.img=raw
        b.call(entry('controller','bt_hook'));self.assertEqual(b.notifications[0],(0x40,0x19,b'\xb5\0'))

class XboxEncodingTests(unittest.TestCase):
    def test_emitted_packer_against_independent_xbox_report_layout(self):
        btn_src=[13,12,32,4,5,32,10,11,32,32,3,0,17,1,2]
        words=[0]+[1<<i for i in range(18)]+[0x3fff,0x3ffff,1<<25,1<<26,3<<25]+[(1<<a)|(1<<b) for a,b in [(9,6),(6,8),(8,7),(7,9)]]
        for word in words:
            for lx,ly,rx,ry,lt,rt in [(0,0,65535,65535,0,255),(65535,65535,0,0,255,0),(32768,12345,43210,32767,63,128)]:
                b=BluetoothTests().bus(word)
                for addr,value in [(0x8433ec,lx),(0x8433f6,ly),(0x8433e4,rx),(0x8433e6,ry),(0x84340e,lt),(0x8433e8,rt)]:b.wr(addr,value,2)
                hats=[(9,6,2),(8,6,4),(8,7,6),(9,7,8)]
                hat=next((v for a,c,v in hats if word&(1<<a) and word&(1<<c)),None)
                if hat is None:hat=next((v for a,v in [(9,1),(6,3),(8,5),(7,7)] if word&(1<<a)),0)
                buttons=sum(1<<i for i,src in enumerate(btn_src) if src<32 and word&(1<<src))
                expected=struct.pack('<6HBHB',65535-lx,ly,65535-rx,ry,(lt<<2)|(lt>>6),(rt<<2)|(rt>>6),hat,buttons,0)
                b.call(0xb908);self.assertEqual(b.notifications,[(0x40,0x1d,expected)])

    def test_media_xbox_and_motor_repeat_share_one_controller_state(self):
        b=BluetoothTests().bus(1<<26);motor=[0,0]
        def drive(r):
            motor[r[1]]=r[0]&255;r[:4]=[0xd0,0xd1,0xd2,0xd3];r[12]=0xdc
        b.hooks[0xf93c]=drive
        def write(strong,weak,duration,loops):
            raw=b'\0\0'+struct.pack('<H',11)+bytes(5)+bytes([3,0,0,strong,weak,duration,0,loops])
            for i,v in enumerate(raw):b.wr8(0x845000+i,v)
            b.call(b.rd(0x17764,4),0x845000)
        write(80,20,2,4);seen=[]
        for ms in range(1,151):
            b.wr32(0x800740,ms*16001);b.call(0xfa68,0,0,0);b.call(0xfaa0)
            if ms==31:b.call(entry('controller','bt_hook'));seen.append(tuple(motor))
            if ms==61:b.wr32(0x84344c,0);b.call(entry('controller','bt_hook'));seen.append(tuple(motor))
        self.assertEqual(seen,[(200,50),(200,50)]);self.assertEqual(motor,[0,0])
        self.assertEqual(b.rd(0x843170,2),0);self.assertEqual(b.rd8(0x8434f3),0)
        self.assertEqual([x[2] for x in b.notifications if x[1]==0x19],[b'\xb6\0',b'\0\0'])


class HIDDescriptorTests(unittest.TestCase):
    def test_report_sizes_consumer_application_and_native_usage_range(self):
        raw=(ROOT/'src/bt-report-map.bin').read_bytes();global_state={};locals_={};apps=[];bits={};fields=[];i=0
        while i<len(raw):
            prefix=raw[i];i+=1;n=(0,1,2,4)[prefix&3];value=int.from_bytes(raw[i:i+n],'little');i+=n
            typ=(prefix>>2)&3;tag=prefix>>4
            if typ==1:global_state[tag]=value
            elif typ==2:locals_[tag]=value
            elif typ==0:
                if tag==10:apps.append((global_state.get(0,0)<<16)|locals_.get(0,0))
                elif tag==12:apps.pop()
                elif tag in (8,9,11):
                    report=global_state.get(8,0);size=global_state.get(7,0)*global_state.get(9,0)
                    key=(tag,report);bits[key]=bits.get(key,0)+size
                    fields.append((tag,report,apps[-1],dict(global_state),dict(locals_)))
                locals_={}
        self.assertEqual(bits[(8,1)],128);self.assertEqual(bits[(9,3)],64);self.assertEqual(bits[(8,2)],16)
        consumer=[f for f in fields if f[0:2]==(8,2)];self.assertEqual(len(consumer),1)
        _,_,app,g,l=consumer[0];self.assertEqual(app,0x000c0001)
        self.assertEqual(g[1],0);self.assertEqual(g[2],0xb6);self.assertEqual(g[6],0)
        self.assertLessEqual(l[1],0xb5);self.assertGreaterEqual(l[2],0xb6)
    def test_single_notification_queue_slot_does_not_starve_gamepad(self):
        b=BluetoothTests().bus(1<<26);budget=[1]
        def notify(r):
            b.notifications.append((r[0],r[1],bytes(b.rd8(r[2]+i) for i in range(r[3]))))
            if budget[0]:budget[0]-=1;r[0]=0
            else:r[0]=0x85
        b.hooks[0x1458c]=notify
        self.assertEqual(b.call(entry('controller','bt_hook')),0x85)
        self.assertEqual(b.rd(0x843170,2),0xb6)
        budget[0]=1;self.assertEqual(b.call(entry('controller','bt_hook')),0)
        self.assertEqual([n[1] for n in b.notifications],[0x19,0x1d,0x1d])

if __name__=='__main__':unittest.main()
