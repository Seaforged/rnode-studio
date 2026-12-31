"""Reviewed Transport host export over a simulated USB board. Synthetic values only. No radio, port or profile."""
import importlib.util
import io
from pathlib import Path

import pytest
from playwright.sync_api import expect

from test_gps import studio, page
from test_receiver_record import count_writes
from test_relay_ui import prepare as prepare_relay
from test_tool_ui import report_usb, set_radio


WINDOWS, LINUX = 'COM7', '/dev/serial/by-id/usb-Example_RNode-if00'
CORE = '[reticulum]\nshare_instance = no\nenable_transport = yes\n[interfaces]\n'
RADIO = ('[[RNode on USB]]\ntype = RNodeInterface\nenabled = yes\nport = {port}\nfrequency = 915000000\n'
         'bandwidth = 125000\ntxpower = 14\nspreadingfactor = 8\ncodingrate = 5\n')
LISTENER = '[[Local hub]]\ntype = TCPServerInterface\nenabled = yes\nlisten_ip = 127.0.0.1\nlisten_port = {listen}\n'


def usb_profile():
    """Linux Messenger's profile review, read from the source tree. It opens nothing."""
    path = Path(__file__).resolve().parents[2] / 'linux/usb_profile.py'
    if not path.is_file():
        pytest.skip('linux/usb_profile.py is not part of the Studio package')
    spec = importlib.util.spec_from_file_location('usb_profile', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def contract(text, windows, listen=None):
    """The frozen shape, read with Reticulum's own parser. The radio section must also be exactly what the
    existing USB profile review writes for the same values, so its limits and canonical form are reused."""
    profile = usb_profile()
    data = text.encode('ascii')
    parsed = profile._parser().ConfigObj(io.BytesIO(data).readlines(), raise_errors=True, interpolation=False)
    assert list(parsed) == ['reticulum', 'interfaces']
    assert dict(parsed['reticulum']) == {'share_instance': 'no', 'enable_transport': 'yes'}
    interfaces = parsed['interfaces']
    assert list(interfaces) == ['RNode on USB'] + (['Local hub'] if listen else [])
    if listen:
        assert dict(interfaces['Local hub']) == {'type': 'TCPServerInterface', 'enabled': 'yes',
                                                 'listen_ip': '127.0.0.1', 'listen_port': str(listen)}
    radio = text[len(CORE):].split('[[Local hub]]')[0]
    direct = (CORE.replace('enable_transport = yes', 'enable_transport = no') + radio).encode('ascii')
    assert profile.review(direct, windows=windows)['config'] == direct
    return dict(interfaces['RNode on USB'])


def board(page, power='14'):
    """An identified USB board, with the host card open and every later USB write counted."""
    report_usb(page, 7)
    page.evaluate("navigator.clipboard.writeText=async text=>{window.copied=text}")
    if power:
        set_radio(page, 'inp-txp', power)
    page.click('[data-adv-tab="rns"]')
    if page.locator('#host').get_attribute('open') is None:
        page.click('#host summary')
    count_writes(page)


def choose(page, port=WINDOWS, listen=None):
    page.check('#host-role')
    page.fill('#host-port', port)
    page.set_checked('#host-listener', listen is not None)
    if listen is not None:
        page.fill('#host-listen-port', str(listen))


def review(page, *args, **kwargs):
    choose(page, *args, **kwargs)
    page.click('#host-check')


def shown(page):
    expect(page.locator('#host-info')).to_be_visible()
    return page.text_content('#host-file')


def refused(page, *words):
    expect(page.locator('#host-info')).to_be_hidden()
    for word in words:
        expect(page.locator('#host-feedback')).to_contain_text(word)


def untouched(page):
    assert page.evaluate('[window.writes, window.copied ?? null]') == [0, None]


@pytest.mark.parametrize('port,windows', [(WINDOWS, True), (LINUX, False)])
def test_review_names_everything_and_exports_exactly_the_reviewed_file(page, port, windows):
    board(page)
    stored = page.evaluate('JSON.stringify(localStorage)')
    before = page.text_content('#rns-output')
    expect(page.locator('#host-check')).to_be_disabled()  # the role is an explicit choice
    expect(page.locator('#host-status')).to_contain_text('role')
    review(page, port, 4242)
    expected = CORE + RADIO.format(port=port) + LISTENER.format(listen=4242)
    assert shown(page) == expected
    for words in ('Transport host', port, 'Windows' if windows else 'Linux', '915000000 Hz', '125000 Hz',
                  'Spreading factor: 8', '4/5', '14 dBm', 'not set by this file', '127.0.0.1 port 4242',
                  'share_instance = no', 'enable_transport = yes', 'TX power', 'not applied'):
        expect(page.locator('#host-summary')).to_contain_text(words)
    for words in ('configuration file only', 'not a radio test', 'transmits by itself', 'fixed relay', 'mailbox'):
        expect(page.locator('#host-info')).to_contain_text(words)
    page.click('#host-copy')
    expect(page.locator('#host-status')).to_contain_text('Copied')
    assert page.evaluate('window.copied') == expected
    with page.expect_download() as download:
        page.click('#host-download')
    assert download.value.suggested_filename == 'interface.config'
    assert download.value.path().read_bytes() == expected.encode('ascii')
    assert contract(expected, windows, 4242)['port'] == port
    # Nothing went to the board or into browser storage, and the other exports are as they were.
    assert page.evaluate('[window.writes, JSON.stringify(localStorage)]') == [0, stored]
    assert page.text_content('#rns-output') == before
    assert page.input_value('#rns-target') == 'generic'
    assert page.evaluate("state.device.editedRadio.has('txp')")  # still an edit waiting for Apply


def test_radio_only_file_from_values_the_board_reports(page):
    board(page)
    set_radio(page, 'inp-lt-alock', '0.29')  # the pinned driver would send 0.28 %
    review(page, LINUX)
    refused(page, 'airtime', '0.28')
    page.click('[data-adv-tab="radio"]')
    page.fill('#inp-st-alock', '33')
    page.fill('#inp-lt-alock', '0.25')
    page.click('#btn-apply-radio')
    page.wait_for_function('() => !state.busy && !state.device.editedRadio.size && state.device.txp===14')
    page.click('[data-adv-tab="rns"]')
    count_writes(page)
    review(page, LINUX)
    expected = CORE + RADIO.format(port=LINUX) + 'airtime_limit_short = 33\nairtime_limit_long = 0.25\n'
    assert shown(page) == expected
    for words in ('as this board reports', 'short: 33 %', 'long: 0.25 %', 'Local application listener: none'):
        expect(page.locator('#host-summary')).to_contain_text(words)
    found = contract(expected, False)
    assert (found['airtime_limit_short'], found['airtime_limit_long']) == ('33', '0.25')
    assert page.evaluate('window.writes') == 0


def test_numeric_bounds_and_port_shapes(page):
    board(page)
    for listen in ('1023', '65536', '0', '80', '01024', '4242.0', '4e3', ' ', 'abc', '-4242'):
        review(page, WINDOWS, listen)
        refused(page, '1024 to 65535')
    for listen in (1024, 65535):
        review(page, WINDOWS, listen)
        assert shown(page).endswith(f'listen_port = {listen}\n')
    for port in ('', ' ', 'com7', 'COM0', 'COM1000', 'COM 7', '/dev/../etc/x', '/dev//ttyACM0', '/dev/tty ACM0',
                 '/dev/ttyACM0/', 'ttyACM0', 'ble://RNode 9A2C', 'tcp://10.0.0.1', '10.0.0.1', 'AA:BB:CC:DD:EE:FF'):
        review(page, port)
        refused(page, 'COM5', '/dev/serial/by-id')
    for port in ('COM1', 'COM999', '/dev/ttyACM0'):
        review(page, port)
        assert f'port = {port}\n' in shown(page)
    for field, wrong, right, words in (('inp-txp', '17', '13', '13 or 14 dBm'), ('inp-freq', '433.775', '868', '863'),
                                       ('inp-freq', '880', '902', '863'), ('inp-bw', '62500', '500000', '125000'),
                                       ('inp-sf', '6', '12', 'Spreading factor')):
        set_radio(page, field, wrong)
        page.click('#host-check')
        refused(page, words)
        set_radio(page, field, right)
        page.click('#host-check')
        shown(page)
    expected = CORE + RADIO.format(port='/dev/ttyACM0').replace('915000000', '902000000').replace(
        'bandwidth = 125000', 'bandwidth = 500000').replace('txpower = 14', 'txpower = 13').replace(
        'spreadingfactor = 8', 'spreadingfactor = 12')
    assert shown(page) == expected
    contract(expected, False)
    untouched(page)


def test_missing_and_unknown_targets_are_refused(page):
    page.click('[data-adv-tab="rns"]')
    page.click('#host summary')
    page.check('#host-role')
    expect(page.locator('#host-check')).to_be_disabled()  # the simulator is not a board
    expect(page.locator('#host-status')).to_contain_text('USB')
    page.evaluate("changeSession({type:'none'})")
    expect(page.locator('#host-check')).to_be_disabled()
    expect(page.locator('#host-status')).to_contain_text('USB')
    board(page, power=None)
    # Studio's own defaults are not what a board reported, and one typed value does not vouch for the rest.
    page.evaluate("state.device.radioSource='defaults';renderAll()")
    review(page)
    refused(page, 'Studio’s defaults are not exported', 'frequency', 'TX power')
    set_radio(page, 'inp-txp', '14')
    page.click('#host-check')
    refused(page, 'frequency')
    assert 'TX power' not in page.locator('#host-feedback').inner_text()
    # An unreadable identity is an unknown board.
    page.evaluate("handleRealRxFrame(0x55, Uint8Array.of(0xf8))")
    expect(page.locator('#host-check')).to_be_disabled()
    expect(page.locator('#host-status')).to_contain_text('USB')
    assert page.evaluate('window.copied ?? null') is None


def test_changed_target_or_values_invalidate_the_review(page):
    board(page)
    review(page, WINDOWS, 4242)
    shown(page)
    # A board reply can arrive before the next redraw: the export checks again by itself.
    assert page.evaluate("state.device.sf=9; el('host-copy').click(); window.copied ?? null") is None
    refused(page, 'changed', 'Nothing was exported')
    page.click('#host-check')  # the page and the board's last report now disagree
    refused(page, 'now reports another spreading factor', 'Poll Device')
    page.evaluate("state.device.sf=8; renderAll()")
    page.click('#host-check')
    shown(page)
    set_radio(page, 'inp-freq', '868')  # an edit elsewhere, seen on the next redraw
    refused(page, 'changed')
    page.click('#host-check')
    assert 'frequency = 868000000\n' in shown(page)
    report_usb(page, 8)  # another board on the same port
    refused(page)
    assert page.evaluate("[el('host-role').checked, el('host-port').value, el('host-listen-port').value]") == [
        False, '', '']
    expect(page.locator('#host-check')).to_be_disabled()
    assert page.evaluate('window.copied ?? null') is None


def test_cancel_and_every_entry_discard_the_review_without_exporting(page):
    board(page)
    direct = page.text_content('#rns-output')
    review(page, WINDOWS, 4242)
    shown(page)
    page.click('#host-cancel')
    refused(page)
    for change in (lambda: page.fill('#host-port', 'COM8'), lambda: page.fill('#host-listen-port', '4243'),
                   lambda: page.uncheck('#host-listener'), lambda: page.uncheck('#host-role'),
                   lambda: page.click('#host summary')):
        review(page, WINDOWS, 4242)
        shown(page)
        change()
        page.wait_for_function("() => el('host-info').hidden && !el('host-file').textContent")
        if page.locator('#host').get_attribute('open') is None:
            page.click('#host summary')
    review(page, WINDOWS, 4242)
    shown(page)
    # A board reset clears the card at once, before the next redraw.
    assert page.evaluate("clearBoardDrafts(); [el('host-check').disabled, el('host-info').hidden, "
                         "el('host-role').checked, el('host-port').value]") == [True, True, False, '']
    untouched(page)
    # The other exporter keeps its own port entry and output.
    assert (page.input_value('#rns-port'), page.text_content('#rns-output')) == ('', direct)


def test_a_prepared_session_on_the_board_blocks_the_review(page):
    prepare_relay(page)
    page.click('[data-adv-tab="rns"]')
    page.click('#host summary')
    page.check('#host-role')
    expect(page.locator('#host-check')).to_be_disabled()
    expect(page.locator('#host-status')).to_contain_text('prepared')
    assert page.evaluate("el('host-info').hidden")
