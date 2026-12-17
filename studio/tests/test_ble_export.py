"""Desktop Reticulum BLE exports on a temporary loopback server, without hardware."""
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
    tab = browser.new_page()
    errors = []
    tab.on('pageerror', lambda error: errors.append(str(error)))
    tab.route('https://api.github.com/**', lambda r: r.fulfill(
        status=200, content_type='application/json', body='[]', headers={'Access-Control-Allow-Origin': '*'}))
    try:
        tab.goto(url)
        expect(tab.locator('#pipe-status-text')).to_contain_text('Simulator')
        tab.click('[data-basic-tab="config"]')
        tab.click('[data-basic-trans="ble"]')
        yield tab
        assert not errors
    finally:
        tab.close()


def assert_blocked(page):
    for prefix in ('basic-', ''):
        assert page.is_disabled(f'#{prefix}btn-copy-rns')
        assert page.is_disabled(f'#{prefix}btn-dl-rns')
        assert 'port = ' not in page.text_content(f'#{prefix}rns-output')


def test_ble_export_requires_an_explicit_target(page):
    for value in ('', '  ', 'ble://', 'tcp://host', 'ble://ble://RNode 9A2C', 'RNode',
                  'RNode 123Z', 'AA:BB:CC:DD:EE', 'AA:BB:CC:DD:EE:GG', 'RNode 9A2C/path'):
        page.fill('#basic-rns-port', value)
        assert_blocked(page)
        assert 'MAC address' in page.text_content('#basic-rns-output')


def test_ble_export_labels_and_normalizes_the_paired_desktop_target(page):
    page.fill('#basic-rns-port', '  BLE://rnode 9a2c  ')
    expect(page.locator('#basic-rns-output')).to_contain_text('port = ble://RNode 9A2C')
    expect(page.locator('#basic-rns-ble-help')).to_contain_text('Desktop Reticulum')
    page.click('#btn-ui-advanced')
    page.click('[data-adv-tab="rns"]')
    expect(page.locator('#rns-ble-help')).to_contain_text('Android')
    page.fill('#rns-port', 'aa:bb:cc:dd:ee:0f')
    expected = page.text_content('#rns-output')
    assert 'port = ble://AA:BB:CC:DD:EE:0F' in expected
    assert 'Desktop Reticulum' in expected and expected == page.text_content('#basic-rns-output')
    with page.expect_download() as download:
        page.click('#btn-dl-rns')
    assert download.value.path().read_text(encoding='utf-8') == expected + '\n'
    page.select_option('#rns-transport', 'usb-win')
    expect(page.locator('#rns-ble-help')).to_be_hidden()
    page.fill('#rns-port', 'COM9')
    assert 'port = COM9' in page.text_content('#rns-output')
    page.select_option('#rns-transport', 'ble')
    assert page.text_content('#rns-output') == expected


def test_ble_export_forgets_a_previous_board_even_while_viewing_usb(page):
    page.fill('#basic-rns-port', 'RNode 9A2C')
    page.click('[data-basic-trans="usb-win"]')
    page.fill('#basic-rns-port', 'COM9')
    assert 'port = COM9' in page.text_content('#basic-rns-output')
    page.evaluate("() => { state.device.serial = '00:00:00:FE'; renderRnsConfig(); }")
    # The USB target belongs to the previous board just as the hidden BLE target does.
    assert page.input_value('#basic-rns-port') == page.input_value('#rns-port') == ''
    assert_blocked(page)
    page.click('[data-basic-trans="ble"]')
    assert page.input_value('#basic-rns-port') == page.input_value('#rns-port') == ''
    assert_blocked(page)


def test_ble_export_rechecks_identity_before_download_and_on_reconnect(page):
    page.fill('#basic-rns-port', 'RNode 9A2C')
    assert page.is_enabled('#basic-btn-dl-rns')
    # A different identity arrived before the pending render. The click must be stopped.
    started = page.evaluate("""() => {
        let downloads = 0;
        const click = HTMLAnchorElement.prototype.click;
        try {
            HTMLAnchorElement.prototype.click = () => downloads++;
            state.device.serial = '00:00:00:FD';
            document.getElementById('basic-btn-dl-rns').click();
            return downloads;
        } finally { HTMLAnchorElement.prototype.click = click; }
    }""")
    assert started == 0
    assert_blocked(page)
    page.fill('#basic-rns-port', 'RNode 1234')
    page.click('#btn-toggle-sim')
    expect(page.locator('#basic-rns-port')).to_have_value('')
    assert_blocked(page)
    page.click('#btn-toggle-sim')
    expect(page.locator('#pipe-status-text')).to_contain_text('Simulator')
    assert_blocked(page)
