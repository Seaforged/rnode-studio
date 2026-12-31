"""Receiver record review over simulated USB. Synthetic keys only. No radio or location."""
import json
from hashlib import sha256

import pytest
from playwright.sync_api import expect

from test_gps import studio, page, usb
from test_relay_ui import board as relay_board, prepare as prepare_relay


PUBLIC = bytes(range(160, 224))
OTHER = bytes(range(100, 164))


def record(public=PUBLIC, **changes):
    """The fields and order printed by gps_share.py public."""
    identity = sha256(public).digest()[:16]
    name = sha256(b'rnodestudio.gps.v1').digest()[:10]
    return {'ok': True, 'mode': 'public', 'identity_hash': identity.hex(), 'public': public.hex(),
            'destination': sha256(name + identity).hexdigest()[:32], **changes}


def text(value):
    return json.dumps(value, separators=(',', ':'))


GOOD = record()


def count_writes(page):
    page.evaluate("""()=>{
        window.writes=0;
        const write=current.writer.write;
        current.writer.write=async raw=>{++writes;return write(raw)};
    }""")


def ready(page, sharing=True):
    """A verified board with Fixed relay checked, and Battery sharing too unless told otherwise."""
    relay_board(page)
    page.click('#beacon summary')
    if sharing:
        page.click('#beacon-check')
        expect(page.locator('#beacon-prepare')).to_be_enabled()
    page.click('#record summary')
    count_writes(page)


def review(page, value=None):
    page.fill('#record-input', text(GOOD) if value is None else value)
    page.click('#record-check')


def fields(page):
    return page.locator('#beacon-recipient').input_value(), page.locator('#relay-destination').input_value()


def discarded(page):
    expect(page.locator('#record-info')).to_be_hidden()
    expect(page.locator('#record-apply')).to_be_hidden()
    assert GOOD['public'] not in page.locator('#record').inner_text()
    expect(page.locator('#record-input')).to_have_value('')


def test_review_then_apply_fills_both_fields_without_usb_traffic(page):
    ready(page)
    page.fill('#beacon-interval', '60')
    before = page.evaluate('JSON.stringify([localStorage,sessionStorage])')
    review(page, text(GOOD) + '\r\n')
    info = page.locator('#record-info')
    for shown in (GOOD['identity_hash'], GOOD['destination'], GOOD['public'],
                  'does not show who supplied it', 'now empty'):
        expect(info).to_contain_text(shown)
    assert fields(page) == ('', '')
    page.click('#record-apply')
    assert fields(page) == (GOOD['public'], GOOD['destination'])
    discarded(page)
    expect(page.locator('#record-status')).to_contain_text('Nothing was prepared or sent')
    expect(page.locator('#beacon-interval')).to_have_value('60')
    for idle in ('#beacon-via', '#relay-onward'):
        expect(page.locator(idle)).to_have_value('')
    assert page.evaluate('writes') == 0
    assert page.evaluate('JSON.stringify([localStorage,sessionStorage])') == before
    # The filled value goes through the existing Prepare step.
    page.click('#relay-prepare')
    expect(page.locator('#relay-route')).to_contain_text(GOOD['destination'])


def test_apply_fills_only_the_checked_form(page):
    ready(page, sharing=False)
    review(page)
    expect(page.locator('#record-sharing')).to_contain_text('will not change')
    page.click('#record-apply')
    assert fields(page) == ('', GOOD['destination'])
    assert page.evaluate('writes') == 0


def test_review_names_manual_values_and_refuses_a_later_edit(page):
    ready(page)
    page.fill('#beacon-recipient', OTHER.hex())
    review(page)
    expect(page.locator('#record-sharing')).to_contain_text('Replaces ' + OTHER.hex())
    page.fill('#beacon-recipient', '12' * 64)
    page.click('#record-apply')
    assert fields(page) == ('12' * 64, '')
    expect(page.locator('#record-feedback')).to_contain_text('Review the record again')
    discarded(page)
    review(page)
    page.click('#record-apply')
    assert fields(page) == (GOOD['public'], GOOD['destination'])


@pytest.mark.parametrize('action', ['cancel', 'close', 'edit'])
def test_cancel_close_or_edit_ends_the_review_without_changes(page, action):
    ready(page)
    page.fill('#beacon-recipient', OTHER.hex())
    review(page)
    expect(page.locator('#record-apply')).to_be_visible()
    if action == 'cancel':
        page.click('#record-cancel')
    elif action == 'close':
        page.click('#record summary')
        page.click('#record summary')
    else:
        page.fill('#record-input', text(record(OTHER)))
        expect(page.locator('#record-info')).to_be_hidden()
        page.fill('#record-input', '')
    discarded(page)
    assert fields(page) == (OTHER.hex(), '')
    assert page.evaluate('writes') == 0


MARK = 'c0ffee' * 5 + 'c0'
BAD = {
    'other public key': text({**GOOD, 'public': OTHER.hex()}),
    'other hash': text({**GOOD, 'identity_hash': MARK}),
    'other destination': text({**GOOD, 'destination': MARK}),
    'short key': text({**GOOD, 'public': GOOD['public'][:-2]}),
    'long hash': text({**GOOD, 'identity_hash': GOOD['identity_hash'] + '00'}),
    'empty signing half': text(record(bytes(range(1, 33)) + bytes(32))),
    'number': text({**GOOD, 'destination': 12345}),
    'not ok': text({**GOOD, 'ok': 1}),
    'receive mode': text({**GOOD, 'mode': 'receive'}),
    'missing field': text({k: v for k, v in GOOD.items() if k != 'destination'}),
    'extra field': text({**GOOD, 'note': MARK}),
    'repeated field': text(GOOD)[:-1] + ',"destination":"' + GOOD['destination'] + '"}',
    'list': text([GOOD]),
    'null': 'null',
    'cut off': text(GOOD)[:-9],
    'bare key': GOOD['public'],
    'empty': '   ',
    'oversized': text(GOOD) + ' ' * 1024,
}
PRIVATE = {
    'private field': text({**GOOD, 'private_key': MARK}),
    'key file': '-----BEGIN PRIVATE KEY-----\n' + MARK,
    'config': '[reticulum]\n  enable_transport = No\n[interfaces]\n  [[RNode]]\n  passphrase = ' + MARK,
}


def test_bad_or_private_input_is_refused_without_echo(page):
    ready(page)
    page.fill('#beacon-recipient', OTHER.hex())
    for name, value in {**BAD, **PRIVATE}.items():
        review(page, value)
        feedback = page.locator('#record-feedback')
        expect(feedback, name).to_contain_text('private' if name in PRIVATE else 'Not accepted')
        discarded(page)
        shown = page.locator('body').inner_text()
        assert MARK not in shown and 'passphrase =' not in shown, name
        assert fields(page) == (OTHER.hex(), ''), name
        page.fill('#record-input', 'x')
        expect(feedback).to_be_empty()
    assert page.evaluate('writes') == 0


@pytest.mark.parametrize('flags', [1, 3])
def test_prepared_or_active_sharing_refuses_review_and_apply(page, flags):
    ready(page)
    review(page)
    page.evaluate("""flags=>{
        mock.beacon.set([flags,0,30,1,44],14);
        mock.beacon.fill(0x42,21,101);
    }""", flags)
    page.click('#beacon-check')
    expect(page.locator('#beacon-stop')).to_be_visible()
    discarded(page)
    expect(page.locator('#record-check')).to_be_disabled()
    expect(page.locator('#record-status')).to_contain_text('prepared or may be active')
    assert fields(page) == ('', '')


def test_prepared_relay_refuses_review(page):
    prepare_relay(page)
    page.click('#record summary')
    page.fill('#record-input', text(GOOD))
    expect(page.locator('#record-check')).to_be_disabled()


def test_apply_rechecks_state_that_has_not_been_drawn(page):
    """The click handler decides for itself. It does not rely on the last redraw."""
    ready(page)
    review(page)
    expect(page.locator('#record-apply')).to_be_visible()
    page.evaluate("()=>{current.identityEpoch=(current.identityEpoch??0)+1;el('record-apply').click()}")
    assert fields(page) == ('', '')
    discarded(page)


@pytest.mark.parametrize('change', [
    'identify(124)',
    "changeSession({type:'none'})",
    'expectReset()',
    'handleRealRxFrame(0x50,Uint8Array.of(1,87))',
])
def test_changed_target_discards_the_review(page, change):
    ready(page)
    review(page)
    expect(page.locator('#record-apply')).to_be_visible()
    page.evaluate('()=>{' + change + '}')
    discarded(page)
    expect(page.locator('#record-check')).to_be_disabled()
    assert fields(page) == ('', '')


def test_target_change_during_validation_shows_no_review(page):
    ready(page)
    page.fill('#record-input', text(GOOD))
    page.evaluate("()=>{el('record-check').click();identify(124)}")
    page.wait_for_timeout(100)
    discarded(page)


def test_simulator_and_unchecked_board_cannot_review(page):
    page.click('[data-adv-tab="gps"]')
    page.click('#record summary')
    expect(page.locator('#record-check')).to_be_disabled()
    expect(page.locator('#record-status')).to_contain_text('Connect a verified')
    page.click('[data-adv-tab="overview"]')
    usb(page)
    expect(page.locator('#record-check')).to_be_disabled()
    expect(page.locator('#record-status')).to_contain_text('Check status')
