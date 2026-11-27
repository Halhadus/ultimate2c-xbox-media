# SPDX-License-Identifier: GPL-3.0-or-later
import hashlib, io, json, pathlib, random, shutil, struct, tempfile, unittest
from unittest import mock
import test_package as package
from test_package import ROOT, Bus, entry, load
from tc32 import SP0
from u2c_customfw.protocol import boot, ProtocolError
from u2c_customfw.transport import libusb
import prepare

class FirmwareSafetyTests(unittest.TestCase):
    def test_actual_ble_notification_code_copies_media_and_xbox_payloads(self):
        b = package.BluetoothTests().bus(1<<26);del b.hooks[0x1458c]
        b.wr(0x842f22,23,2);b.wr8(0x843a22,8)
        for addr,value in [(0x110fc,8),(0x13144,0),(0x12144,27),(0x8504,0),(0x1abc,0)]:
            b.hooks[addr] = lambda r,value=value:r.__setitem__(0,value)
        def copy(r):
            data = bytes(b.rd8(r[1]+i) for i in range(r[2]))
            for i,v in enumerate(data):b.wr8(r[0]+i,v)
        b.hooks[0x2478] = copy;packets = []
        def enqueue(r):
            ptr = r[1];size = b.rd8(ptr+1)+2;packets.append(bytes(b.rd8(ptr+i) for i in range(size)));r[0]=0
        b.hooks[0x14a54] = enqueue
        b.call(entry('controller','bt_hook'))
        self.assertEqual(packets[0],bytes.fromhex('02 09 05 00 04 00 1b 19 00 b6 00'))
        self.assertEqual(packets[1][6:9],bytes.fromhex('1b 1d 00'));self.assertEqual(len(packets[1][9:]),16)
        self.assertLess(b.last_steps,1000);self.assertLessEqual(b.last_stack_bytes,512)
        b.call(entry('controller','bt_hook'));self.assertEqual(len(packets),3)
        b.wr32(0x84344c,0);b.call(entry('controller','bt_hook'))
        self.assertEqual(packets[-2],bytes.fromhex('02 09 05 00 04 00 1b 19 00 00 00'))
        self.assertEqual(b.rd(0x843170,2),0)

    def test_request_flood_media_and_motor_writes_stay_in_known_ram(self):
        rng = random.Random(0x2c); b = package.BluetoothTests().bus(); callback = b.rd(0x17764,4)
        allowed = set(range(0x8434ef,0x8434f8)) | {0x843170,0x843171}
        canaries = {0x84316f:0x5a,0x843172:0xa5,0x8434ee:0x35,0x8434f8:0x53,SP0-0x401:0xa7,SP0:0x7a}
        for a,v in canaries.items():b.wr8(a,v)
        max_steps = max_stack = 0
        for i in range(1000):
            mask,strong,weak,duration,loops = [rng.randrange(256) for _ in range(5)]
            packet = b'\0\0'+struct.pack('<H',11)+bytes(5)+bytes([mask,255,255,strong,weak,duration,255,loops])
            for j,v in enumerate(packet):b.wr8(0x845000+j,v)
            before = bytes(b.rd8(a) for a in range(0x8434ef,0x8434f4)); b.writes.clear(); b.call(callback,0x845000)
            if mask&0x80:self.assertEqual(bytes(b.rd8(a) for a in range(0x8434ef,0x8434f4)),before)
            else:
                expected = (min(strong*5//2,255) if mask&2 else 0,min(weak*5//2,255) if mask&1 else 0)
                self.assertEqual((b.rd8(0x8434ef),b.rd8(0x8434f0)),expected)
                self.assertEqual(b.rd8(0x8434f1),duration or 1)
                self.assertEqual(b.rd8(0x8434f3),loops if any(expected) else 0)
            self.assertTrue(all(a in allowed or SP0-0x400<=a<SP0 for a,_ in b.writes))
            max_steps = max(max_steps,b.last_steps); max_stack = max(max_stack,b.last_stack_bytes)
            b.wr32(0x84344c,(i%4)<<25); b.writes.clear(); b.call(entry('controller','bt_hook'))
            self.assertTrue(all(a in allowed or SP0-0x400<=a<SP0 for a,_ in b.writes))
            max_steps = max(max_steps,b.last_steps); max_stack = max(max_stack,b.last_stack_bytes)
        self.assertLess(max_steps,1000);self.assertLessEqual(max_stack,128)
        self.assertEqual({a:b.rd8(a) for a in canaries},canaries)

    def test_short_rumble_frames_do_not_touch_motor_state(self):
        b = package.BluetoothTests().bus(); callback = b.rd(0x17764,4)
        for n in range(6):
            packet = b'\0\0'+struct.pack('<H',3+n)+bytes(5)+bytes([255])*8
            for j,v in enumerate(packet):b.wr8(0x845000+j,v)
            for j in range(5):b.wr8(0x8434ef+j,j+1)
            before = bytes(b.rd8(0x8434ef+j) for j in range(5));b.call(callback,0x845000)
            self.assertEqual(bytes(b.rd8(0x8434ef+j) for j in range(5)),before)

    def test_power_idle_charging_and_motor_pwm_code_remain_stock(self):
        old = (ROOT/'stock/controller-1.09.dat').read_bytes()[28:];new = load()
        for a,z in [(0xd190,0xd234),(0xd8e8,0xd958),(0xb4fc,0xb868),(0xf93c,0xfa68)]:
            self.assertEqual(old[a-0x6000:z-0x6000],new[a-0x6000:z-0x6000])

    def test_failed_media_notifications_are_bounded_and_do_not_change_motor_state(self):
        b = package.BluetoothTests().bus(1<<26,status=0x85)
        for i in range(5):b.wr8(0x8434ef+i,100+i)
        before = bytes(b.rd8(0x8434ef+i) for i in range(5))
        for _ in range(500):
            b.call(entry('controller','bt_hook'));self.assertLess(b.last_steps,1000)
        self.assertEqual(len(b.notifications),1000)
        self.assertEqual(bytes(b.rd8(0x8434ef+i) for i in range(5)),before)
        self.assertEqual(b.rd(0x843170,2),0)

class BootSafetyTests(unittest.TestCase):
    def test_short_or_wrong_length_boot_replies_fail_after_three_attempts(self):
        for length,declared in [(0,4),(3,4),(4,0),(4,3),(4,5)]:
            def reply(req,*args,**kwargs):
                raw = bytearray(18+length);raw[1]=5;raw[4]=5;raw[6:8]=declared.to_bytes(2,'little');raw[14:18]=req[13:17]
                return bytes(raw)
            ch = mock.Mock();ch.xfer.side_effect=reply
            with self.assertRaises(ProtocolError):boot.read(ch,0x6000,4)
            self.assertEqual(ch.xfer.call_count,3)

    def test_programming_bounds_reject_before_transport(self):
        ch = mock.Mock()
        for addr,n in [(0,0x1000),(0x5000,0x1000),(0x6000,0x14000),(0x19000,0x1000)]:
            with self.assertRaises(ValueError):boot.erase(ch,addr,n)
        for addr,param,data in [(0,0x12400,b'a'),(0x18fff,0x12400,b'ab'),(0x10000,0xa000,b'a'),(0x6000,0x12400,b'a'*47),(0x6000,0x12400,b''),(0x6000,0,b'a')]:
            with self.assertRaises(ValueError):boot.write_chunk(ch,addr,param,data)
        with self.assertRaises(ValueError):boot.request(3,data=b'a'*47)
        with self.assertRaises(ValueError):boot.read(ch,0x7ffff,2)
        ch.xfer.assert_not_called()

    def test_short_usb_write_is_not_treated_as_success(self):
        ch = object.__new__(libusb.LibusbChannel);ch.rid=0x81;ch._drain=mock.Mock();ch.device=mock.Mock();ch.device.write.return_value=63
        ch.core=type('Core',(),{'USBError':OSError})
        self.assertIsNone(ch.xfer(b'\x81'+bytes(63)));ch.device.read.assert_not_called()

class PrepareTests(unittest.TestCase):
    def skeleton(self,d):
        root = pathlib.Path(d);(root/'firmware').mkdir()
        shutil.copyfile(ROOT/'firmware/manifest.json',root/'firmware/manifest.json')
        return root

    def test_fresh_checkout_downloads_and_recreates_exact_outputs(self):
        images = {(kind,version):(ROOT/'stock'/f'{kind}-{version}.dat').read_bytes() for kind,(version,_,_) in prepare.STOCK.items()}
        def download(url,timeout):
            self.assertEqual(timeout,30)
            kind,version = next((k,v) for k,(v,_,u) in prepare.STOCK.items() if u==url)
            return io.BytesIO(images[kind,version])
        with tempfile.TemporaryDirectory() as d:
            root = self.skeleton(d)
            with mock.patch.object(prepare.urllib.request,'urlopen',side_effect=download) as opened:prepare.prepare(root)
            self.assertEqual(opened.call_count,2)
            for info in json.loads((root/'firmware/manifest.json').read_text())['devices'].values():
                for name,spec in info['outputs'].items():
                    data = (root/'firmware'/name).read_bytes();self.assertEqual(hashlib.sha256(data).hexdigest(),spec['sha256'])
            with mock.patch.object(prepare.urllib.request,'urlopen') as opened:prepare.prepare(root)
            opened.assert_not_called()

    def test_bad_stock_or_edit_does_not_replace_any_output(self):
        for corrupt_edit in (False,True):
            with tempfile.TemporaryDirectory() as d:
                root = self.skeleton(d);shutil.copytree(ROOT/'stock',root/'stock')
                sentinel = root/'firmware/controller-1.09-linux.bin';sentinel.write_bytes(b'unchanged')
                if corrupt_edit:
                    p = root/'firmware/manifest.json';m=json.loads(p.read_text());m['devices']['controller']['edits'][0]['address']='0x19000';p.write_text(json.dumps(m))
                else:
                    p = root/'stock/controller-1.09.dat';p.write_bytes(b'wrong')
                with self.assertRaises(ValueError):prepare.prepare(root)
                self.assertEqual(sentinel.read_bytes(),b'unchanged')

if __name__ == '__main__':unittest.main()
