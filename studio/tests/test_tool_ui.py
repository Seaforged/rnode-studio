"""Studio export privacy, the Messenger profile and the disconnected console, without a real serial port."""
import importlib.util
import sys
import threading
from pathlib import Path

import pytest
from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import serve  # noqa: E402


@pytest.fixture(scope='module')
def studio():
    with serve.make_server(0) as server, sync_playwright() as playwright:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        browser = playwright.chromium.launch(channel='chrome', headless=True)
        try:
            yield browser, f'http://127.0.0.1:{server.server_port}/'
        finally:
            browser.close()
            server.shutdown()
            thread.join()


@pytest.fixture
def page(studio):
    browser, url = studio
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    # Keep the system clipboard untouched.
    page.add_init_script("""Object.defineProperty(navigator, 'clipboard', {
        value: {writeText: async text => {window.copied = text}}
    })""")
    try:
        page.goto(url)
        expect(page.locator('#pipe-status-text')).to_contain_text('Simulator')
        page.click('#btn-ui-advanced')
        page.click('[data-adv-tab="rns"]')
        page.select_option('#rns-transport', 'usb-win')
        yield page
        assert not errors
    finally:
        page.close()


def report_usb(page, serial):
    page.evaluate("""async serial => {
        const {product, model} = virtual.board;
        virtual.rom.set(RNodeProvision.identity({product,model,hwrev:1,serial,timestamp:1794960000}));
        if (current.type !== 'usb') changeSession({type:'usb',ready:false,writer:{
            async write(frame){
                kissDecoder((cmd,data)=>handleVirtualRNodeCommand(cmd,Array.from(data)))(frame);
            }
        }});
        else handleRealRxFrame(KISS.CMD_ROM_READ,virtual.rom.slice());
        // A new identity requires a complete poll. Setting ready=true would
        // bypass the gate and leave the duplicate-report quarantine active.
        await pollDeviceHandshake();
    }""", serial)


@pytest.mark.parametrize('prefix', ['', 'basic-'])
def test_ifac_passphrase_is_private_in_both_previews_but_exported(page, prefix):
    page.fill('#rns-port', 'COM7')
    secret = 'sample # IFAC'
    page.fill('#rns-pass', secret)
    assert secret not in page.text_content('body')
    for mode in ('', 'basic-'):
        assert 'passphrase hidden' in page.text_content(f'#{mode}rns-output')
    if prefix:
        page.click('#btn-ui-basic')
        page.click('[data-basic-tab="config"]')
    notice = page.locator(f'#{prefix}rns-secret-note')
    expect(notice).to_be_visible()
    expect(notice).to_contain_text('plain text')
    for button in ('copy', 'dl'):
        expect(page.locator(f'#{prefix}btn-{button}-rns')).to_have_attribute(
            'aria-describedby', prefix + 'rns-secret-note')
    assert page.locator(f'#{prefix}rns-output').evaluate('e => e.scrollWidth <= e.clientWidth')
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    page.click(f'#{prefix}btn-copy-rns')
    copied = page.evaluate('window.copied')
    assert '  passphrase = "sample # IFAC"' in copied
    assert 'passphrase hidden' not in copied
    with page.expect_download() as download:
        page.click(f'#{prefix}btn-dl-rns')
    assert download.value.path().read_text(encoding='utf8') == copied + '\n'
    assert secret not in page.text_content('body')


def test_switching_usb_identity_clears_private_fields_and_all_endpoints(page):
    report_usb(page, 7)
    page.fill('#rns-port', 'COM7')
    page.fill('#rns-pass', 'sample-secret')
    page.fill('#rns-netname', 'example')
    page.select_option('#rns-transport', 'tcp')
    page.fill('#rns-port', '10.0.0.27')
    report_usb(page, 8)
    for key in ('pass', 'netname', 'port'):
        expect(page.locator('#rns-' + key)).to_have_value('')
    expect(page.locator('#rns-secret-note')).to_be_hidden()
    page.select_option('#rns-transport', 'usb-win')
    expect(page.locator('#rns-port')).to_have_value('')
    expect(page.locator('#btn-dl-rns')).to_be_disabled()
    page.fill('#rns-port', 'COM8')
    page.select_option('#rns-type', 'RNodeMultiInterface')
    page.check('#rns-template')
    report_usb(page, 9)
    expect(page.locator('#rns-template')).not_to_be_checked()
    expect(page.locator('#btn-dl-rns')).to_be_disabled()


def test_export_does_not_copy_after_identity_changes_before_render(page):
    report_usb(page, 7)
    page.select_option('#rns-transport', 'tcp')
    page.fill('#rns-port', '10.0.0.27')
    page.fill('#rns-pass', 'sample-secret')
    expect(page.locator('#btn-copy-rns')).to_be_enabled()
    # An AP supplies a valid default TCP destination even after an override is reset.
    page.evaluate("""() => {
        state.device.storedWifiMode = 2;
        state.device.serial = '00:00:00:09';
        el('btn-copy-rns').click();
    }""")
    assert page.evaluate('window.copied') is None
    assert page.input_value('#rns-pass') == ''
    assert page.input_value('#rns-port') == ''
    assert '10.0.0.27' not in page.text_content('#rns-output')


def test_session_end_and_console_availability(page):
    page.fill('#rns-port', 'COM7')
    page.fill('#rns-pass', 'sample-secret')
    page.click('#btn-toggle-sim')
    expect(page.locator('#rns-pass')).to_have_value('')
    expect(page.locator('#btn-copy-rns')).to_be_disabled()
    page.click('[data-adv-tab="eeprom"]')
    controls = page.locator('#panel-eeprom button:not(#btn-clear-log), #inp-manual-cmd')
    assert controls.count() == 7
    for item in controls.all():
        expect(item).to_be_disabled()
    expect(page.locator('#eeprom-hex-grid')).to_contain_text('Connect')
    page.click('#btn-toggle-sim')
    expect(page.locator('#pipe-status-text')).to_contain_text('Simulator')
    for item in controls.all():
        expect(item).to_be_enabled()
    expect(page.locator('#rom-scope')).to_contain_text('Simulator')
    expect(page.locator('#console-scope')).to_contain_text('private')
    report_usb(page, 7)
    expect(page.locator('#rom-scope')).to_contain_text('USB')
    expect(page.locator('#rom-scope')).to_contain_text('200 bytes')
    for item in controls.all():
        expect(item).to_be_enabled()


def test_export_marks_simulator_and_unapplied_radio_values(page):
    page.fill('#rns-port', 'COM7')
    expect(page.locator('#rns-output')).to_contain_text('Virtual RNode')
    report_usb(page, 7)
    page.fill('#rns-port', 'COM7')
    page.evaluate("state.device.radioSource = 'defaults'; renderRnsConfig()")
    assert 'defaults' in page.text_content('#rns-output')
    page.evaluate("state.device.editedRadio.add('sf'); renderRnsConfig()")
    assert 'unapplied' in page.text_content('#rns-output')
    page.evaluate("state.device.editedRadio.clear(); state.device.radioSource = 'live'; renderRnsConfig()")
    assert 'unapplied' not in page.text_content('#rns-output')
    assert 'Virtual RNode' not in page.text_content('#rns-output')


def messenger_review():
    """Linux Messenger's and the mailbox operator's own check, read from the source tree."""
    path = Path(__file__).resolve().parents[2] / 'linux/usb_profile.py'
    if not path.is_file():
        pytest.skip('linux/usb_profile.py is not part of the Studio package')
    spec = importlib.util.spec_from_file_location('usb_profile', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.review


def set_radio(page, field, value):
    page.click('[data-adv-tab="radio"]')
    if field == 'inp-bw':
        page.select_option('#inp-bw', value)
    else:
        page.fill('#' + field, value)
    page.click('[data-adv-tab="rns"]')


def test_messenger_export_is_a_file_the_real_client_check_accepts(page):
    review = messenger_review()
    page.fill('#rns-port', 'COM7')
    generic = page.text_content('#rns-output')
    assert '[reticulum]' not in generic and 'txpower = 17' in generic
    page.select_option('#rns-target', 'messenger')
    # The 17 dBm default is refused, not lowered, and the generic export keeps it.
    said = page.text_content('#rns-output')
    assert '13 or 14 dBm' in said and '17 dBm' in said and 'txpower' not in said
    expect(page.locator('#btn-copy-rns')).to_be_disabled()
    expect(page.locator('#basic-btn-dl-rns')).to_be_disabled()
    assert page.evaluate('state.device.txp') == 17
    page.select_option('#rns-target', 'generic')
    assert page.text_content('#rns-output') == generic
    page.select_option('#rns-target', 'messenger')
    set_radio(page, 'inp-txp', '14')
    for transport, port, windows in (('usb-win', 'COM7', True),
                                     ('usb-linux', '/dev/serial/by-id/usb-Example_RNode-if00', False)):
        page.select_option('#rns-transport', transport)
        page.fill('#rns-port', port)
        page.click('#btn-copy-rns')
        copied = page.evaluate('window.copied')
        with page.expect_download() as download:
            page.click('#btn-dl-rns')
        assert download.value.suggested_filename == 'radio.config'
        data = download.value.path().read_bytes()
        assert data == copied.encode() + b'\n'
        assert page.text_content('#rns-output') == page.text_content('#basic-rns-output') == copied
        for exported in (data, copied.encode()):
            found = review(exported, windows=windows)
            assert {key: found[key] for key in found if key != 'config'} == dict(
                name='RNode LoRa Interface', port=port, frequency=915000000, bandwidth=125000, txpower=14,
                spreadingfactor=8, codingrate=5, airtime_limit_short='33', airtime_limit_long='10')
    # The radio was not set up by exporting: the power is still an edit waiting for Apply.
    assert page.evaluate("state.device.editedRadio.has('txp')")


def test_messenger_export_refuses_with_a_specific_correction(page):
    page.select_option('#rns-target', 'messenger')
    set_radio(page, 'inp-txp', '14')
    output, copy, download = (page.locator(i) for i in ('#rns-output', '#btn-copy-rns', '#btn-dl-rns'))

    def refused(*words):
        for word in words:
            expect(output).to_contain_text(word)
        expect(copy).to_be_disabled()
        expect(download).to_be_disabled()

    refused('serial port')
    for port in ('com7', 'COM0', 'COM1000', '/dev/ttyACM0', 'tcp://10.0.0.1'):
        page.fill('#rns-port', port)
        refused('COM5')
    page.fill('#rns-port', 'COM7')
    expect(copy).to_be_enabled()
    page.select_option('#rns-transport', 'usb-linux')
    for port in ('COM7', 'ttyACM0', '/dev/../etc/x', '/dev//ttyACM0', '/dev/tty ACM0', '/dev/ttyACM0/'):
        page.fill('#rns-port', port)
        refused('/dev/serial/by-id')
    for transport in ('tcp', 'ble'):
        page.select_option('#rns-transport', transport)
        refused('USB')
    page.select_option('#rns-transport', 'usb-win')
    expect(copy).to_be_enabled()
    # Each option stays as the user set it, still works in the generic export, and is named.
    for change, undo, words in (
            (lambda: page.fill('#rns-pass', 'sample-secret'), lambda: page.fill('#rns-pass', ''), ('IFAC passphrase',)),
            (lambda: page.fill('#rns-netname', 'example'), lambda: page.fill('#rns-netname', ''), ('IFAC network_name',)),
            (lambda: page.fill('#rns-callsign', 'MYCALL'), lambda: page.fill('#rns-callsign', ''), ('id_callsign',)),
            (lambda: page.select_option('#rns-mode', 'gateway'), lambda: page.select_option('#rns-mode', 'full'),
             ('Interface Mode',)),
            (lambda: page.check('#rns-flow'), lambda: page.uncheck('#rns-flow'), ('flow_control',)),
            (lambda: page.fill('#rns-name', 'RNode/1'), lambda: page.fill('#rns-name', 'RNode 1'), ('Interface Name',))):
        change()
        refused(*words)
        assert 'sample-secret' not in page.text_content('body')
        page.select_option('#rns-target', 'generic')
        expect(copy).to_be_enabled()
        page.select_option('#rns-target', 'messenger')
        refused(*words)
        undo()
        expect(copy).to_be_enabled()
    page.check('#rns-disc')
    refused('discoverable')
    page.uncheck('#rns-disc')
    page.select_option('#rns-type', 'RNodeMultiInterface')
    refused('RNodeInterface')
    page.select_option('#rns-type', 'RNodeInterface')
    for field, wrong, right, words in (('inp-txp', '17', '13', '13 or 14 dBm'), ('inp-freq', '433.775', '868', '863'),
                                       ('inp-freq', '880', '902', '863'), ('inp-bw', '62500', '500000', '125000'),
                                       ('inp-sf', '6', '7', 'Spreading factor')):
        set_radio(page, field, wrong)
        refused(words)
        set_radio(page, field, right)
        expect(copy).to_be_enabled()


def test_messenger_target_is_the_same_choice_in_basic(page):
    page.fill('#rns-port', 'COM7')
    page.click('#btn-ui-basic')
    page.click('[data-basic-tab="config"]')
    expect(page.locator('#basic-rns-paste')).to_be_visible()
    expect(page.locator('#basic-rns-target-help')).to_be_hidden()
    page.select_option('#basic-rns-target', 'messenger')
    assert page.input_value('#rns-target') == 'messenger'
    expect(page.locator('#basic-rns-paste')).to_be_hidden()  # it describes the generic export
    for words in ('radio.config', 'recipients', 'Android', 'does not change'):
        expect(page.locator('#basic-rns-target-help')).to_contain_text(words)
    expect(page.locator('#basic-rns-output')).to_contain_text('13 or 14 dBm')
    page.click('[data-basic-tab="setup"]')
    page.click('[data-power="low"]')
    page.click('[data-basic-tab="config"]')
    expect(page.locator('#basic-btn-copy-rns')).to_be_enabled()
    page.click('#basic-btn-copy-rns')
    assert 'txpower = 13' in page.evaluate('window.copied')
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
