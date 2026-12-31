"""Last sharing session: the private BGD1 op 1 read with a simulated USB board.
Synthetic summaries only. No device, radio or location."""
import struct

import pytest
from playwright.sync_api import expect

from test_gps import studio, page  # noqa: F401
from test_beacon_ui import RECIPIENT, board, confirm, prepare

# usb_stop_counts from the private firmware's BGD1 host fixture (synthetic).
FIXTURE = bytes.fromhex('c0774247443101dbdcdbdd5a1d00000004000303dbdcdbdd5a16000a4f1109'
                        '000d0001000d00080003000600020001000200c800010001c0')
EMPTY = (0, 0xffff, 0xffff) + (0,) * 9


def unescape(frame):
    out, data = bytearray(), iter(frame[2:-1])
    for byte in data:
        out.append({0xdc: 0xc0, 0xdd: 0xdb}[next(data)] if byte == 0xdb else byte)
    return bytes(out)


def summary(state=3, reason=3, tag=bytes.fromhex('c0db5a16'), flags=9, uptime=675601,
            fields=(13, 1, 13, 8, 3, 6, 2, 1, 2, 200, 1, 1), result=0):
    """The 36 bytes after the echoed header, in firmware order."""
    return bytes([result, state, reason]) + tag + struct.pack('>IB12H', uptime, flags, *fields)


def answer(page, body):
    """The board answers each BGD1 read with this body, or stays silent."""
    page.evaluate('body=>{window.diagReply=body&&(r=>Uint8Array.from([...r.slice(0,13),...body]))}',
                  list(body) if body else None)


def read(page, text, timeout=None):
    page.evaluate("el('beacon-last-status').textContent=''")  # a repeated status must be fresh
    page.click('#beacon-last-read')
    expect(page.locator('#beacon-last-status')).to_contain_text(text, timeout=timeout)


def diag_requests(page):
    return [bytes(r) for r in page.evaluate('requests') if bytes(r[:4]) == b'BGD1']


def test_reads_on_demand_and_correlates_only_the_confirmed_prepare(page):
    assert unescape(FIXTURE)[13:] == summary()
    assert page.evaluate("renderAll(),el('beacon-last-read').disabled")
    prepare(page)
    nonce = bytes(page.evaluate('requests')[1][5:9])
    expect(page.locator('#beacon-last-read')).to_be_enabled()
    assert diag_requests(page) == []
    answer(page, summary(tag=nonce))
    read(page, 'This preparation')
    fields = page.locator('#beacon-last-fields')
    for text in ['Ended · Stopped over USB', 'Sharing time13 s',
                 'Fresh GPS epochs8 · first 1 s · last 13 s · longest gap 3 s', 'Reports encoded6',
                 'Longest wait for modem200 ms', 'Dropped before handoff1 aged out · 2 withdrawn · 1 discarded at end',
                 'Handed to modem2', 'Modem completed1', 'Modem failed1']:
        expect(fields).to_contain_text(text)
    expect(page.locator('#beacon-last-limits')).to_be_visible()
    sent = diag_requests(page)
    assert len(sent) == 1 and len(sent[0]) == 13 and sent[0][4] == 1
    assert int.from_bytes(sent[0][9:13], 'big') == 123 and sent[0][5:9] != nonce
    assert page.evaluate("!state.kissLog.some(e=>e.opName==='CMD_BEACON')")
    assert all(e['hex'] == '[redacted]' for e in page.evaluate("events.filter(e=>e.op==='CMD_BEACON')"))
    # The same board later holds nothing: Studio says so without naming a cause.
    answer(page, summary(0, 0, bytes(4), 0, 5000, EMPTY))
    read(page, 'None since boot')
    expect(page.locator('#beacon-last-status')).to_contain_text('earlier in this page')
    expect(fields).to_be_hidden()
    page.evaluate("changeSession({type:'none'})")
    expect(page.locator('#beacon-last-status')).not_to_contain_text('None since boot')
    expect(page.locator('#beacon-last-read')).to_be_disabled()


def test_unknown_sessions_reasons_and_silence_stay_unknown(page):
    board(page)
    assert page.evaluate("sendKissCommand(0x77,[66,71,68,49,1,1,2,3,4,0,0,0,123]).then(()=>false,()=>true)")
    answer(page, summary(reason=0xee))
    read(page, 'Earlier or unknown session')
    fields = page.locator('#beacon-last-fields')
    expect(fields).to_contain_text('Unknown reason (code 238)')
    answer(page, summary(3, 9, bytes.fromhex('0badf00d'), 0, 1, EMPTY))
    read(page, 'Earlier or unknown session')
    expect(fields).to_contain_text('replacement preparation failed key setup')
    expect(fields).to_contain_text('Never started')
    answer(page, summary(0, 0, bytes(4), 0, 0, (0,) * 12, result=1))
    read(page, 'Unsupported')
    expect(fields).to_be_hidden()
    answer(page, None)
    read(page, 'Unanswered', timeout=4000)
    page.click('#beacon-check')
    expect(page.locator('#beacon-status')).to_contain_text('Sharing off')
    assert [r[4] for r in diag_requests(page)] == [1, 1, 1, 1]
    assert page.evaluate('requests.length') == 6


def test_failed_replacement_keeps_the_last_confirmed_prepare(page):
    prepare(page)
    first = bytes(page.evaluate('requests')[1][5:9])
    page.click('#beacon-stop')
    expect(page.locator('#beacon-status')).to_contain_text('Sharing off')
    page.evaluate('()=>{window.changeReply=p=>{p[13]=5;return p}}')
    page.fill('#beacon-recipient', RECIPIENT.hex())
    page.click('#beacon-prepare')
    expect(page.locator('#beacon-feedback')).to_contain_text('could not create a session')
    failed = bytes([r for r in page.evaluate('requests') if r[2] == 83 and r[4] == 2][-1][5:9])
    assert failed != first
    # Failed key setup assigns no tag, so the cleared session keeps the record.
    answer(page, summary(3, 3, first, 0, 9000, EMPTY))
    read(page, 'This preparation')
    expect(page.locator('#beacon-last-fields')).to_contain_text('Ended · Stopped over USB')
    answer(page, summary(1, 0, failed, 0, 9000, EMPTY))
    read(page, 'Earlier or unknown session')


def test_snapshots_clear_before_start_stop_and_replacement(page):
    prepare(page)
    tag = bytes(page.evaluate('requests')[1][5:9])
    status, fields = page.locator('#beacon-last-status'), page.locator('#beacon-last-fields')
    page.evaluate("""()=>{window.observed=[];window.changeReply=p=>{
        observed.push([p[4], el('beacon-last-status').textContent, el('beacon-last-fields').hidden]);
        return p;
    }}""")
    answer(page, summary(1, 0, tag, 0, 460, EMPTY))
    read(page, 'This preparation')
    confirm(page)
    expect(page.locator('#beacon-status')).to_contain_text('Active')
    expect(fields).to_be_hidden()
    answer(page, summary(2, 0, tag, 7, 990, (0, 0, 0, 1, 0, 1, 0, 0, 0, 0, 0, 0)))
    read(page, 'This preparation')
    expect(fields).to_contain_text('State at read')
    expect(fields).to_contain_text('1 waiting at read')
    page.click('#beacon-stop')
    expect(page.locator('#beacon-status')).to_contain_text('Sharing off')
    expect(fields).to_be_hidden()
    answer(page, summary(tag=tag))
    read(page, 'This preparation')
    page.fill('#beacon-recipient', RECIPIENT.hex())
    page.click('#beacon-prepare')
    expect(page.locator('#beacon-status')).to_contain_text('Prepared')
    expect(fields).to_be_hidden()
    expect(status).to_be_empty()
    assert page.evaluate('observed') == [[op, '', True] for op in (3, 4, 2)]
    read(page, 'Earlier or unknown session')
    new_tag = bytes([r for r in page.evaluate('requests') if r[2] == 83 and r[4] == 2][-1][5:9])
    answer(page, summary(1, 0, new_tag, 0, 1100, EMPTY))
    read(page, 'This preparation')


def test_invalid_summary_cannot_replace_facts_with_contradictions(page):
    board(page)
    fields = page.locator('#beacon-last-fields')
    answer(page, summary())
    read(page, 'Earlier or unknown session')
    expect(fields).to_be_visible()
    for invalid in [
        summary(result=1),  # refusals have no data
        summary(0, 0, bytes.fromhex('01020304'), 0, 42, EMPTY),
        summary(0, 0, bytes(4), 0, 42, (1, *EMPTY[1:])),
        summary(1, 0, flags=1, fields=EMPTY),
        summary(2, 0, flags=0, fields=EMPTY),
        summary(2, 3, flags=1, fields=EMPTY),
        summary(2, 0, flags=5),  # queued without a fix
        summary(2, 0),  # discarded at end while running
        summary(flags=3, fields=EMPTY),  # ended with active fix
        summary(reason=9, flags=1, fields=EMPTY),
        summary(reason=5, flags=0, fields=EMPTY),
        summary(flags=1, fields=(0,) * 12),  # no epochs requires both sentinels
        summary(fields=(13, 1, 0xffff, 8, 3, 6, 2, 1, 2, 200, 1, 1)),
        summary(fields=(13, 2, 1, 8, 3, 6, 2, 1, 2, 200, 1, 1)),
        summary(fields=(13, 1, 14, 8, 3, 6, 2, 1, 2, 200, 1, 1)),
        summary(fields=(13, 1, 13, 8, 15, 6, 2, 1, 2, 200, 1, 1)),
        summary(fields=(13, 1, 13, 8, 3, 6, 2, 1, 2, 2000, 1, 1)),
    ]:
        answer(page, invalid)
        read(page, 'Unreadable')
        expect(fields).to_be_hidden()
    # Zero can be a valid tag or time. Saturated epoch counts and unknown
    # termination codes are representable. Recovery needs no reconnection.
    answer(page, summary(3, 238, bytes(4), 1, 10, (3, 0, 1, 65535, 1, 1, 1, 0, 0, 1999, 1, 0)))
    read(page, 'Earlier or unknown session')
    expect(fields).to_contain_text('Unknown reason (code 238)')
    expect(fields).to_contain_text('65535 or more')


def test_mismatched_malformed_late_and_cross_board_replies_never_replace_newer_state(page):
    board(page)
    page.evaluate("""body=>{window.diagReply=r=>{
        const reply=Uint8Array.from([...r.slice(0,13),...body]);
        const nonce=reply.slice();nonce[5]^=1;feedReply(nonce);
        const serial=reply.slice();serial[12]^=1;feedReply(serial);
        feedReply(reply.slice(0,-1));
        return reply;
    }}""", list(summary()))
    read(page, 'Earlier or unknown session')
    fields = page.locator('#beacon-last-fields')
    expect(fields).to_contain_text('Stopped over USB')
    answer(page, summary(fields=(13, 1, 13, 8, 3, 7, 2, 1, 2, 200, 1, 1)))  # one encode unaccounted
    read(page, 'Unreadable')
    expect(fields).to_be_hidden()
    late = "body=>feedReply(Uint8Array.from([...held.slice(0,13),...body]))"
    page.evaluate('()=>{window.diagReply=r=>{window.held=r;return null}}')
    read(page, 'Unanswered', timeout=4000)
    answer(page, summary(reason=4))
    read(page, 'Earlier or unknown session')
    page.evaluate(late, list(summary(reason=1)))
    expect(fields).to_contain_text('Board button')
    expect(fields).not_to_contain_text('Lease expired')
    page.evaluate('()=>{window.diagReply=r=>{window.held=r;return null}}')
    read(page, 'Reading')
    page.evaluate('identify(124)')
    page.evaluate(late, list(summary()))
    expect(fields).to_be_hidden()
    expect(page.locator('#beacon-last-read')).to_be_disabled()
    assert 'Board button' not in page.locator('#beacon').inner_text()


@pytest.mark.parametrize('width,height', [(320, 568), (1280, 800)])
def test_last_session_fits_narrow_and_wide(page, width, height):
    page.set_viewport_size({'width': width, 'height': height})
    board(page)
    answer(page, summary())
    read(page, 'Earlier or unknown session')
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
    button = page.locator('#beacon-last-read')
    button.scroll_into_view_if_needed()
    expect(button).to_be_in_viewport(ratio=.95)
