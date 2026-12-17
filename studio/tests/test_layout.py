"""Responsive navigation and rendering in isolated Chrome, simulator only."""
import os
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
    original = serve.PAGE
    if os.environ.get('STUDIO_HTML'):
        serve.PAGE = Path(os.environ['STUDIO_HTML'])
    with serve.make_server(0) as httpd, sync_playwright() as pw:
        worker = threading.Thread(target=httpd.serve_forever, daemon=True)
        worker.start()
        browser = pw.chromium.launch(channel='chrome', headless=True)
        try:
            yield browser, f'http://127.0.0.1:{httpd.server_port}/'
        finally:
            browser.close()
            httpd.shutdown()
            worker.join()
            serve.PAGE = original


@pytest.fixture
def page(studio, request):
    browser, origin = studio
    width, height = getattr(request, 'param', (320, 568))
    phone = width < 500
    ctx = browser.new_context(viewport={'width': width, 'height': height},
                              is_mobile=phone, has_touch=phone, reduced_motion='reduce')
    ctx.route('https://api.github.com/**', lambda r: r.fulfill(json=[],
                                                               headers={'Access-Control-Allow-Origin': '*'}))
    pg = ctx.new_page()
    errors = []
    pg.on('pageerror', lambda err: errors.append(str(err)))
    pg.goto(origin)
    expect(pg.locator('#pipe-status-text')).to_contain_text('Simulator')
    expect(pg.locator('body')).not_to_have_attribute('aria-busy', 'true')
    try:
        yield pg
    finally:
        ctx.close()
    assert not errors


@pytest.mark.parametrize("page", [(320, 568), (1066, 386)], indirect=True)
def test_no_stray_text_above_header(page):
    assert page.evaluate("""() => [...document.body.childNodes]
        .filter(node => node.nodeType === Node.TEXT_NODE && node.textContent.trim())
        .map(node => node.textContent.trim())""") == []
    assert page.locator("header").bounding_box()["y"] == 0


# 640x400 models the reflow area of 1280x800 at 200% browser zoom.
@pytest.mark.parametrize('page', [(320, 568), (390, 844), (640, 400), (1280, 800)], indirect=True)
def test_sections_fit_and_all_tabs_are_visible(page):
    for mode, count in [('basic', 3), ('advanced', 8)]:
        page.click('#btn-ui-' + mode)
        nav = page.locator('#nav-' + mode)
        assert nav.evaluate('n => n.scrollWidth <= n.clientWidth')
        assert page.locator('header h1').evaluate('e => e.scrollWidth <= e.clientWidth')
        tabs = nav.get_by_role('tab')
        assert tabs.count() == count
        for i in range(count):
            tab = tabs.nth(i)
            tab.click()
            assert tab.get_attribute('aria-selected') == 'true'
            assert page.locator('#' + tab.get_attribute('aria-controls')).is_visible()
            assert page.evaluate('document.documentElement.scrollWidth === innerWidth')
        assert page.locator('.config-heading:visible button').evaluate_all("""buttons =>
            buttons.length === 2 && buttons.every(b => b.offsetHeight < 42 && b.scrollWidth <= b.clientWidth)""")


def test_advanced_navigation_preserves_all_eight_labels_at_breakpoints(page):
    page.click('#btn-ui-advanced')
    page.click('[data-adv-tab="gps"]')
    for width in (320, 540, 541, 639, 640, 959, 960, 1239, 1240, 1280):
        page.set_viewport_size({'width': width, 'height': 800})
        assert page.locator('#nav-advanced').evaluate("""nav => {
            const tabs = [...nav.querySelectorAll('[role=tab]')];
            const rows = new Set(tabs.map(t => t.offsetTop));
            return tabs.length === 8 && rows.size === (innerWidth <= 540 ? 2 : 1)
                && nav.scrollWidth <= nav.clientWidth
                && tabs.every(t => t.offsetWidth > 0 && t.scrollWidth <= t.clientWidth)
                && document.documentElement.scrollWidth === innerWidth;
        }"""), width


def test_advanced_labels_stay_inside_their_tabs_at_large_text_sizes(page):
    page.click('#btn-ui-advanced')
    nav = page.locator('#nav-advanced')
    for width in (320, 360, 390, 540):
        page.set_viewport_size({'width': width, 'height': 740})
        for scale in (1.3, 2):
            assert nav.evaluate("""(nav,scale) => {
                nav.style.fontSize = 16*scale+'px';
                const tabs = [...nav.querySelectorAll('button')];
                for (const tab of tabs) tab.style.fontSize = 11*scale+'px';
                return nav.scrollWidth <= nav.clientWidth && tabs.every(tab =>
                    tab.clientWidth > 0 && tab.scrollWidth <= tab.clientWidth);
            }""", scale), (width, scale)


@pytest.mark.parametrize('page', [(844, 320), (844, 390)], indirect=True)
def test_received_signal_number_and_unit_stay_together_in_landscape(page):
    from test_screen import usb_display
    page.click('#btn-ui-advanced')
    usb_display(page)
    page.clock.install(time="2026-12-16T05:00:00Z")
    page.clock.pause_at("2026-12-16T05:01:00Z")
    page.evaluate("""() => {
        handleRealRxFrame(0x27,Uint8Array.of(1,58));
        handleRealRxFrame(0x23,Uint8Array.of(86));
        renderAll();
    }""")
    page.clock.run_for(1000)
    page.click('#btn-ui-basic')
    expect(page.locator('#basic-batt-age')).to_have_text('(1s ago)')
    signal = page.locator('#basic-signal-label')
    expect(signal).to_have_text('Strong (-71 dBm)')
    assert signal.evaluate("""node => {
        const range = document.createRange();
        range.selectNodeContents(node);
        const lines = [...range.getClientRects()];
        return lines.length === 1 && lines[0].right <= innerWidth;
    }""")


def test_switching_sections_starts_at_the_top_and_keeps_pin_on_one_line(page):
    for group, pin, badge in [('basic', '#basic-bt-pin', '#basic-bt-toggle'),
                              ('adv', '#bt-pin-display', '#bt-status-badge')]:
        page.evaluate('scrollTo(0, document.documentElement.scrollHeight)')
        assert page.evaluate('scrollY > 0')
        page.tap(f'[data-{group}-tab="wireless"]')
        assert page.evaluate('scrollY') == 0
        assert page.locator(pin).bounding_box()['y'] < page.viewport_size['height']
        page.tap('#basic-btn-pair' if group == 'basic' else '#btn-bt-pair')
        expect(page.locator(pin)).to_have_text(re.compile(r'^[0-9]{6}$'))
        for selector in (pin, badge, '#basic-wifi-badge' if group == 'basic' else '#wifi-status-badge'):
            assert page.locator(selector).evaluate("""node => {
                const text = document.createRange();
                text.selectNodeContents(node);
                return text.getClientRects().length === 1 && node.scrollWidth <= node.clientWidth;
            }""")
        if group == 'basic':
            page.evaluate('scrollTo(0, document.documentElement.scrollHeight)')
            page.tap('#btn-ui-advanced')
            assert page.evaluate('scrollY') == 0


def test_eeprom_addresses_reflow_without_losing_bytes(page):
    page.tap('#btn-ui-advanced')
    page.tap('[data-adv-tab="eeprom"]')
    grid = page.locator('#eeprom-hex-grid')
    for width in (320, 1280):
        page.set_viewport_size({'width': width, 'height': 800})
        assert grid.evaluate("""g => {
            const bytes = [...g.querySelectorAll('.eeprom-byte')];
            return g.scrollWidth <= g.clientWidth && bytes.length === 200 && bytes.every((b, i) =>
                Number(b.title) === i && parseInt(b.innerText, 16) === virtual.rom[i] &&
                b.offsetWidth >= b.scrollWidth && b.offsetHeight <= 20);
        }""")


def test_keyboard_browsing_does_not_fetch_firmware_before_activation(page):
    requests = []
    page.on('request', lambda r: requests.append(r.url))
    page.click('#btn-ui-advanced')
    page.locator('[data-adv-tab="overview"]').focus()
    for key, target in [('ArrowLeft', 'rns'), ('Home', 'overview'), ('End', 'rns'),
                        ('ArrowLeft', 'eeprom'), ('ArrowLeft', 'flash'),
                        ('ArrowLeft', 'gps'), ('ArrowRight', 'flash')]:
        page.keyboard.press(key)
        assert page.evaluate('document.activeElement.dataset.advTab') == target
        assert page.locator('#panel-overview').is_visible()
    assert requests == []
    page.keyboard.press('ArrowRight')
    page.keyboard.press('Enter')
    assert page.locator('#panel-eeprom').is_visible()
    assert page.locator('#nav-advanced [tabindex="0"]').count() == 1
    page.keyboard.press('ArrowLeft')
    page.keyboard.press('Tab')
    assert page.evaluate("!document.activeElement.closest('[role=tablist]')")
    assert page.locator('[data-adv-tab="eeprom"]').get_attribute('tabindex') == '0'


def test_notifications_leave_confirm_dialog_reachable(page):
    page.tap('#btn-ui-advanced')
    page.tap('[data-adv-tab="wireless"]')
    page.tap('#btn-forget-wifi')
    page.evaluate("() => { for (let i = 0; i < 6; i++) showToast('Repeated notice ' + i); }")
    expect(page.locator('#toast-stack > div:visible')).to_have_text('Repeated notice 5')
    page.locator('#modal-confirm').tap(trial=True)
    page.tap('#modal-cancel')
    expect(page.locator('#confirm-modal')).to_be_hidden()


def test_dismiss_notice_without_triggering_covered_controls(page):
    page.tap('#btn-ui-advanced')
    page.tap('[data-adv-tab="wireless"]')
    page.evaluate("showToast('Received all 200 bytes.', 'success')")
    close = page.get_by_role('button', name='Dismiss notification')
    expect(close).to_be_visible()
    assert close.bounding_box()['width'] >= 36
    close.tap()
    expect(page.locator('#toast-stack')).to_be_empty()
    expect(page.locator('#confirm-modal')).to_be_hidden()
    page.locator('#btn-bt-pair').tap(trial=True)
    page.evaluate("showToast('Second notice')")
    page.keyboard.press('Escape')
    expect(page.locator('#toast-stack')).to_be_empty()
    assert not page.evaluate("state.kissLog.some(row => ['CMD_BT_CTRL','CMD_BT_UNPAIR'].includes(row.opName))")


def report_usb(page, serial, ready=True):
    # Feed KISS replies through Studio's decoder. No serial port or writer exists.
    page.evaluate("""([serial, ready]) => {
        const {product, model, platform, boardCode} = virtual.board;
        const rom = virtual.rom.slice();
        rom.set(RNodeProvision.identity({product, model, hwrev:1, serial, timestamp:1794960000}));
        changeSession({type:'usb', ready:false});
        handleRealRxFrame(KISS.CMD_FW_VERSION, Uint8Array.of(1,86));
        handleRealRxFrame(KISS.CMD_BOARD, Uint8Array.of(boardCode));
        handleRealRxFrame(KISS.CMD_PLATFORM, Uint8Array.of(platform));
        handleRealRxFrame(KISS.CMD_ROM_READ, rom);
        current.ready = ready;
        updateConnectionUI();
    }""", [serial, ready])


def test_simulator_switch_announces_the_visible_status_and_action(page):
    button = page.locator('#btn-toggle-sim')
    expect(button).to_have_accessible_name('Virtual RNode. Turn off simulator')
    report_usb(page, 4, ready=False)
    expect(button).to_have_accessible_name('Checking USB. Switch to simulator')
    report_usb(page, 4)
    expect(button).to_have_accessible_name('USB 00:00:00:04. Switch to simulator')
    page.evaluate("changeSession({type:'none'})")
    expect(button).to_have_accessible_name('Disconnected. Switch to simulator')


@pytest.mark.parametrize('page', [(844, 390)], indirect=True)
@pytest.mark.parametrize('connected', [False, True])
def test_landscape_header_preserves_title_and_keyboard_navigation_at_double_text(page, connected):
    if connected:
        report_usb(page, 6)
    else:
        page.evaluate("changeSession({type:'none'})")
    page.click('#btn-ui-advanced')
    page.evaluate("""() => {
        const sizes = [...document.querySelectorAll('body *')].filter(n => !n.closest('svg,canvas'))
            .map(n => [n, parseFloat(getComputedStyle(n).fontSize), parseFloat(getComputedStyle(n).lineHeight)]);
        for (const [n, size, line] of sizes) {
            n.style.setProperty('font-size', 2*size+'px', 'important');
            if (line) n.style.setProperty('line-height', 2*line+'px', 'important');
        }
    }""")
    page.wait_for_function("""() => {
        const title = document.querySelector('header h1'), tag = document.querySelector('#studio-version');
        const modes = document.querySelector('header [role=group]').getBoundingClientRect();
        return [title, tag].every(n => {
            const r = n.getBoundingClientRect();
            const text = new Range(); text.selectNodeContents(n);
            const box = text.getBoundingClientRect();
            return text.getClientRects().length === 1 && r.width > 0 && box.left >= r.left - 0.5 &&
                box.right <= r.right + 0.5 && box.left >= 0 && box.right <= innerWidth &&
                (box.right <= modes.left || box.bottom <= modes.top || box.top >= modes.bottom);
        });
    }""", timeout=4000)
    if connected:
        back = page.locator('#btn-sections')
        expect(back).to_be_visible()
        page.evaluate('scrollTo(0, document.documentElement.scrollHeight)')
        expect(back).to_be_in_viewport()
        back.press('Enter')
        expect(page.locator('#nav-advanced [aria-selected=true]')).to_be_focused()
        page.wait_for_function("scrollY === 0")
        expect(page.locator('#conn-label')).to_have_text('USB 00:00:00:06')


def test_usb_identity_is_visible_on_every_screen_and_changes_with_the_board(page):
    title = page.title()
    assert 'RNode Studio' in title
    report_usb(page, 4, ready=False)
    expect(page.locator('#conn-label')).to_have_text('Checking USB')
    assert page.title() == title
    for serial, text in [(4, '00:00:00:04'), (6, '00:00:00:06'), (0x88DD88EE, '88:DD:88:EE')]:
        report_usb(page, serial)
        assert page.title() == f'{text} · {title}'
        expect(page.locator('#conn-label')).to_have_text('USB ' + text)
        expect(page.locator('#basic-conn-pill')).to_have_text('USB ' + text)
        expect(page.locator('#btn-toggle-sim')).to_have_accessible_name(re.compile(text))
    page.tap('#btn-ui-advanced')
    page.tap('[data-adv-tab="wireless"]')
    for width, height in ((320, 568), (390, 844), (640, 400), (768, 568),
                          (780, 568), (812, 375), (844, 390), (1280, 800)):
        page.set_viewport_size({'width': width, 'height': height})
        page.evaluate('scrollTo(0, document.documentElement.scrollHeight)')
        assert page.evaluate("""() => {
            const controls = [...document.querySelectorAll('header h1,#conn-label,#btn-connect-usb')];
            return controls.every(e => {
                const r = e.getBoundingClientRect();
                return r.left >= 0 && r.right <= innerWidth && r.top >= 0 &&
                    r.bottom < innerHeight && e.clientWidth >= e.scrollWidth;
            }) && controls[0].getBoundingClientRect().right < controls[1].getBoundingClientRect().left;
        }"""), width
        if width >= 768:
            assert page.locator('#studio-version').evaluate("""tag => {
                const box=tag.getBoundingClientRect();
                const title=document.querySelector('header h1').getBoundingClientRect();
                const control=document.querySelector('header [role=group]').getBoundingClientRect();
                const header=document.querySelector('header').getBoundingClientRect();
                return box.width>0 && title.right<box.left && box.right<control.left &&
                    box.top>=header.top && box.bottom<=header.bottom &&
                    tag.scrollWidth<=tag.clientWidth && tag.scrollHeight<=tag.clientHeight;
            }"""), width
    page.evaluate("changeSession({type:'none'})")
    expect(page.locator('#conn-label')).to_have_text('Disconnected')
    assert page.title() == title
    page.evaluate("changeSession({type:'sim',ready:true})")
    expect(page.locator('#conn-label')).to_have_text('Virtual RNode')
    expect(page.locator('#basic-conn-pill')).to_have_text('Simulator Ready')
    assert page.title() == title


def test_unverified_usb_identity_never_leaves_a_stale_serial(page):
    title = page.title()
    for fault in ('checksum', 'unlocked', 'platform', 'board', 'reset'):
        report_usb(page, 4)
        assert '00:00:00:04' in page.title()
        page.evaluate("""fault => {
            const rom = state.device.eeprom.slice();
            if (fault === 'checksum') rom[11] ^= 1;
            if (fault === 'unlocked') rom[0x9b] = 0;
            if (fault === 'board') handleRealRxFrame(KISS.CMD_BOARD, Uint8Array.of(0x01));
            else if (fault === 'platform') handleRealRxFrame(KISS.CMD_PLATFORM, Uint8Array.of(0x01));
            else if (fault === 'reset') {
                resetReceived();
                handleRealRxFrame(KISS.CMD_ROM_READ, rom); // buffered reply
            } else handleRealRxFrame(KISS.CMD_ROM_READ, rom);
        }""", fault)
        assert page.title() == title, fault
        expect(page.locator('#conn-label')).not_to_contain_text('00:00:00:04')
        expect(page.locator('#basic-conn-pill')).not_to_contain_text('00:00:00:04')
        expect(page.locator('#btn-toggle-sim')).not_to_have_accessible_name(re.compile('00:00:00:04'))
