"""BRL1 over simulated USB, including the shared BGS1 command. No radio or location."""
import re
import struct

import pytest
from playwright.sync_api import expect

from test_gps import studio, page, usb


DEST = bytes.fromhex('c0db000102030405060708090a0b0c0d')
ONWARD = bytes.fromhex('dbdcddc01112131415161718191a1b1c')
ZERO = bytes(16)


def board(page):
    usb(page)
    page.evaluate("""()=>{
        const receive=kissDecoder(handleRealRxFrame);
        window.mock={
            requests:[], frames:[], relay:new Uint8Array(71), beacon:new Uint8Array(117),
            modify:p=>p,
            feed(p) {
                // Fragment even the escape pairs, like reads at arbitrary USB boundaries.
                for (const byte of encodeKissFrame(0x77,p)) receive(Uint8Array.of(byte));
            },
            online(v) {handleRealRxFrame(6,Uint8Array.of(v));renderAll()}
        };
        navigator.clipboard.writeText=async text=>{mock.copied=text};
        current.writer.write=async raw=>{
            if(raw[1]===0x48)return handleRealRxFrame(0x48,Uint8Array.of(virtual.board.platform));
            if(raw[1]===0x47)return handleRealRxFrame(0x47,Uint8Array.of(virtual.board.boardCode));
            if(raw[1]===0x51)return identify(123);
            if(raw[1]!==0x77)throw Error('unexpected USB command');
            mock.frames.push(Array.from(raw));
            kissDecoder((cmd,q)=>{
                mock.requests.push(Array.from(q));
                const role=String.fromCharCode(...q.slice(0,4)), op=q[4];
                const s=mock.relay;
                if(role==='BRL1') {
                    if(op===2) {
                        s.fill(0);
                        s[14]=1;
                        s.set(q.slice(61,63),15);
                        s.set(q.slice(63,65),21);
                        s.set(q.slice(13,61),23);
                    } else if(op===3) {
                        s[14]=3;
                    } else if(op===4) {
                        s.fill(0,14,17);
                        s.fill(0,21); // firmware preserves the last sent and dropped counts
                    }
                } else if(role!=='BGS1'||op!==1)throw Error('unexpected role or operation');
                const p=(role==='BRL1'?s:mock.beacon).slice();
                p.set(q.slice(0,13));
                const out=mock.modify(p);
                if(out)mock.feed(out);
            })(raw);
        };
        mock.online(1);
    }""")
    page.locator('#relay summary').press('Enter')
    expect(page.locator('#relay-check')).to_be_enabled()
    expect(page.locator('#relay-prepare')).to_be_hidden()
    assert page.evaluate('!sent.length && !mock.frames.length')
    page.locator('#relay-check').press('Enter')
    expect(page.locator('#relay-status')).to_contain_text(re.compile('off', re.I))
    expect(page.locator('#relay-prepare')).to_be_enabled()


def prepare(page, onward=ONWARD):
    board(page)
    page.fill('#relay-destination', DEST.hex().upper())
    page.fill('#relay-onward', onward.hex() if onward else '')
    page.click('#relay-prepare')
    expect(page.locator('#relay-status')).to_contain_text(re.compile('prepared', re.I))
    expect(page.locator('#relay-start')).to_be_enabled()
    return page.locator('#relay-id').inner_text()


def start(page):
    page.click('#relay-start')
    expect(page.locator('#modal-confirm')).to_be_disabled()
    page.check('#confirm-hardware')
    page.click('#modal-confirm')


def requests(page):
    return list(map(bytes, page.evaluate('mock.requests')))


def test_relay_explicit_start_and_stop_wire_format(page):
    transport = prepare(page)
    page.locator('#relay-copy').press('Enter')
    assert page.evaluate('mock.copied') == transport
    expect(page.locator('#relay-route')).to_contain_text(ONWARD.hex())
    page.locator('#relay-start').press('Enter')
    for value in (transport, DEST.hex(), ONWARD.hex(), '300', '20'):
        expect(page.locator('#modal-body')).to_contain_text(value)
    page.click('#modal-cancel')
    assert len(requests(page)) == 2
    page.evaluate('mock.online(0)')
    expect(page.locator('#relay-start')).to_be_disabled()
    page.evaluate('mock.online(1)')
    start(page)
    expect(page.locator('#relay-status')).to_contain_text(re.compile('active', re.I))
    expect(page.locator('#relay-start')).to_be_hidden()
    page.click('#relay-stop')
    expect(page.locator('#relay-status')).to_contain_text(re.compile('off', re.I))
    expect(page.locator('#relay-id')).to_be_empty()
    expect(page.locator('#relay-route')).to_be_empty()
    commands = requests(page)
    assert [len(q) for q in commands] == [13, 65, 65, 13]
    assert len({q[5:9] for q in commands}) == 4
    frames = list(map(bytes, page.evaluate('mock.frames')))
    assert len(frames) == 4
    for op, q in enumerate(commands, 1):
        assert q[:5] == b'BRL1' + bytes([op])
        assert q[9:13] == struct.pack('>I', 123)
        escaped = q.replace(b'\xdb', b'\xdb\xdd').replace(b'\xc0', b'\xdb\xdc')
        assert frames[op-1] == b'\xc0\x77' + escaped + b'\xc0'
    assert commands[1][13:29] not in (ZERO, DEST, ONWARD)
    assert commands[1][13:] == commands[2][13:] == (
        bytes.fromhex(transport) + DEST + ONWARD + struct.pack('>HH', 300, 20))
    events = page.evaluate("events.filter(e=>e.op==='CMD_BEACON')")
    assert len(events) == 8
    assert all(e['hex'] == '[redacted]' and e['note'] == 'Private payload' for e in events)
    assert page.evaluate("!state.kissLog.some(e=>e.opName==='CMD_BEACON')")
    storage = page.evaluate('JSON.stringify([localStorage,sessionStorage])')
    assert all(v not in storage.lower() for v in (transport, DEST.hex(), ONWARD.hex()))


def test_relay_final_hop_fresh_transport_and_configuration_bounds(page):
    board(page)
    ids = []
    for duration, limit in ((60, 1), (3600, 120)):
        page.fill('#relay-destination', DEST.hex())
        page.fill('#relay-duration', str(duration))
        page.fill('#relay-limit', str(limit))
        page.click('#relay-prepare')
        expect(page.locator('#relay-start')).to_be_enabled()
        ids.append(page.locator('#relay-id').inner_text())
        assert requests(page)[-1][13:] == (
            bytes.fromhex(ids[-1]) + DEST + ZERO + struct.pack('>HH', duration, limit))
        page.click('#relay-stop')
        expect(page.locator('#relay-prepare')).to_be_enabled()
    assert ids[0] != ids[1]
    assert [q[4] for q in requests(page)] == [1, 2, 4, 2, 4]


def test_relay_invalid_configuration_never_writes(page):
    board(page)
    defaults = dict(destination=DEST.hex(), onward='', duration='300', limit='20')
    for key, bad in [('destination', ''), ('destination', ZERO.hex()), ('destination', 'z'*32),
                     ('onward', ZERO.hex()), ('onward', DEST.hex()), ('onward', '01'),
                     ('duration', '59'), ('duration', '3601'), ('duration', '60.5'),
                     ('limit', '0'), ('limit', '121'), ('limit', '1.2')]:
        for field, value in {**defaults, key: bad}.items():
            page.fill('#relay-' + field, value)
        page.click('#relay-prepare')
        expect(page.locator('#relay-feedback')).not_to_be_empty()
        expect(page.locator('#relay-start')).to_be_hidden()
        assert len(requests(page)) == 1, (key, bad)


def test_relay_status_pending_counts_and_stopped_summary(page):
    prepare(page)
    start(page)
    page.evaluate('mock.relay.set([7,0,51,0,17,0xdb,0xc0],14)')
    page.click('#relay-check')
    status = page.locator('#relay-status')
    for text in ('51 s left', 'TX 17', 'Dropped ' + str(0xdbc0), 'Limit 20 attempts'):
        expect(status).to_contain_text(text)
    expect(status).to_contain_text(re.compile('queued|pending', re.I))
    page.click('#relay-stop')
    expect(status).to_contain_text(re.compile('off', re.I))
    expect(status).to_contain_text('Dropped ' + str(0xdbc0))
    expect(status).to_contain_text('TX 17')
    expect(page.locator('#relay-id')).to_be_empty()


def test_relay_unavailable_in_simulator_and_discarded_on_identity_change(page):
    page.click('[data-adv-tab="gps"]')
    page.click('#relay summary')
    expect(page.locator('#relay-check')).to_be_disabled()
    page.click('#relay summary')
    page.click('[data-adv-tab="overview"]')
    transport = prepare(page)
    page.click('#relay-start')
    page.evaluate('identify(124)')
    expect(page.locator('#confirm-modal')).to_be_hidden()
    expect(page.locator('#relay-check')).to_be_disabled()
    expect(page.locator('#relay-id')).to_be_empty()
    expect(page.locator('#relay-destination')).to_have_value('')
    expect(page.locator('#relay-onward')).to_have_value('')
    assert transport not in page.locator('#relay').inner_text()
    assert len(requests(page)) == 2


def test_relay_late_reply_does_not_repopulate_disconnected_session(page):
    board(page)
    page.fill('#relay-destination', DEST.hex())
    page.evaluate('()=>{mock.modify=p=>{mock.late=p}}')
    page.click('#relay-prepare')
    page.wait_for_function('!!mock.late')
    page.evaluate("()=>{changeSession({type:'none'});mock.feed(mock.late)}")
    expect(page.locator('#relay-check')).to_be_disabled()
    expect(page.locator('#relay-id')).to_be_empty()
    expect(page.locator('#relay-start')).to_be_hidden()
    assert len(requests(page)) == 2


def test_relay_unconfirmed_start_no_retry_or_late_success(page):
    prepare(page)
    page.evaluate('()=>{mock.modify=p=>{mock.late=p;const stale=p.slice();stale[5]^=1;return stale}}')
    start(page)
    expect(page.locator('#relay-feedback')).to_contain_text('may still be enabled', timeout=6000)
    page.evaluate('()=>{mock.feed(mock.late);mock.modify=p=>p}')
    expect(page.locator('#relay-id')).to_be_empty()
    expect(page.locator('#relay-stop')).to_be_enabled()
    assert [q[4] for q in requests(page)] == [1, 2, 3]
    page.click('#relay-stop')
    expect(page.locator('#relay-status')).to_contain_text(re.compile('off', re.I))


def test_relay_and_beacon_checks_share_command_without_crossing_roles(page):
    transport = prepare(page)
    page.click('#beacon summary')
    page.click('#beacon-check')
    expect(page.locator('#beacon-status')).to_contain_text('Sharing off')
    expect(page.locator('#beacon-prepare')).to_be_disabled()
    expect(page.locator('#relay-id')).to_have_text(transport)
    page.click('#relay-stop')
    expect(page.locator('#beacon-prepare')).to_be_enabled()
    # Read a pre-existing active BGS1 session, then attempt to set up a relay.
    page.evaluate("""()=>{
        mock.beacon.set([3,0,30,1,44],14);
        mock.beacon.fill(0x42,21,101);
    }""")
    page.click('#beacon-check')
    expect(page.locator('#beacon-status')).to_contain_text('Active')
    page.click('#relay-check')
    expect(page.locator('#relay-status')).to_contain_text(re.compile('off', re.I))
    expect(page.locator('#relay-prepare')).to_be_disabled()
    expect(page.locator('#beacon-status')).to_contain_text('Active')
    assert [q[:5] for q in requests(page)] == [
        b'BRL1\x01', b'BRL1\x02', b'BGS1\x01', b'BRL1\x04', b'BGS1\x01', b'BRL1\x01']


def test_relay_accepts_only_exact_reply_header_and_length(page):
    board(page)
    page.fill('#relay-destination', DEST.hex())
    page.evaluate("""()=>{mock.modify=p=>{
        for(const i of [0,4,5,9]){
            const other=p.slice();other[i]^=1;mock.feed(other);
        }
        const sharing=new Uint8Array(117);
        sharing.set(p.slice(0,13));
        sharing.set([66,71,83,49]);
        mock.feed(sharing);
        mock.feed(p.slice(0,-1));
        mock.feed(Uint8Array.of(...p,0));
        p[13]=2;
        return p;
    }}""")
    page.click('#relay-prepare')
    expect(page.locator('#relay-feedback')).to_contain_text(re.compile('busy', re.I))
    expect(page.locator('#relay-start')).to_be_hidden()
    expect(page.locator('#relay-id')).to_be_empty()
    assert len(requests(page)) == 2


def test_relay_rejects_invalid_status_and_changed_preparation(page):
    board(page)
    for mutation in ('p[14]=2', 'p[14]=5', 'p[14]|=128', 'p[23]^=1', 'p[39]^=1',
                     'p[55]^=1', 'p[16]--', 'p[22]++', 'p.fill(0,23,39)'):
        page.fill('#relay-destination', DEST.hex())
        page.evaluate('()=>{mock.modify=p=>{' + mutation + ';return p}}')
        page.click('#relay-prepare')
        expect(page.locator('#relay-feedback')).to_contain_text(
            re.compile('unexpected relay state|relay route mismatch|distinct, nonzero IDs', re.I))
        expect(page.locator('#relay-id')).to_be_empty()
        expect(page.locator('#relay-start')).to_be_hidden()
        page.evaluate('()=>{mock.modify=p=>p}')
        page.click('#relay-stop')
        expect(page.locator('#relay-prepare')).to_be_enabled()
    assert all(q[4] != 3 for q in requests(page))


def test_relay_unconfirmed_prepare_blocks_beacon_until_cleared(page):
    board(page)
    page.click('#beacon summary')
    page.click('#beacon-check')
    expect(page.locator('#beacon-prepare')).to_be_enabled()
    page.fill('#relay-destination', DEST.hex())
    page.evaluate('()=>{mock.modify=p=>{mock.late=p}}')
    page.click('#relay-prepare')
    expect(page.locator('#relay-feedback')).not_to_be_empty(timeout=8000)
    expect(page.locator('#relay-stop')).to_be_visible()
    expect(page.locator('#beacon-prepare')).to_be_disabled()
    page.evaluate('()=>{mock.modify=p=>p;mock.feed(mock.late)}')
    expect(page.locator('#relay-id')).to_be_empty()
    page.click('#relay-stop')
    expect(page.locator('#beacon-prepare')).to_be_enabled()
    assert [q[4] for q in requests(page)] == [1, 1, 2, 4]


def test_relay_status_rejects_impossible_values_without_sending(page):
    prepare(page)
    for mutation in ('p[14]=0', 'p[14]=1;p[16]=59;p[15]=0', 'p[14]=3;p[15]=15',
                     'p[22]=121', 'p[22]=0', 'p[14]=3;p[18]=21',
                     'p.copyWithin(39,23,39)', 'p.copyWithin(55,39,55)', 'p.copyWithin(55,23,39)'):
        page.evaluate('()=>{mock.modify=p=>{' + mutation + ';return p}}')
        page.click('#relay-check')
        expect(page.locator('#relay-feedback')).to_contain_text(
            re.compile('unexpected relay state|relay route mismatch|distinct, nonzero IDs', re.I))
        expect(page.locator('#relay-id')).to_be_empty()
        expect(page.locator('#relay-start')).to_be_hidden()
        page.evaluate('()=>{mock.modify=p=>p}')
        page.click('#relay-check')
        expect(page.locator('#relay-start')).to_be_enabled()
    assert all(q[4] == 1 for q in requests(page)[2:])


def test_relay_rejects_changed_start_and_unconfirmed_stop(page):
    prepare(page)
    page.evaluate('()=>{mock.modify=p=>{p[39]^=1;return p}}')
    start(page)
    expect(page.locator('#relay-feedback')).to_contain_text('Relay route mismatch')
    expect(page.locator('#relay-id')).to_be_empty()
    page.evaluate("""()=>{
        const stillActive=mock.relay.slice();
        mock.modify=p=>{p.set(stillActive.slice(14),14);return p};
    }""")
    page.click('#relay-stop')
    expect(page.locator('#relay-feedback')).to_contain_text('Unexpected relay state')
    expect(page.locator('#relay-stop')).to_be_enabled()
    page.evaluate('()=>{mock.modify=p=>p}')
    page.click('#relay-check')
    expect(page.locator('#relay-status')).to_contain_text('Relay off')
    expect(page.locator('#relay-stop')).to_be_hidden()
    assert [q[4] for q in requests(page)] == [1, 2, 3, 4, 1]


def test_relay_slow_profile_refusal_and_recheck(page):
    prepare(page)
    page.evaluate('()=>{mock.modify=p=>{mock.relay[14]=p[14]=1;p[13]=6;return p}}')
    start(page)
    expect(page.locator('#relay-feedback')).to_contain_text(re.compile('2,?500'))
    expect(page.locator('#relay-stop')).to_be_visible()
    expect(page.locator('#relay-start')).to_be_hidden()
    page.evaluate('()=>{mock.modify=p=>p}')
    page.click('#relay-check')
    expect(page.locator('#relay-start')).to_be_enabled()
    assert [q[4] for q in requests(page)] == [1, 2, 3, 1]


@pytest.mark.parametrize('width,height', [(320, 568), (726, 280)])
def test_relay_keyboard_and_small_viewports(page, width, height):
    page.set_viewport_size({'width': width, 'height': height})
    prepare(page)
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
    for selector in ('#relay-start', '#relay-copy', '#relay-stop', '#relay-check'):
        button = page.locator(selector)
        button.scroll_into_view_if_needed()
        expect(button).to_be_in_viewport(ratio=.95)
    page.locator('#relay-start').press('Enter')
    expect(page.locator('#modal-confirm')).to_be_disabled()
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
    page.locator('#modal-cancel').press('Enter')
    assert len(requests(page)) == 2


DETECT_FRAME = [0xc0, 0x08, 0x73, 0xc0]


def partial_reply(page, mode='recover', button='relay-check'):
    """Send the first eight decoded bytes only. Drive the USB clock explicitly."""
    page.clock.install(time='2026-12-01T12:00:00Z')
    page.clock.pause_at('2026-12-01T12:00:02Z')
    page.evaluate("""([mode,button])=>{
        const rx=kissDecoder(handleRealRxFrame,undefined,reportUsbProgress);
        const ack=encodeKissFrame(8,[0x46]);
        const write=current.writer.write;
        // Reproduce a 10-byte prefix and a 64-byte tail on the off-state reply.
        // In 'short' mode even seven decoded bytes occupy >10 wire bytes.
        const random=crypto.getRandomValues.bind(crypto);
        crypto.getRandomValues=a=>{
            if(a.length!==4)return random(a);
            a.set(mode==='short'?[0xc0,0xdb,3,4]:[1,2,3,4]);
            return a;
        };
        window.stall={detect:[],ack:()=>rx(ack)};
        mock.feed=p=>{
            const n=mode==='short'?7:mode==='wrong-serial'?13:8;
            if(mode==='wrong')p[7]^=1;
            if(mode==='wrong-role')p[1]^=1;
            if(mode==='wrong-serial')p[12]^=1;
            const frame=encodeKissFrame(0x77,p);
            const prefix=encodeKissFrame(0x77,p.slice(0,n)).slice(0,-1);
            const tail=frame.slice(prefix.length);
            stall.lengths=[prefix.length,tail.length];
            stall.begin=()=>rx(prefix);
            stall.more=()=>rx(tail.slice(0,1));
            stall.rest=()=>rx(tail.slice(1));
            stall.finish=()=>rx(tail);
            stall.full=()=>rx(frame);
            if(mode==='absent'||mode==='late')return;
            rx(prefix);
            if(mode==='complete')rx(tail);
            if(mode==='oversize') {
                rx(frame.slice(prefix.length,-1));
                rx(Uint8Array.of(1));
            }
        };
        current.writer.write=async raw=>{
            if(raw[1]!==8) {
                await write(raw);
                if(raw[1]===0x77&&mode==='write-late')await new Promise(f=>setTimeout(f,400));
                return;
            }
            stall.detect.push(Array.from(raw));
            if(mode==='reverse') {stall.ack();stall.full();return;}
            if(mode==='partial-again') {stall.more();return;}
            if(mode==='silent')return;
            stall.finish();
            if(mode==='recover'||mode==='write-late')stall.ack();
            if(mode==='wrong-ack')rx(encodeKissFrame(8,[0x47]));
        };
        document.getElementById(button).click();
    }""", [mode, button])
    assert page.evaluate('!!stall.lengths')


@pytest.mark.parametrize('role', ['relay', 'beacon'])
def test_stalled_private_status_recovered_once_after_350_ms(page, role):
    board(page)
    if role == 'beacon':
        page.click('#beacon summary')
    partial_reply(page, button=role+'-check')
    assert page.evaluate('stall.lengths') == [10, 64 if role == 'relay' else 110]
    page.clock.run_for(349)
    assert page.evaluate('state.busy && !stall.detect.length')
    page.clock.run_for(1)
    assert page.evaluate('stall.detect') == [DETECT_FRAME]
    expect(page.locator('#'+role+'-status')).to_contain_text('Relay off' if role == 'relay' else 'Sharing off')
    assert page.evaluate('!state.busy && !pending')
    page.clock.fast_forward(3000)
    assert page.evaluate('stall.detect') == [DETECT_FRAME]
    assert [q[:5] for q in requests(page)] == [b'BRL1\x01', b'BRL1\x01' if role=='relay' else b'BGS1\x01']


@pytest.mark.parametrize('complete', [False, True])
def test_stalled_reply_before_original_writer_resolves(page, complete):
    board(page)
    partial_reply(page, 'write-late')
    page.clock.run_for(380)
    assert page.evaluate('state.busy && !stall.detect.length')
    if complete:
        page.evaluate('stall.finish()')
    page.clock.run_for(21)
    assert page.evaluate('stall.detect') == ([] if complete else [DETECT_FRAME])
    expect(page.locator('#relay-status')).to_contain_text('Relay off')
    assert page.evaluate('!state.busy && !pending')
    assert [q[4] for q in requests(page)] == [1, 1]


def test_stalled_start_requires_ack_after_reply_and_never_retries(page):
    prepare(page)
    page.click('#relay-start')
    page.check('#confirm-hardware')
    partial_reply(page, 'hold-ack', 'modal-confirm')
    page.clock.run_for(350)
    assert page.evaluate('stall.detect') == [DETECT_FRAME]
    assert page.evaluate('state.busy && !!pending')
    expect(page.locator('#relay-status')).not_to_contain_text('Active')
    page.evaluate('stall.ack()')
    expect(page.locator('#relay-status')).to_contain_text('Active')
    page.clock.fast_forward(3000)
    assert [q[4] for q in requests(page)] == [1, 2, 3]
    assert page.evaluate('stall.detect') == [DETECT_FRAME]
    private = page.evaluate("events.filter(e=>e.op==='CMD_BEACON')")
    assert len(private) == 6
    assert all(e['hex']=='[redacted]' and e['note']=='Private payload' for e in private)
    assert page.evaluate("!state.kissLog.some(e=>e.opName==='CMD_BEACON')")


@pytest.mark.parametrize('mode', ['complete', 'absent', 'short', 'wrong', 'wrong-role',
                                  'wrong-serial', 'oversize', 'late'])
def test_stalled_recovery_requires_matching_partial_reply_with_time_left(page, mode):
    board(page)
    partial_reply(page, mode)
    if mode == 'late':
        page.clock.fast_forward(1450)
        page.evaluate('stall.begin()')
    page.clock.run_for(400)
    assert page.evaluate('stall.detect') == []
    page.clock.fast_forward(2600)
    assert page.evaluate('!state.busy && !pending && !stall.detect.length')
    assert [q[4] for q in requests(page)] == [1, 1]
    if mode == 'complete':
        expect(page.locator('#relay-status')).to_contain_text('Relay off')
    else:
        expect(page.locator('#relay-feedback')).to_contain_text('No matching reply')


def test_stalled_recovery_resets_on_progress_and_cancels_on_completion(page):
    board(page)
    partial_reply(page)
    page.clock.run_for(300)
    page.evaluate('stall.more()')
    page.clock.run_for(300)
    assert page.evaluate('state.busy && !stall.detect.length')
    page.evaluate('stall.rest()')
    page.clock.run_for(400)
    assert page.evaluate('!state.busy && !pending && !stall.detect.length')
    expect(page.locator('#relay-status')).to_contain_text('Relay off')


@pytest.mark.parametrize('change', ["changeSession({type:'none'})", 'identify(124)'])
def test_stalled_recovery_cancels_when_board_changes(page, change):
    board(page)
    partial_reply(page)
    page.clock.run_for(300)
    page.evaluate(change)
    page.clock.run_for(400)
    page.clock.fast_forward(2600)
    assert page.evaluate('!stall.detect.length && !pending')
    assert [q[4] for q in requests(page)] == [1, 1]
    expect(page.locator('#relay-check')).to_be_disabled()
    expect(page.locator('#relay-id')).to_be_empty()


@pytest.mark.parametrize('mode', ['silent', 'reverse', 'hold-ack', 'wrong-ack', 'partial-again'])
def test_stalled_start_original_timeout_and_no_late_success(page, mode):
    prepare(page)
    page.click('#relay-start')
    page.check('#confirm-hardware')
    partial_reply(page, mode, 'modal-confirm')
    page.clock.run_for(350)
    assert page.evaluate('stall.detect') == [DETECT_FRAME]
    page.clock.fast_forward(2149)
    assert page.evaluate('state.busy && !!pending')
    page.clock.run_for(1)
    expect(page.locator('#relay-feedback')).to_contain_text('may still be enabled')
    page.evaluate('()=>{stall.full();stall.ack()}')
    page.clock.fast_forward(3000)
    assert page.evaluate('!state.busy && !pending')
    assert page.evaluate('stall.detect') == [DETECT_FRAME]
    assert [q[4] for q in requests(page)] == [1, 2, 3]
    expect(page.locator('#relay-status')).not_to_contain_text('Active')
    expect(page.locator('#relay-stop')).to_be_enabled()


def tap(page, selector):
    page.click(selector)
    page.clock.run_for(50)  # the redraw waits for a frame


def timed(page, setup=board):
    """The checked board under a clock that only moves when the test moves it."""
    page.clock.install(time='2026-12-01T12:00:00Z')
    page.reload()
    expect(page.locator('#pipe-status-text')).to_contain_text('Simulator')
    page.click('#btn-ui-advanced')
    setup(page)
    page.clock.pause_at(page.evaluate('new Date(Date.now()+1000).toISOString()'))


def timed_prepare(page):
    timed(page)
    page.fill('#relay-destination', DEST.hex())
    tap(page, '#relay-prepare')
    expect(page.locator('#relay-start')).to_be_enabled()


def background(page):
    page.evaluate("""()=>{
        for(const hidden of [true,false]) {
            Object.defineProperty(document,'hidden',{configurable:true,value:hidden});
            document.dispatchEvent(new Event('visibilitychange'));
        }
    }""")


def ops(page):
    return [q[4] for q in requests(page)]


def test_relay_preparation_lease_ends_locally_and_a_check_does_not_renew_it(page):
    timed_prepare(page)
    age = page.locator('#relay-age')
    page.clock.run_for(300000)
    # The line is redrawn once a second, so it can be up to a second behind.
    expect(age).to_contain_text(re.compile(r'Prepared (4 min 59|5 min 0) s ago · about 5 min [01] s'))
    tap(page, '#relay-check')
    expect(age).to_contain_text('Prepared 5 min 0 s ago')
    page.clock.run_for(299000)
    expect(page.locator('#relay-start')).to_be_enabled()
    page.clock.run_for(2000)
    expect(page.locator('#relay-start')).to_be_disabled()
    expect(age).to_contain_text('more than 10 minutes old')
    expect(page.locator('#relay-label')).to_have_text('Preparation expired')
    # A board that still reports it, with a slower clock, does not reopen Start.
    tap(page, '#relay-check')
    expect(page.locator('#relay-start')).to_be_disabled()
    assert ops(page) == [1, 2, 1, 1]
    tap(page, '#relay-stop')
    page.fill('#relay-destination', DEST.hex())
    tap(page, '#relay-prepare')
    expect(page.locator('#relay-start')).to_be_enabled()
    assert ops(page) == [1, 2, 1, 1, 4, 2]


def test_relay_start_rechecks_the_lease_at_the_confirming_tap(page):
    timed_prepare(page)
    page.clock.run_for(598500)
    tap(page, '#relay-start')
    page.check('#confirm-hardware')
    page.clock.run_for(1500)
    tap(page, '#modal-confirm')
    expect(page.locator('#relay-feedback')).to_contain_text('Relay not started')
    expect(page.locator('#relay-start')).to_be_disabled()
    assert ops(page) == [1, 2]


def test_relay_active_countdown_is_an_estimate_and_never_becomes_off(page):
    timed_prepare(page)
    start(page)
    page.clock.run_for(50)
    age, status = page.locator('#relay-age'), page.locator('#relay-status')
    expect(status).to_contain_text('300 s left at this check')
    page.clock.run_for(100000)
    expect(age).to_contain_text(re.compile(r'Checked 1 min (39|40) s ago · about 3 min 2[01] s left'))
    expect(age).to_contain_text('estimate')
    assert age.get_attribute('role') is None and not age.get_attribute('aria-live')
    # A reply restarts the estimate from what the board said.
    page.evaluate('mock.relay.set([3,0,150,0,2],14)')
    tap(page, '#relay-check')
    expect(age).to_contain_text('about 2 min 30 s left')
    page.clock.run_for(151000)
    expect(age).to_contain_text('not confirmed')
    expect(page.locator('#relay-label')).to_have_text('Check required')
    expect(status).not_to_contain_text(re.compile('relay off', re.I))
    expect(page.locator('#relay-stop')).to_have_text('Stop relay')
    assert ops(page) == [1, 2, 3, 1]
    tap(page, '#relay-stop')
    expect(status).to_contain_text('Relay off')
    assert ops(page) == [1, 2, 3, 1, 4]


@pytest.mark.parametrize('event', ['background', 'sleep', 'profile'])
def test_relay_needs_a_new_check_after_an_interruption(page, event):
    timed_prepare(page)
    page.clock.run_for(5000)
    if event == 'background':
        background(page)
    elif event == 'sleep':
        page.clock.fast_forward(30000)  # one jump, as timers see it after a sleep
    else:
        page.evaluate('()=>{state.device.live.sf=state.device.live.sf===9?10:9;renderAll()}')
    page.clock.run_for(50)
    expect(page.locator('#relay-start')).to_be_disabled()
    expect(page.locator('#relay-age')).to_contain_text('Check status')
    expect(page.locator('#relay-stop')).to_be_enabled()
    assert ops(page) == [1, 2]  # nothing is asked by itself
    tap(page, '#relay-check')
    expect(page.locator('#relay-start')).to_be_enabled()
    expect(page.locator('#relay-age')).to_contain_text('Prepared ' + ('35' if event == 'sleep' else '5') + ' s ago')
    tap(page, '#relay-start')
    page.check('#confirm-hardware')
    background(page)
    tap(page, '#modal-confirm')
    expect(page.locator('#relay-feedback')).to_contain_text('Relay not started')
    assert ops(page) == [1, 2, 1]
    tap(page, '#relay-check')
    start(page)
    page.clock.run_for(50)
    expect(page.locator('#relay-status')).to_contain_text('Active')
    background(page)
    expect(page.locator('#relay-age')).to_contain_text('Check status')
    expect(page.locator('#relay-age')).not_to_contain_text('left')
    tap(page, '#relay-stop')
    expect(page.locator('#relay-status')).to_contain_text('Relay off')
    assert ops(page) == [1, 2, 1, 1, 3, 4]


def test_relay_prepared_elsewhere_starts_only_soon_after_a_check(page):
    timed(page)
    page.evaluate("""([id,dest])=>{
        mock.relay[14]=1; mock.relay.set([1,44],15); mock.relay.set([0,20],21);
        mock.relay.set(id,23); mock.relay.set(dest,39);
    }""", [list(ONWARD), list(DEST)])
    tap(page, '#relay-check')
    age, button = page.locator('#relay-age'), page.locator('#relay-start')
    expect(age).to_contain_text('did not see when')
    expect(button).to_be_enabled()
    page.clock.run_for(61000)
    expect(button).to_be_disabled()
    expect(age).to_contain_text('Check status')
    tap(page, '#relay-check')
    expect(button).to_be_enabled()
    assert ops(page) == [1, 1, 1]


def test_relay_late_old_board_reply_leaves_the_new_board_alone(page):
    transport = prepare(page)
    page.evaluate('()=>{mock.modify=p=>{mock.late=p}}')
    page.click('#relay-check')
    page.wait_for_function('!!mock.late')
    page.evaluate('identify(124)')
    page.evaluate('()=>{mock.feed(mock.late);mock.modify=p=>p}')
    for selector in ('#relay-id', '#relay-age'):
        expect(page.locator(selector)).to_be_empty()
    expect(page.locator('#relay-start')).to_be_hidden()
    assert transport not in page.locator('#relay').inner_text()
    assert ops(page) == [1, 2, 1]
