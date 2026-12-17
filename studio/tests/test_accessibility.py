"""Form and task feedback checks in an isolated, offline simulator."""
import re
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
    page = browser.new_page()
    page.route('https://api.github.com/**', lambda r: r.fulfill(
        status=200, content_type='application/json', body='[]', headers={'Access-Control-Allow-Origin': '*'}))
    page.goto(url)
    expect(page.locator('#pipe-status-text')).to_contain_text('Simulator')
    yield page
    page.close()


def advanced(page, tab):
    page.click('#btn-ui-advanced')
    page.click(f'[data-adv-tab="{tab}"]')


def test_basic_wireless_inputs_identify_their_purpose_and_units(page):
    page.click('[data-basic-tab="wireless"]')
    expect(page.locator('#basic-bt-toggle')).to_have_accessible_name(re.compile('Bluetooth'))
    expect(page.locator('#basic-wifi-ssid')).to_have_accessible_name(re.compile('SSID'))
    password = page.locator('#basic-wifi-psk')
    expect(password).to_have_accessible_name(re.compile('WiFi password', re.I))
    expect(password).to_have_attribute('placeholder', re.compile('password', re.I))
    brightness = page.get_by_role('slider', name='Screen Brightness')
    brightness.press('End')
    expect(brightness).to_have_attribute('aria-valuetext', '100%')
    expect(brightness).to_have_accessible_description(re.compile('100%'))
    brightness.press('Home')
    expect(brightness).to_have_attribute('aria-valuetext', '0%')
    expect(brightness).to_have_accessible_description(re.compile('^0%'))


def test_visible_option_selections_match_assistive_state(page):
    def select(attr, key):
        group = page.locator(f'[data-{attr}]')
        target = page.locator(f'[data-{attr}="{key}"]')
        target.click()
        expect(target).to_have_attribute('aria-pressed', 'true')
        assert group.evaluate_all("""buttons => buttons.every(b =>
            b.getAttribute('aria-pressed') === String(b.classList.contains('active')))""")
        assert page.locator(f'[data-{attr}][aria-pressed="true"]').count() == 1

    select('profile', 'long')
    select('power', 'low')
    page.click('[data-basic-tab="wireless"]')
    select('basic-wifi', '1')
    page.click('[data-basic-tab="config"]')
    select('basic-trans', 'usb-win')
    advanced(page, 'wireless')
    expect(page.locator('[data-wifi-mode="1"]')).to_have_attribute('aria-pressed', 'true')
    select('wifi-mode', '2')
    page.click('[data-adv-tab="display"]')
    select('rot', '2')


def test_keyboard_radio_values_include_coding_ratio_and_power_units(page):
    advanced(page, 'radio')
    rate = page.get_by_role('slider', name='Coding Rate')
    rate.press('End')
    expect(rate).to_have_attribute('aria-valuetext', re.compile('4/8'))
    expect(rate).to_have_accessible_description(re.compile('4/8'))
    power = page.get_by_role('slider', name='TX power target')
    power.press('ArrowLeft')
    expect(power).to_have_accessible_description(re.compile(r'dBm.*mW'))


def test_wifi_errors_focus_the_rejected_input_and_announce_each_result_once(page):
    page.click('[data-basic-tab="wireless"]')
    page.click('[data-basic-wifi="1"]')
    page.fill('#basic-wifi-ssid', '')
    page.click('#basic-btn-wifi-save')
    expect(page.locator('#basic-wifi-ssid')).to_be_focused()
    page.fill('#basic-wifi-ssid', 'test-network')
    password = page.locator('#basic-wifi-psk')
    password.fill('bad')
    page.click('#basic-btn-wifi-save')
    feedback = page.locator('#toast-stack')
    expect(feedback).to_contain_text('WiFi passwords')
    expect(password).to_be_focused()
    expect(feedback).to_have_attribute('aria-live', 'polite')
    expect(feedback).to_have_attribute('aria-atomic', 'false')
    expect(feedback).to_have_attribute('aria-relevant', 'additions')
    password.fill('test-secret')
    page.click('#basic-btn-wifi-save')
    expect(feedback).to_contain_text('WiFi mode verified.')
    expect(feedback).not_to_contain_text('test-secret')


def test_pipeline_buttons_identify_different_actions_and_expose_progress(page):
    advanced(page, 'flash')
    for key, name in [('flash', 'Flash Firmware'), ('provision', 'Provision EEPROM'), ('hash', 'Set Firmware Hash')]:
        action = page.locator('#btn-step-' + key)
        expect(action).to_have_accessible_name(re.compile('Run.*' + name))
        expect(action).to_have_accessible_description(re.compile('Simulator'))
    progress = page.get_by_role('progressbar', name=re.compile('Provisioning'))
    expect(progress).to_have_attribute('aria-valuenow', '0')
    page.click('#btn-step-flash')
    expect(page.locator('#pipe-status-text')).to_contain_text('RNode handshake complete')
    expect(progress).to_have_attribute('aria-valuenow', page.locator('#pipe-pct').inner_text().rstrip('%'))


def test_console_names_distinguish_backup_wipe_and_manual_command(page):
    advanced(page, 'eeprom')
    expect(page.locator('#btn-json')).to_have_accessible_name(re.compile(r'EEPROM.*\.json', re.I))
    expect(page.locator('#btn-eeprom-wipe')).to_have_accessible_name(re.compile('Wipe EEPROM'))
    expect(page.locator('#inp-manual-cmd')).to_have_accessible_name(re.compile('KISS.*hex', re.I))
