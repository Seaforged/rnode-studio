"""BGS1 UI with a simulated USB board. No physical device or live location."""
import re
from hashlib import sha256

import pytest
from playwright.sync_api import expect

from test_gps import studio, page, usb
from test_relay_ui import background, tap, timed


RECIPIENT = bytes(range(160, 224))
VIA = bytes(range(180, 196))
PUBLIC = bytes(range(180, 244))
SENDER = sha256(PUBLIC).hexdigest()[:32]
DEST = sha256(sha256(b'rnodestudio.gps.v1').digest()[:10] +
              sha256(RECIPIENT).digest()[:16]).digest()[:16]


def board(page):
    usb(page)
    page.evaluate("""([sender,destination])=>{
        window.requests=[]; window.changeReply = p=>p;
        window.feedReply = p=>{
            const data=encodeKissFrame(0x77,p);
            const rx=kissDecoder(handleRealRxFrame);
            for(let i=0;i<data.length;i+=3)rx(data.slice(i,i+3));
        };
        window.online = v=>{handleRealRxFrame(6,Uint8Array.of(v));renderAll()};
        let prepared=null;
        current.writer.write = async raw=>{
            const cmd=raw[1];
            if(cmd===0x48)return handleRealRxFrame(cmd,Uint8Array.of(virtual.board.platform));
            if(cmd===0x47)return handleRealRxFrame(cmd,Uint8Array.of(virtual.board.boardCode));
            if(cmd===0x51)return identify(123);
            if(cmd!==0x77)throw Error('unexpected command');
            kissDecoder((cmd,request)=>{
                requests.push(Array.from(request));
                // BGD1: silent like released firmware unless a test supplies a reply.
                if(request[2]===68){const r=window.diagReply?.(request);if(r)feedReply(r);return;}
                const op=request[4], reply=new Uint8Array(117);
                reply.set(request.slice(0,13));
                if(op===2){
                    prepared=new Uint8Array(117);
                    prepared[14]=1;
                    prepared.set(request.slice(125,129),15);
                    prepared.set(sender,21);
                    prepared.set(destination,85);
                    prepared.set(request.slice(109,125),101);
                }
                if(op===3)prepared[14]=15;
                if(op===4)prepared=null;
                if(prepared)reply.set(prepared.slice(14),14);
                const result=changeReply(reply);
                if(result)feedReply(result);
            })(raw);
        };
        online(1);
    }""",[list(PUBLIC), list(DEST)])
    page.click('#beacon summary')
    assert page.evaluate('requests.length===0')
    page.click('#beacon-check')
    expect(page.locator('#beacon-status')).to_contain_text('Sharing off')


def prepare(page):
    board(page)
    page.fill('#beacon-recipient', RECIPIENT.hex())
    page.fill('#beacon-via', VIA.hex())
    page.click('#beacon-prepare')
    expect(page.locator('#beacon-key')).to_have_text('--beacon-key ' + PUBLIC.hex())


def confirm(page):
    page.click('#beacon-start')
    expect(page.locator('#modal-confirm')).to_be_disabled()
    expect(page.locator('#modal-body')).to_contain_text(DEST.hex())
    page.check('#confirm-hardware')
    page.click('#modal-confirm')


def test_beacon_opt_in_escaped_commands_confirm_and_clear(page):
    prepare(page)
    expect(page.locator('#beacon-map-id')).to_contain_text(SENDER[:6]+'…'+SENDER[-6:])
    expect(page.locator('#beacon-destination')).to_contain_text(VIA.hex())
    page.click('#beacon-start')
    page.click('#modal-cancel')
    assert page.evaluate('requests.length===2')
    page.evaluate('online(0)')
    expect(page.locator('#beacon-start')).to_be_disabled()
    page.evaluate('online(1)')
    confirm(page)
    expect(page.locator('#beacon-status')).to_contain_text('Active')
    page.click('#beacon-stop')
    expect(page.locator('#beacon-status')).to_contain_text('Sharing off')
    expect(page.locator('#beacon-key')).to_be_empty()
    commands=list(map(bytes,page.evaluate('requests')))
    assert [len(c) for c in commands]==[13,129,93,13]
    assert len({c[5:9] for c in commands})==4
    for op,c in enumerate(commands,1):
        assert c[:4]==b'BGS1' and c[4]==op and int.from_bytes(c[9:13],'big')==123
    assert any(commands[1][13:45])
    assert commands[1][45:]==RECIPIENT+VIA+bytes([0,30,2,88])
    assert commands[2][13:]==PUBLIC+DEST
    events=page.evaluate("events.filter(e=>e.op==='CMD_BEACON')")
    assert len(events)==8
    assert all(e['hex']=='[redacted]' and e['note']=='Private payload' for e in events)
    assert page.evaluate("!state.kissLog.some(e=>e.opName==='CMD_BEACON')")


def test_session_change_cancels_confirmation_and_discards_keys(page):
    prepare(page)
    page.click('#beacon-start')
    page.evaluate('identify(124)')
    expect(page.locator('#confirm-modal')).to_be_hidden()
    expect(page.locator('#beacon-check')).to_be_disabled()
    expect(page.locator('#beacon-key')).to_be_empty()
    assert page.evaluate('requests.length===2')
    assert PUBLIC.hex() not in page.locator('#beacon').inner_text()


def test_only_workflow_can_send(page):
    page.click('[data-adv-tab="gps"]')
    page.click('#beacon summary')
    expect(page.locator('#beacon-check')).to_be_disabled()
    page.click('#beacon summary')
    page.click('[data-adv-tab="overview"]')
    board(page)
    assert page.evaluate("sendKissCommand(0x77,[1]).then(()=>false,()=>true)")
    page.click('[data-adv-tab="eeprom"]')
    page.fill('#inp-manual-cmd','77 42 47 53 31')
    page.locator('#inp-manual-cmd').press('Enter')
    expect(page.locator('#toast-stack')).to_contain_text('unavailable in the manual console')
    assert page.evaluate('requests.length===1')


def test_refuses_bad_input_and_mismatched_destination(page):
    board(page)
    for key,val in [('recipient','00'*64),('via','00'*16),('interval','2'),('duration','61')]:
        page.fill('#beacon-recipient', RECIPIENT.hex())
        page.fill('#beacon-via','')
        page.fill('#beacon-interval','3')
        page.fill('#beacon-duration','1')
        page.fill('#beacon-'+key,val)
        page.click('#beacon-prepare')
        assert page.evaluate('requests.length===1')
    page.fill('#beacon-duration','1')
    page.evaluate('()=>{window.changeReply=p=>{p[85]^=1;return p}}')
    page.click('#beacon-prepare')
    expect(page.locator('#beacon-feedback')).to_contain_text('Unexpected')
    expect(page.locator('#beacon-start')).to_be_hidden()
    assert page.evaluate('requests.length===2')


def test_no_retry_or_success_after_bad_echo(page):
    prepare(page)
    page.evaluate('()=>{window.changeReply=p=>{p[5]^=1;return p}}')
    confirm(page)
    expect(page.locator('#beacon-feedback')).to_contain_text('may still be active',timeout=6000)
    expect(page.locator('#beacon-stop')).to_be_visible()
    assert page.evaluate('requests.length===3')
    page.evaluate('()=>{window.changeReply=p=>p}')
    page.click('#beacon-stop')
    expect(page.locator('#beacon-status')).to_contain_text('Sharing off')


def test_lost_prepare_keeps_stop_and_blocks_relay(page):
    board(page)
    page.fill('#beacon-recipient', RECIPIENT.hex())
    page.evaluate('()=>{window.changeReply=()=>null}')
    page.click('#beacon-prepare')
    # The board gets 6000 ms to answer Prepare. Observe the timeout after it fires.
    expect(page.locator('#beacon-feedback')).to_contain_text('No matching reply', timeout=8500)
    expect(page.locator('#beacon-label')).to_have_text('Unconfirmed')
    assert page.evaluate("requests.map(q=>q[4])")==[1, 2]
    expect(page.locator('#beacon-stop')).to_be_visible()
    assert page.evaluate('beacon.occupied()')
    page.evaluate('()=>{window.changeReply=p=>p}')
    page.click('#beacon-stop')
    expect(page.locator('#beacon-status')).to_contain_text('Sharing off')
    assert not page.evaluate('beacon.occupied()')


def test_direct_session_independent_seed_bounds_and_reset(page):
    board(page)
    for i in range(2):
        page.fill('#beacon-recipient', RECIPIENT.hex())
        page.fill('#beacon-interval','300')
        page.fill('#beacon-duration','60')
        page.click('#beacon-prepare')
        expect(page.locator('#beacon-destination')).to_contain_text('Direct')
        if not i:
            page.click('#beacon-stop')
            expect(page.locator('#beacon-status')).to_contain_text('Sharing off')
    packets=list(map(bytes,page.evaluate("requests.filter(p=>p[4]===2)")))
    assert len(packets)==2 and packets[0][13:45]!=packets[1][13:45]
    assert all(p[109:]==bytes(16)+bytes.fromhex('012c0e10') for p in packets)
    page.evaluate("changeSession({type:'none'})")
    expect(page.locator('#beacon-key')).to_be_empty()
    expect(page.locator('#beacon-check')).to_be_disabled()


def test_slow_profile_refusal_offers_recovery(page):
    prepare(page)
    page.evaluate('()=>{window.changeReply=p=>{p[13]=6;return p}}')
    confirm(page)
    expect(page.locator('#beacon-feedback')).to_contain_text('2,500 bit/s')
    expect(page.locator('#beacon-start')).to_be_hidden()
    expect(page.locator('#beacon-stop')).to_be_visible()


def test_only_matching_status_can_unlock_start(page):
    board(page)
    page.fill('#beacon-recipient', RECIPIENT.hex())
    page.evaluate("""()=>{window.changeReply=p=>{
        const wrong=p.slice();wrong[9]^=1;
        feedReply(wrong);
        feedReply(p.slice(0,-1));
        feedReply(new Uint8Array(p.length));
        p[13]=2;
        return p;
    }}""")
    page.click('#beacon-prepare')
    expect(page.locator('#beacon-feedback')).to_contain_text('Board busy')
    expect(page.locator('#beacon-start')).to_be_hidden()
    assert page.evaluate("!state.kissLog.some(e=>e.opName==='CMD_BEACON')")


@pytest.mark.parametrize('width,height',[(320,568),(726,280)])
def test_battery_layout(page,width,height):
    page.set_viewport_size({'width':width,'height':height})
    prepare(page)
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    for selector in ['#beacon-start','#beacon-copy','#beacon-stop']:
        element=page.locator(selector)
        element.scroll_into_view_if_needed()
        expect(element).to_be_in_viewport(ratio=.95)


def timed_prepare(page):
    timed(page, board)
    page.fill('#beacon-recipient', RECIPIENT.hex())
    tap(page, '#beacon-prepare')
    expect(page.locator('#beacon-start')).to_be_enabled()


def timed_confirm(page):
    confirm(page)
    page.clock.run_for(50)


def ops(page):
    return page.evaluate('requests.map(q=>q[4])')


def test_sharing_preparation_ends_locally_and_a_check_does_not_renew_it(page):
    timed_prepare(page)
    age = page.locator('#beacon-age')
    page.clock.run_for(300000)
    tap(page, '#beacon-check')
    expect(age).to_contain_text('Prepared 5 min 0 s ago')
    page.clock.run_for(298500)
    # The lease ends while the confirmation is open.
    page.click('#beacon-start')
    page.check('#confirm-hardware')
    page.clock.run_for(2000)
    tap(page, '#modal-confirm')
    expect(page.locator('#beacon-feedback')).to_contain_text('Sharing not started')
    expect(page.locator('#beacon-start')).to_be_disabled()
    expect(page.locator('#beacon-label')).to_have_text('Preparation expired')
    tap(page, '#beacon-check')
    expect(age).to_contain_text('more than 10 minutes old')
    expect(page.locator('#beacon-start')).to_be_disabled()
    tap(page, '#beacon-stop')
    page.fill('#beacon-recipient', RECIPIENT.hex())
    tap(page, '#beacon-prepare')
    expect(page.locator('#beacon-start')).to_be_enabled()
    assert ops(page) == [1, 2, 1, 1, 4, 2]


def test_sharing_countdown_is_an_estimate_and_never_becomes_off(page):
    timed_prepare(page)
    timed_confirm(page)
    age, status = page.locator('#beacon-age'), page.locator('#beacon-status')
    expect(status).to_contain_text('600 s left at this check')
    page.clock.run_for(100000)
    expect(age).to_contain_text(re.compile(r'Checked 1 min (39|40) s ago · about 8 min 2[01] s left'))
    expect(age).to_contain_text('estimate')
    assert age.get_attribute('role') is None and not age.get_attribute('aria-live')
    page.evaluate('()=>{window.changeReply=p=>{p.set([0,150],17);return p}}')
    tap(page, '#beacon-check')
    expect(age).to_contain_text('about 2 min 30 s left')
    page.clock.run_for(151000)
    expect(age).to_contain_text('not confirmed')
    expect(page.locator('#beacon-label')).to_have_text('Check required')
    expect(status).not_to_contain_text('Sharing off')
    page.evaluate('()=>{window.changeReply=p=>p}')
    tap(page, '#beacon-stop')
    expect(status).to_contain_text('Sharing off')
    assert ops(page) == [1, 2, 3, 1, 4]


@pytest.mark.parametrize('event', ['background', 'sleep', 'profile'])
def test_sharing_needs_a_new_check_after_an_interruption(page, event):
    timed_prepare(page)
    page.clock.run_for(5000)
    if event == 'background':
        background(page)
    elif event == 'sleep':
        page.clock.fast_forward(30000)
    else:
        page.evaluate('()=>{state.device.live.sf=state.device.live.sf===9?10:9;renderAll()}')
    page.clock.run_for(50)
    expect(page.locator('#beacon-start')).to_be_disabled()
    expect(page.locator('#beacon-age')).to_contain_text('Check status')
    expect(page.locator('#beacon-stop')).to_be_enabled()
    assert ops(page) == [1, 2]
    tap(page, '#beacon-check')
    expect(page.locator('#beacon-age')).to_contain_text('Prepared ' + ('35' if event == 'sleep' else '5') + ' s ago')
    timed_confirm(page)
    expect(page.locator('#beacon-status')).to_contain_text('Active')
    background(page)
    expect(page.locator('#beacon-age')).to_contain_text('Check status')
    expect(page.locator('#beacon-age')).not_to_contain_text('left')
    tap(page, '#beacon-stop')
    expect(page.locator('#beacon-status')).to_contain_text('Sharing off')
    assert ops(page) == [1, 2, 1, 3, 4]


def test_sharing_with_a_lost_prepare_reply_starts_only_soon_after_a_check(page):
    timed(page, board)
    page.fill('#beacon-recipient', RECIPIENT.hex())
    page.evaluate('()=>{window.changeReply=()=>null}')
    tap(page, '#beacon-prepare')
    page.clock.run_for(6100)
    expect(page.locator('#beacon-feedback')).to_contain_text('No matching reply')
    page.evaluate('()=>{window.changeReply=p=>p}')
    tap(page, '#beacon-check')
    age, button = page.locator('#beacon-age'), page.locator('#beacon-start')
    expect(age).to_contain_text('did not see when')
    expect(button).to_be_enabled()
    page.clock.run_for(61000)
    expect(button).to_be_disabled()
    tap(page, '#beacon-check')
    expect(button).to_be_enabled()
    assert ops(page) == [1, 2, 1, 1]
