"""Opt-in synthetic C++ board -> real Reticulum -> Studio integration.
Pass a local host build of the firmware repo's tests/beacon_wire_session.cpp.
No physical hardware. Run directly, outside the default pytest suite.
"""
import argparse
import contextlib
import hashlib
import json
from pathlib import Path
import queue
import socket
import subprocess
import sys
import tempfile
import threading
import time

import RNS
from RNS.Interfaces.TCPInterface import HDLC
from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import serve
import gps_share as gps


def log(**result):
    print(json.dumps(result), flush=True)


def relay(path):
    # A real standalone transport. Two interfaces, no external sockets.
    RNS.Reticulum(configdir=path, loglevel=RNS.LOG_CRITICAL, logdest=lambda *_: None)
    assert RNS.Reticulum.transport_enabled()
    host = RNS.Transport.identity.hash
    interfaces = {i.name: i.server.server_address for i in RNS.Transport.interfaces}
    assert set(interfaces) == {'Board', 'Receiver'} and all(v[0]=='127.0.0.1' for v in interfaces.values())
    log(via=host.hex(), ports={k:v[1] for k,v in interfaces.items()})
    for line in sys.stdin:
        log(ready=RNS.Transport.has_path(bytes.fromhex(line.strip())))
    RNS.Reticulum.exit_handler()


class Child:
    def __init__(self, stack, command):
        self.p = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  text=True, encoding='utf8', stderr=subprocess.DEVNULL)
        stack.callback(self.close)
        self.q = queue.Queue()
        def drain():
            for line in self.p.stdout:
                self.q.put(line.strip())
            self.q.put(None)
        threading.Thread(target=drain, daemon=True).start()

    def close(self):
        self.p.stdin.close()
        try:
            self.p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.p.terminate()
            self.p.wait(timeout=5)
        self.p.stdout.close()

    def line(self, text=None, timeout=10):
        if text is not None:
            self.p.stdin.write(text+'\n')
            self.p.stdin.flush()
        value=self.q.get(timeout=timeout)
        if value is None:
            raise RuntimeError('Fixture closed before response')
        return value

    def usb(self, data):
        assert data[:2]==[192,119] and data[-1]==192
        output=self.line('usb '+bytes(data).hex())
        assert output!='-'
        return list(bytes.fromhex(output))


def connect(page, board, active=False):
    page.expose_function('fakeDevice', board.usb)
    page.evaluate("""() => {
        const {product, model, platform, boardCode} = virtual.board;
        const receive=kissDecoder(handleRealRxFrame);
        changeSession({type:'usb',ready:false,writer:{async write(bytes){
            // The confirmation dialog independently re-reads the USB target.
            if(bytes[1]===0x48)return handleRealRxFrame(0x48,Uint8Array.of(platform));
            if(bytes[1]===0x47)return handleRealRxFrame(0x47,Uint8Array.of(boardCode));
            if(bytes[1]===0x51)return handleRealRxFrame(0x51,rom.slice());
            const result=await fakeDevice(Array.from(bytes));
            receive(new Uint8Array(result));
        }}});
        const rom=virtual.rom.slice();
        rom.set(RNodeProvision.identity({product,model,hwrev:1,serial:4,timestamp:1794960000}));
        for(const [key,value] of [[80,[1,86]],[71,[boardCode]],[72,[platform]],[81,rom],[6,[1]]])
            handleRealRxFrame(key,Uint8Array.from(value));
        current.ready=true;current.initialized=true;
        updateConnectionUI();renderAll();
    }""")
    page.click('[data-adv-tab=gps]')
    page.click('#beacon summary')
    page.click('#beacon-check')
    expect(page.locator('#beacon-label')).to_have_text('Last check · active' if active else 'Off')


def open_page(browser, url, errors):
    page=browser.new_page(viewport={'width':1250,'height':880})
    page.route('**/*',lambda r:r.continue_() if r.request.url.startswith(url) else r.abort())
    page.on('pageerror',lambda _:errors.append('javascript'))
    page.goto(url)
    expect(page.locator('#pipe-status-text')).to_contain_text('Simulator')
    page.click('#btn-ui-advanced')
    return page


def wait_route(router, destination):
    for _ in range(100):
        if json.loads(router.line(destination))['ready']:
            return
        time.sleep(.2)
    raise RuntimeError('No announced path on the isolated transport')


def exercise(fixture, routed, number):
    with tempfile.TemporaryDirectory(prefix='studio-battery-') as tmp, contextlib.ExitStack() as stack:
        base=Path(tmp)
        receiver=RNS.Identity()
        identity=base/'private'
        identity.write_bytes(receiver.get_private_key())
        config=base/'config'
        via=''
        if routed:
            folder=base/'relay'
            folder.mkdir()
            interface='\nenabled = yes\ntype = TCPServerInterface\nlisten_ip = 127.0.0.1\nlisten_port = 0\n'
            (folder/'config').write_text('[reticulum]\nshare_instance = no\nenable_transport = yes\n'
                '[interfaces]\n[[Board]]'+interface+'[[Receiver]]'+interface, encoding='utf8')
            router=Child(stack,[sys.executable,'-IB',__file__,'--local-relay',str(folder)])
            setup=json.loads(router.line(timeout=25))
            via=setup['via']
            config.write_bytes(gps.local_config(setup['ports']['Receiver']))
        else:
            config.write_bytes(gps.local_config())
        peers=base/'map'
        server=stack.enter_context(serve.make_server(0,map_dir=peers))
        worker=threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        stack.callback(worker.join,4)
        stack.callback(server.shutdown)
        url='http://127.0.0.1:%d/'%server.server_port
        p=stack.enter_context(sync_playwright())
        browser=p.chromium.launch(channel='chrome',headless=True)
        stack.callback(browser.close)
        errors=[]
        boards=[]
        names=[]
        cmd=[sys.executable,'-IB',str(ROOT/'gps_share.py'),'receive','--identity',str(identity),
             '--config',str(config),'--interface','GPS loopback','--map-dir',str(peers),
             '--allow-network','--timeout','35']
        if routed:
            cmd.extend(['--announce-beacons','--prepare-stamp-seconds','900'])
        for i in range(number):
            board=Child(stack,[str(fixture)])
            page=open_page(browser,url,errors)
            connect(page,board)
            page.fill('#beacon-recipient',receiver.get_public_key().hex())
            page.fill('#beacon-interval','3')
            if via: page.fill('#beacon-via',via)
            page.click('#beacon-prepare')
            expect(page.locator('#beacon-label')).to_have_text('Prepared',timeout=7500)
            option=page.locator('#beacon-key').inner_text().split()
            assert len(option)==2 and option[0]=='--beacon-key'
            key_id=hashlib.sha256(bytes.fromhex(option[1])).hexdigest()[:32]
            names.append(key_id[:6]+'…'+key_id[-6:])
            assert names[-1] in page.locator('#beacon-map-id').inner_text()
            cmd.extend(option)
            dest=RNS.Destination.hash(receiver,*gps.APP).hex()
            assert dest in page.locator('#beacon-destination').inner_text()
            assert board.line(f'fix {int(time.time())} 1000')=='-'
            page.click('#beacon-start')
            if page.locator('#confirm-hardware').is_visible():
                page.check('#confirm-hardware')
            page.click('#modal-confirm')
            expect(page.locator('#beacon-status')).to_contain_text('Active')
            page.evaluate("changeSession({type:'none'})")
            page.close()
            boards.append(board)
        log(prepared=number,routed=routed,usb_detached=True)
        viewer=open_page(browser,url,errors)
        viewer.click('[data-adv-tab=gps]')
        process=Child(stack,cmd)
        ready=json.loads(process.line(timeout=960 if routed else 25))
        assert ready.get('ready'), sorted(ready.keys())
        if routed:
            assert ready.get('beacon_announce_requested')
            wait_route(router,dest)
        port=setup['ports']['Board'] if routed else ready['port']
        conn=stack.enter_context(socket.create_connection(('127.0.0.1',port),5))
        viewer.click('#map-jump')
        rows=viewer.locator('#map-roster button:enabled')
        expect(viewer.locator('#map-roster button')).to_have_count(number+1)
        expect(rows).to_have_count(0)
        assert len(set(names))==number
        def send(fix,elapsed,step):
            for i,board in enumerate(boards):
                packet=bytes.fromhex(board.line(f'fix {fix} {elapsed} {4*i+step}'))
                assert len(packet)==(243 if routed else 227)
                conn.sendall(b'\x7e'+HDLC.escape(packet)+b'\x7e')
            expect(rows).to_have_count(number,timeout=3500)
            for i,name in enumerate(names):
                row=rows.filter(has_text=name)
                expect(row).to_contain_text(f'{48.117300+(4*i+step)/1000:.6f}°',timeout=2500)
                expect(row).to_contain_text('11.516667°')
        epoch=int(time.time())
        send(epoch,1000,0)
        rows.last.click()
        expect(rows.last).to_have_attribute('aria-current','true')
        assert all(board.line(f'fix {epoch+1} 1000')=='-' for board in boards)
        while time.time()<epoch+3.1:
            time.sleep(.05)
        send(int(time.time()),2100,1)
        expect(rows).to_have_count(number,timeout=500)
        expect(rows.last).to_have_attribute('aria-current','true')
        expect(rows).to_have_count(0,timeout=5000)
        assert '°' not in viewer.locator('#map-roster').inner_text()
        send(int(time.time()),5500,2)
        assert not errors
        for board in boards:
            page=open_page(browser,url,errors)
            connect(page,board,True)
            page.click('#beacon-stop')
            expect(page.locator('#beacon-status')).to_contain_text('Sharing off')
            assert board.line(f'fix {int(time.time())+4} 4000')=='-'
            page.close()
        result=json.loads(process.line(timeout=48))
        assert process.p.wait(timeout=12)==0 and result['accepted_count']==3*number and not result['ack_verified']
        assert not peers.exists() or not list(peers.iterdir())
        assert not errors
        log(ok=True,synthetic_boards=number,received=result['accepted_count'],routed=routed,fix_expired=True,
            restored=True,usb_stop=True,distinct_tracks=number,wrong_coordinates=0,radio_used=False)


if __name__=='__main__':
    if sys.argv[1:2]==['--local-relay']:
        relay(sys.argv[2])
    else:
        parser=argparse.ArgumentParser()
        parser.add_argument('fixture',type=Path)
        parser.add_argument('--routed',action='store_true')
        parser.add_argument('--boards',type=int,choices=[1,2,3,4],default=2)
        args=parser.parse_args()
        exercise(args.fixture.resolve(strict=True),args.routed,args.boards)
