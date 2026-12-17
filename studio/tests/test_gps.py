"""GPS over a synthetic Web Serial writer in isolated Chrome. No real location or device."""
import struct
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
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        browser = playwright.chromium.launch(channel='chrome', headless=True)
        try:
            yield browser, f'http://127.0.0.1:{server.server_port}/'
        finally:
            browser.close()
            server.shutdown()
            worker.join()


@pytest.fixture
def page(studio):
    browser, url = studio
    tab = browser.new_page()
    errors = []
    tab.on('pageerror', lambda error: errors.append(str(error)))
    try:
        tab.goto(url)
        expect(tab.locator('#pipe-status-text')).to_contain_text('Simulator')
        tab.click('#btn-ui-advanced')
        yield tab
        assert not errors
    finally:
        tab.close()


GPS_TAB = '[data-adv-tab="gps"]'
REQUEST = [0xc0, 0x76, 1, 0xc0]
SKY_REQUEST = [0xc0, 0x76, 2, 0xc0]
DASH = '—'


def packet(flags=127, sats=7, quality=4, age=123, lat=-123456789, lon=1357924680,
           alt=-7654, hdop=91, utc=1735689600, count=0xc0db):
    return list(struct.pack('>3s5BIiiiHIH', b'GPS', 1, flags, sats, quality, 0,
                            age, lat, lon, alt, hdop, utc, count))


def no_fix(flags=67, sats=0):
    return packet(flags, sats, 0, 0xffffffff, 0, 0, 0, 0, 0)


FIX = packet()


def sky(flags=7, talker='P', view=7, peak=41, age=150, count=0xc0db):
    return list(struct.pack('>3s5BHH', b'SKY', 1, flags, ord(talker) if talker else 0, view, peak, age, count))


def usb(page, reply=FIX, reception=sky()):
    page.evaluate("""([reply,reception]) => {
        const {product,model,platform,boardCode}=virtual.board;
        window.identify=serial=>{
            const rom=virtual.rom.slice();
            rom.set(RNodeProvision.identity({product,model,hwrev:1,serial,timestamp:1794960000}));
            handleRealRxFrame(0x51,rom);
        };
        window.sent=[]; window.events=[]; window.reply=reply; window.reception=reception;
        benchLog=(kind,fields)=>events.push({kind,...fields});
        const receive=kissDecoder(handleRealRxFrame);
        window.answer=p=>{
            const frame=encodeKissFrame(0x76,p);
            for(let i=0;i<frame.length;i+=3) receive(frame.slice(i,i+3));
        };
        changeSession({type:'usb',ready:false,writer:{async write(bytes) {
            sent.push(Array.from(bytes));
            const data=bytes[2]===2 ? window.reception : window.reply;
            if (bytes[1]===0x76 && data) answer(data);
        }}});
        handleRealRxFrame(0x50,Uint8Array.of(1,86));
        handleRealRxFrame(0x47,Uint8Array.of(boardCode));
        handleRealRxFrame(0x48,Uint8Array.of(platform));
        identify(123);
        current.ready=true;current.initialized=true;
        updateConnectionUI();renderAll();
    }""", [reply,reception])
    page.click('#view-gps')
    expect(page.locator(GPS_TAB)).to_be_focused()
    expect(page.locator('#gps-toggle')).to_be_enabled()


def status(page, text):
    expect(page.locator('#gps-status')).to_have_text(text)


def cleared(page):
    for field in ['latitude', 'longitude', 'altitude', 'age', 'hdop', 'utc', 'quality', 'satellites', 'count']:
        expect(page.locator('#gps-' + field)).to_have_text(DASH)
    expect(page.locator('#gps-reveal')).to_be_disabled()
    expect(page.locator('#gps-toggle')).to_have_attribute('aria-pressed', 'false')
    expect(page.locator('#gps-reception')).to_be_hidden()
    expect(page.locator('#gps-time-note')).to_have_text('')
    for field in ['source', 'view', 'peak', 'age', 'count']:
        expect(page.locator('#gps-sky-' + field)).to_have_text(DASH)


def test_only_verified_usb_can_start(page):
    page.click(GPS_TAB)
    status(page, 'Simulator')
    expect(page.locator('#gps-toggle')).to_be_disabled()
    page.click('#btn-toggle-sim')
    status(page, 'Waiting for USB')
    expect(page.locator('#gps-toggle')).to_be_disabled()
    page.click('[data-adv-tab="overview"]')
    usb(page)
    page.evaluate("state.device.romInfo.checksumOK=false; renderAll()")
    status(page, 'USB identity unverified')
    expect(page.locator('#gps-toggle')).to_be_disabled()
    page.evaluate("""()=>{
        const {product,model,boardCode}=BOARDS.find(b=>b.id==='heltec_v3');
        const rom=virtual.rom.slice();
        rom.set(RNodeProvision.identity({product,model,hwrev:1,serial:124,timestamp:1794960000}));
        handleRealRxFrame(0x47,Uint8Array.of(boardCode));
        handleRealRxFrame(0x51,rom);
        renderAll();
    }""")
    # An unsolicited model and serial change retires this handshake.
    status(page, 'USB identity unverified')
    assert page.evaluate('current.needsPoll && !current.ready')
    expect(page.locator('#gps-toggle')).to_be_disabled()
    assert page.evaluate("sendKissCommand(0x76,[1]).then(()=>false,()=>true)")
    assert page.evaluate('sent') == []


def test_private_by_default_fragmented_kiss_explicit_start_stop(page):
    usb(page)
    status(page, 'Ready to check GPS')
    page.evaluate('answer(reply)')  # Unsolicited
    cleared(page)
    assert page.evaluate('sent') == []
    requests = []
    page.on('request', lambda request: requests.append(request.url))
    page.click('#gps-toggle')
    status(page, 'Position fix')
    assert page.evaluate('sent[0]') == REQUEST
    for field, value in [('latitude', 'Hidden'), ('longitude', 'Hidden'), ('altitude', 'Hidden'),
                         ('quality', 'RTK fixed'), ('satellites', '7'), ('hdop', '0.91'),
                         ('utc', '2025-01-01 00:00:00'), ('count', str(0xc0db))]:
        expect(page.locator('#gps-' + field)).to_have_text(value)
    assert '12.3456789' not in page.content()
    page.click('#gps-reveal')
    expect(page.locator('#gps-latitude')).to_have_text('-12.3456789°')
    expect(page.locator('#gps-longitude')).to_have_text('135.7924680°')
    expect(page.locator('#gps-altitude')).to_have_text('-76.54 m')
    page.click('#gps-reveal')
    expect(page.locator('#gps-latitude')).to_have_text('Hidden')
    page.click('#gps-toggle')
    page.evaluate('answer(reply)')  # Late
    cleared(page)
    assert not requests
    assert page.evaluate("state.kissLog.every(line=>line.opName!=='CMD_GPS')")
    logs = page.evaluate("events.filter(e=>e.op==='CMD_GPS')")
    assert len(logs) >= 4
    for row in logs:
        assert row == dict(kind='kiss', dir=row['dir'], op='CMD_GPS', note='Private payload', hex='[redacted]')
    assert '12.3456789' not in page.evaluate(
        "JSON.stringify([localStorage,sessionStorage,state.telemetryHistory,events,state.kissLog])")


def test_strict_packet_validation(page):
    invalid = [FIX[1:], FIX+[0], packet(flags=255), packet(flags=125), packet(flags=126),
               packet(lat=-900000001), packet(lon=1800000001), packet(sats=100),
               packet(quality=0), packet(quality=6), packet(alt=1000000000),
               packet(utc=4102444800), packet(utc=0),
               no_fix(flags=65), no_fix(flags=11), no_fix(flags=3, sats=1)]
    for offset, value in [(0, 0), (3, 2), (7, 1)]:
        invalid.append(FIX[:offset]+[value]+FIX[offset+1:])
    for flag in (4, 8, 16, 32, 64):
        invalid.append(packet(flags=127-flag))
    assert page.evaluate("""frames=>frames.every(p=>decodeGps(Uint8Array.from(p))===null)""", invalid)
    usb(page, invalid[0])
    page.click('#gps-toggle')
    status(page, 'Invalid GPS reply')
    cleared(page)


def test_fix_zero_coordinates_optional_absent_and_loss_of_fix(page):
    usb(page, packet(7, 0, 1, 0, 0, 0, 0, 0, 0))
    page.click('#gps-toggle')
    page.click('#gps-reveal')
    expect(page.locator('#gps-latitude')).to_have_text('0.0000000°')
    expect(page.locator('#gps-longitude')).to_have_text('0.0000000°')
    for field in ['satellites', 'altitude', 'hdop', 'utc']:
        expect(page.locator('#gps-' + field)).to_have_text(DASH)
    for data, name, sats in [
            (no_fix(), 'Searching for a fix', '0'),
            (no_fix(1), 'Waiting for receiver', DASH),
            (no_fix(0), 'GPS disabled', DASH),
            (packet(age=5001), 'Fix expired', '7')]:
        page.evaluate('p=>window.reply=p', data)
        status(page, name)
        expect(page.locator('#gps-satellites')).to_have_text(sats)
        expect(page.locator('#gps-reveal')).to_be_disabled()
        expect(page.locator('#gps-latitude')).to_have_text(DASH)
    page.evaluate('p=>window.reply=p', FIX)
    status(page, 'Position fix')
    expect(page.locator('#gps-latitude')).to_have_text('Hidden')


def test_old_fix_expires_while_waiting_for_next_read(page):
    usb(page, packet(age=3650))
    page.click('#gps-toggle')
    page.click('#gps-reveal')
    page.evaluate('window.reply=null')
    status(page, 'Fix expired')
    expect(page.locator('#gps-latitude')).to_have_text(DASH)
    expect(page.locator('#gps-reveal')).to_be_disabled()
    assert page.evaluate('sent') == [REQUEST, SKY_REQUEST, REQUEST]
    status(page, 'GPS reply missed')
    status(page, 'No GPS reply')
    cleared(page)


def test_stock_firmware_timeout_stops_and_ignores_late_packets(page):
    usb(page, None)
    page.click('#gps-toggle')
    status(page, 'No GPS reply')
    expect(page.locator('#gps-note')).to_contain_text('Stock RNode 1.86')
    page.evaluate('answer', FIX)
    cleared(page)
    assert page.evaluate('sent') == [REQUEST]
    assert page.evaluate('pending===null && gpsPanel.reading===null')


@pytest.mark.parametrize('action', [
    """document.querySelector('[data-adv-tab="overview"]').click()""",
    """document.getElementById('btn-ui-basic').click()""",
    """Object.defineProperty(document,'hidden',{configurable:true,value:true});
       document.dispatchEvent(new Event('visibilitychange'));
       delete document.hidden;document.dispatchEvent(new Event('visibilitychange'))""",
    "window.dispatchEvent(new Event('pagehide'))",
    "identify(124)",
    "handleRealRxFrame(0x55, Uint8Array.of(0xf8))",
    "changeSession({type:'none'})"
])
def test_navigation_identity_reset_and_disconnect_forget_location(page, action):
    usb(page)
    page.click('#gps-toggle')
    page.click('#gps-reveal')
    expect(page.locator('#gps-latitude')).to_have_text('-12.3456789°')
    page.evaluate(action)
    cleared(page)


def test_inflight_gps_drains_before_foreground_action(page):
    usb(page, None)
    page.click('#gps-toggle')
    page.click('[data-adv-tab="overview"]')
    page.evaluate("""()=>{
        window.started=false;
        runAction(async()=>{window.started=pending===null});
    }""")
    assert page.evaluate('!started && pending.cmd===0x76')
    page.evaluate('answer', FIX)
    expect(page.locator('body')).not_to_have_attribute('aria-busy', 'true')
    assert page.evaluate('started')
    page.click(GPS_TAB)
    cleared(page)
    assert page.evaluate('sent') == [REQUEST]


def test_poll_rate_and_foreground_idle_invalidate_late_positions(page):
    usb(page)
    page.clock.install(time='2026-12-01T12:00:00Z')
    page.clock.pause_at('2026-12-01T12:00:02Z')
    page.clock.run_for(5000)
    assert page.evaluate('sent') == []
    page.evaluate("document.getElementById('gps-toggle').click()")
    status(page, 'Position fix')
    page.clock.run_for(999)
    assert page.evaluate('sent') == [REQUEST, SKY_REQUEST]
    page.clock.run_for(1)
    assert page.evaluate('sent') == [REQUEST, SKY_REQUEST, REQUEST]
    page.evaluate("""()=>{
        document.getElementById('gps-reveal').click();
        runAction(()=>new Promise(resolve=>window.release=resolve));
    }""")
    page.clock.run_for(5000)
    status(page, 'Fix expired')
    expect(page.locator('#gps-latitude')).to_have_text(DASH)
    assert page.evaluate('sent') == [REQUEST, SKY_REQUEST, REQUEST]
    page.evaluate('window.release()')
    page.clock.run_for(250)
    status(page, 'Position fix')
    expect(page.locator('#gps-latitude')).to_have_text('Hidden')
    page.evaluate("document.getElementById('gps-toggle').click()")
    page.clock.run_for(5000)
    cleared(page)
    assert page.evaluate('sent') == [REQUEST, SKY_REQUEST, REQUEST, REQUEST, SKY_REQUEST]


def frozen_read(page, reply=FIX, reception=sky()):
    usb(page, reply, reception)
    page.clock.install(time='2026-12-01T12:00:00Z')
    page.clock.pause_at('2026-12-01T12:00:02Z')
    page.evaluate("document.getElementById('gps-toggle').click()")


# frozen_read starts the USB query exactly on this UTC second.
FROZEN_UTC = 1796126402


@pytest.mark.parametrize('seconds,age,expected', [
    (0, 250, ''),
    (0, 251, 'ahead'),
    (1, 0, 'ahead'),
    (-1, 20, ''),  # UTC is truncated to seconds
    (-4, 75, ''),
    (-5, 75, 'old'),
])
def test_battery_clock_advice(page, seconds, age, expected):
    frozen_read(page, packet(utc=FROZEN_UTC+seconds, age=age))
    status(page, 'Position fix')
    note = page.locator('#gps-time-note')
    if expected:
        expect(note).to_contain_text(expected)
        expect(note).to_contain_text('receiving computer')
    else:
        expect(note).to_have_text('')
    expect(page.locator('#gps-latitude')).to_have_text('Hidden')
    expect(page.locator('#gps-reveal')).to_be_enabled()
    assert page.evaluate('sent') == [REQUEST, SKY_REQUEST]


@pytest.mark.parametrize('width', [320, 360, 600, 970, 1220])
def test_battery_time_warning_recovers_and_clears(page, width):
    page.set_viewport_size({'width': width, 'height': 780})
    frozen_read(page, packet(flags=95, utc=0))
    note = page.locator('#gps-time-note')
    expect(note).to_contain_text('UTC')
    expect(note).to_contain_text('Battery sharing')
    expect(note).to_be_visible()
    assert note.evaluate('n=>n.scrollWidth<=n.clientWidth && n.getBoundingClientRect().right<=innerWidth')

    def positions():
        return page.evaluate("""() => ['gps-reveal','network-map'].map(id =>
            Math.round(document.getElementById(id).getBoundingClientRect().top + scrollY))""")

    status(page, 'Position fix')
    page.evaluate("document.getElementById('gps-reveal').click()")
    expect(page.locator('#gps-latitude')).to_have_text('-12.3456789°')
    before = positions()
    page.evaluate('p=>window.reply=p', packet(utc=FROZEN_UTC+1))
    page.clock.run_for(1000)
    expect(note).to_have_text('')
    assert positions() == before
    page.evaluate('p=>window.reply=p', packet(utc=FROZEN_UTC+4, age=4999))
    page.clock.run_for(1000)
    expect(note).to_contain_text('ahead')
    assert positions() == before
    page.clock.run_for(1)
    status(page, 'Fix expired')
    expect(note).to_have_text('')


def test_battery_time_allows_transport_delay(page):
    frozen_read(page, None)
    page.clock.run_for(900)
    page.evaluate('answer', packet(utc=FROZEN_UTC+1, age=100))
    status(page, 'Position fix')
    expect(page.locator('#gps-time-note')).to_have_text('')


def test_position_and_sky_age_agree_at_expiry(page):
    frozen_read(page, packet(age=4999), sky(age=4999))
    status(page, 'Position fix')
    expect(page.locator('#gps-age')).to_have_text('4.9 s')
    expect(page.locator('#gps-sky-age')).to_have_text('4.9 s')
    page.clock.run_for(1)
    status(page, 'Fix expired')
    expect(page.locator('#gps-age')).to_have_text(DASH)
    expect(page.locator('#gps-sky-age')).to_have_text(DASH)
    expect(page.locator('#gps-reveal')).to_be_disabled()


def test_reception_distinguishes_used_in_view_and_peak(page):
    frozen_read(page, no_fix(), sky(7, 'D', 0, 33, 50, 0))
    status(page, 'Searching for a fix')
    expect(page.locator('#gps-satellites')).to_have_text('0')
    expect(page.locator('#gps-sky-source')).to_have_text('BeiDou (BD)')
    expect(page.locator('#gps-sky-view')).to_have_text('0')
    expect(page.locator('#gps-sky-peak')).to_have_text('33 dB-Hz')
    expect(page.locator('#gps-sky-count')).to_have_text('0')
    expect(page.locator('#gps-sky-note')).to_contain_text('none in view')
    expect(page.locator('#gps-reveal')).to_be_disabled()
    page.clock.run_for(1999)
    assert page.evaluate('sent') == [REQUEST, SKY_REQUEST, REQUEST]
    for data, source, view, peak in [
        (sky(3, 'P', 0, 0), 'GPS (GP)', '0', DASH),
        (sky(3, 'L', 2, 0), 'GLONASS (GL)', '2', DASH),
        (sky(7, 'Q', 4, 22), 'Q', '4', '22 dB-Hz'),
        (sky(1, None, 0, 0, 65535), DASH, DASH, DASH),
    ]:
        page.evaluate("p=>window.reception=p", data)
        page.clock.run_for(2000)
        expect(page.locator('#gps-sky-source')).to_have_text(source)
        expect(page.locator('#gps-sky-view')).to_have_text(view)
        expect(page.locator('#gps-sky-peak')).to_have_text(peak)
        expect(page.locator('#gps-sky-count')).to_have_text(str(0xc0db))
        if view == '0':
            expect(page.locator('#gps-note')).to_contain_text('no satellites in view')
        if source == 'GLONASS (GL)':
            expect(page.locator('#gps-note')).to_contain_text('not reported a positive signal level')
    expect(page.locator('#gps-sky-note')).to_contain_text('Visibility is unknown')
    assert page.evaluate('sent.filter(p=>p[2]===2).length') == 5


def test_sky_unsupported_no_retry_no_timeout_noise_and_no_crossed_reply(page):
    frozen_read(page, reception=None)
    page.clock.run_for(349)
    assert page.evaluate('pending.cmd') == 0x76
    page.evaluate('answer', FIX)  # A late GPS response cannot satisfy SKY.
    assert page.evaluate('pending.cmd') == 0x76
    page.clock.run_for(1)
    expect(page.locator('#gps-sky-note')).to_contain_text('unavailable')
    status(page, 'Position fix')
    page.evaluate('window.reply=null')
    page.clock.run_for(650)
    page.evaluate('answer', sky())  # Late SKY cannot poison the GPS waiter.
    assert page.evaluate('pending.cmd') == 0x76
    page.evaluate('p=>{window.reply=p;answer(p)}', FIX)
    page.clock.run_for(5000)
    status(page, 'Position fix')
    expect(page.locator('#gps-latitude')).to_have_text('Hidden')
    assert page.evaluate('sent') == [REQUEST, SKY_REQUEST]+[REQUEST]*6
    assert page.evaluate("events.every(e=>e.kind!=='timeout')")
    assert page.evaluate("state.kissLog.every(line=>line.opName!=='CMD_GPS')")
    page.evaluate("document.getElementById('gps-toggle').click()")
    cleared(page)
    page.evaluate("p=>{window.reception=p;document.getElementById('gps-toggle').click()}", sky())
    page.clock.run_for(1000)
    expect(page.locator('#gps-sky-source')).to_have_text('GPS (GP)')


def test_sky_never_accepts_inconsistent_flags_and_ages(page):
    invalid = [sky()[:-1], sky()+[0], sky(flags=15), sky(flags=6), sky(flags=5),
               sky(flags=3), sky(peak=0), sky(talker='8'), sky(view=33), sky(peak=100),
               sky(age=65535), sky(1, 'P', 0, 0, 65535), sky(1, None, 0, 0, 0)]
    for offset in [0, 1, 2, 3]:
        data = sky()
        data[offset] = 42
        invalid.append(data)
    assert page.evaluate("rows=>rows.every(p=>decodeSky(Uint8Array.from(p))===null)", invalid)
    frozen_read(page, reception=sky(flags=15))
    page.clock.run_for(3000)
    status(page, 'Position fix')
    expect(page.locator('#gps-sky-note')).to_contain_text('unavailable')
    expect(page.locator('#gps-sky-metrics')).to_be_hidden()
    assert page.evaluate('sent') == [REQUEST, SKY_REQUEST]+[REQUEST]*3


def test_sky_expires_while_position_polls_continue(page):
    frozen_read(page, no_fix(), sky(age=3900))
    expect(page.locator('#gps-sky-peak')).to_have_text('41 dB-Hz')
    page.clock.run_for(1101)
    expect(page.locator('#gps-sky-note')).to_contain_text('Visibility is unknown')
    for field in ['source', 'peak', 'view', 'age']:
        expect(page.locator('#gps-sky-' + field)).to_have_text(DASH)
    status(page, 'Searching for a fix')
    page.clock.run_for(900)
    expect(page.locator('#gps-sky-peak')).to_have_text('41 dB-Hz')
    page.evaluate('identify(234)')
    page.clock.run_for(4500)
    cleared(page)
    assert page.evaluate('sent') == [REQUEST, SKY_REQUEST, REQUEST, REQUEST, SKY_REQUEST]


def test_missing_position_once_clears_and_retries_but_invalid_stops(page):
    frozen_read(page)
    page.evaluate("document.getElementById('gps-reveal').click(); window.reply=null")
    expect(page.locator('#gps-latitude')).to_have_text('-12.3456789°')
    page.clock.run_for(2300)
    status(page, 'GPS reply missed')
    expect(page.locator('#gps-reveal')).to_be_disabled()
    expect(page.locator('#gps-latitude')).to_have_text(DASH)
    expect(page.locator('#gps-reception')).to_be_hidden()
    expect(page.locator('#gps-sky-view')).to_have_text(DASH)
    page.clock.run_for(2000)
    assert page.evaluate('sent') == [REQUEST, SKY_REQUEST, REQUEST]
    page.evaluate("answer", packet(age=4000))
    status(page, 'GPS reply missed')
    expect(page.locator('#gps-reveal')).to_be_disabled()
    page.evaluate("p=>window.reply=p", FIX)
    page.clock.run_for(150)
    status(page, 'Position fix')
    expect(page.locator('#gps-latitude')).to_have_text('Hidden')
    page.evaluate("p=>window.reply=p", FIX[:12])
    page.clock.run_for(5000)
    status(page, 'Invalid GPS reply')
    cleared(page)
    assert page.evaluate('sent') == [REQUEST, SKY_REQUEST, REQUEST, REQUEST, SKY_REQUEST, REQUEST]


def test_sky_late_after_stop_cannot_restore_session(page):
    frozen_read(page, reception=None)
    page.evaluate("document.getElementById('gps-toggle').click()")
    page.evaluate('answer', sky())
    page.clock.run_for(5000)
    cleared(page)
    assert page.evaluate('sent') == [REQUEST, SKY_REQUEST]
    assert page.evaluate('!pending && !gpsPanel.reading')
    assert page.evaluate('sendKissCommand(0x76,[2]).then(()=>false,()=>true)')


def test_reception_fits_narrow_and_wide_views(page):
    frozen_read(page, no_fix(), sky(7, 'L', 32, 99, 1000, 65535))
    for width in (320, 390, 640, 779, 780, 960, 1280):
        page.set_viewport_size({'width': width, 'height': 800})
        assert page.locator('#gps-reception').evaluate("""panel=>panel.offsetWidth>0 &&
            document.documentElement.scrollWidth===innerWidth &&
            [panel,...panel.querySelectorAll('dt,dd')].every(n=>n.scrollWidth<=n.clientWidth)
        """), width
        expect(page.locator('#gps-sky-source')).to_have_text('GLONASS (GL)')
        expect(page.locator('#gps-sky-peak')).to_have_text('99 dB-Hz')


def test_orphan_position_cannot_revive_aged_sample(page):
    frozen_read(page, packet(age=3000))
    page.evaluate('window.reply=null')
    page.clock.run_for(1000)
    page.evaluate('p=>setTimeout(()=>answer(p),1500)', packet(age=4000))
    page.clock.run_for(1500)
    expect(page.locator('#gps-reveal')).to_be_disabled()
    expect(page.locator('#gps-latitude')).to_have_text(DASH)
    page.clock.run_for(3300)
    status(page, 'No GPS reply')
    cleared(page)


def test_missing_position_no_read_reuse_on_restart(page):
    frozen_read(page)
    page.evaluate('window.reply=null')
    page.clock.run_for(5500)
    status(page, 'No GPS reply')
    page.evaluate("document.getElementById('gps-toggle').click()")
    assert page.evaluate('sent') == [REQUEST, SKY_REQUEST, REQUEST]
    page.evaluate('answer', FIX)
    cleared(page)


MOVED = -337654321


def revealed_then_silent(page):
    frozen_read(page)
    page.evaluate("document.getElementById('gps-reveal').click();window.reply=null")


@pytest.mark.parametrize('age', [3700, 3701])
def test_delayed_reply_age_boundary(page, age):
    revealed_then_silent(page)
    page.clock.run_for(2299)
    expect(page.locator('#gps-latitude')).to_have_text('-12.3456789°')
    page.evaluate('answer', packet(age=age, lat=MOVED))
    if age == 3700:
        status(page, 'Position fix')
        expect(page.locator('#gps-latitude')).to_have_text('-33.7654321°')
        expect(page.locator('#gps-age')).to_have_text('4.9 s')
        page.clock.run_for(1)
    status(page, 'Fix expired')
    expect(page.locator('#gps-latitude')).to_have_text(DASH)
    page.evaluate('p=>window.reply=p', FIX)
    page.clock.run_for(101)
    status(page, 'Position fix')
    expect(page.locator('#gps-latitude')).to_have_text('Hidden')


@pytest.mark.parametrize('stalled', [False, True])
def test_missed_reply_drain_boundary(page, stalled):
    revealed_then_silent(page)
    page.clock.run_for(2300)
    status(page, 'GPS reply missed')
    page.clock.run_for(2999)
    late = packet(age=0, lat=MOVED)
    if not stalled:
        page.evaluate('answer', late)
    status(page, 'GPS reply missed')
    expect(page.locator('#gps-latitude')).to_have_text(DASH)
    page.clock.run_for(1)
    if stalled:
        status(page, 'No GPS reply')
        page.evaluate('answer', late)
        cleared(page)
        return
    assert page.evaluate('sent') == [REQUEST, SKY_REQUEST, REQUEST, REQUEST]
    expect(page.locator('#gps-note')).to_contain_text('fresh position')
    page.clock.run_for(2999)
    page.evaluate('answer', packet(age=2000, lat=MOVED))
    status(page, 'Position fix')
    expect(page.locator('#gps-latitude')).to_have_text('Hidden')
    page.clock.run_for(1)
    status(page, 'Fix expired')


def test_slow_positions_do_not_claim_missing_gsv(page):
    frozen_read(page)
    page.evaluate('window.reply=null')
    page.clock.run_for(1000)
    for _ in range(4):
        page.clock.run_for(600)
        page.evaluate('answer', FIX)
        page.clock.run_for(400)
    status(page, 'Position fix')
    assert page.evaluate('sent.filter(p=>p[2]===2).length') == 1
    expect(page.locator('#gps-sky-note')).to_have_text(
        'Reception check is out of date. Visibility is unknown.')
