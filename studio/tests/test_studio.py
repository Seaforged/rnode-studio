"""Browser tests for RNode Studio (simulator only; no hardware is touched).

    python -I -m pytest tests -q
    set STUDIO_HTML=<other.html> to run the same tests against another build (e.g. the original RC2).
"""
import hashlib
import json
import os
import re
import sys
import threading
import urllib.request
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.serialization import load_der_public_key
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import serve  # noqa: E402

ZIP_186 = Path(os.environ.get('STUDIO_ZIP_186', Path.home() / '.config/rnodeconf/update/1.86/rnode_firmware_heltec32v4pa.zip'))
PIN_186 = '75ed47d6a4259e9d073cda680b7323eda420659e117ca4ce42c119b2c9513805'
ASSET = 'rnode_firmware_heltec32v4pa.zip'
BASE = None


def release(tag, digest, published):
    return {'tag_name': tag, 'draft': False, 'prerelease': False, 'published_at': published + 'T00:00:00Z',
            'html_url': f'https://github.com/markqvist/RNode_Firmware/releases/tag/{tag}',
            'assets': [{'name': ASSET, 'size': 2730342, 'digest': digest and 'sha256:' + digest}]}


# 1.85's digest belongs to other bytes, so serving it the 1.86 ZIP simulates tampering.
RELEASES = [release('1.86', PIN_186, '2026-04-24'), release('1.85', 'ab' * 32, '2026-01-10'),
            release('1.82', None, '2025-03-01')]


@pytest.fixture(scope='session')
def server(tmp_path_factory):
    global BASE
    if os.environ.get('STUDIO_HTML'):
        serve.PAGE = Path(os.environ['STUDIO_HTML'])
    with serve.make_server(0, tmp_path_factory.mktemp('bench-logs')) as httpd:
        BASE = f'http://127.0.0.1:{httpd.server_port}/'
        worker = threading.Thread(target=httpd.serve_forever, daemon=True)
        worker.start()
        try:
            yield httpd
        finally:
            httpd.shutdown()
            worker.join()


@pytest.fixture(scope='module')
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch(channel='chrome', headless=True)
        yield b
        b.close()


@pytest.fixture
def context(browser, server):
    ctx = browser.new_context(permissions=['clipboard-read', 'clipboard-write'])
    ctx.route('https://api.github.com/**', lambda r: r.fulfill(status=200, content_type='application/json',
                                                               headers={'Access-Control-Allow-Origin': '*'},
                                                               body=json.dumps(RELEASES)))
    ctx.route('**/gh/download/**', lambda r: r.fulfill(status=200, body=ZIP_186.read_bytes(),
                                                       headers={'Content-Type': 'application/zip', 'X-RNode-Proxy': '1'}))
    yield ctx
    ctx.close()


@pytest.fixture
def page(context):
    pg = context.new_page()
    pg.problems = []
    pg.on('pageerror', lambda e: pg.problems.append(str(e)))
    pg.on('console', lambda m: pg.problems.append(m.text) if m.type == 'error' else None)
    pg.goto(BASE)
    expect(pg.locator('#pipe-status-text')).to_contain_text('Simulator')
    yield pg
    assert pg.problems == [], f'page errors or CSP violations: {pg.problems}'


def toasts(pg):
    return pg.eval_on_selector('#toast-stack', 'e => e.innerText')


def wait_toast(pg, text, timeout=15000):
    expect(pg.locator('#toast-stack')).to_contain_text(text, timeout=timeout)


def advanced(pg, tab):
    pg.click('#btn-ui-advanced')
    pg.click(f'.adv-tab-btn[data-adv-tab="{tab}"]')


def status(pg):
    return pg.eval_on_selector('#pipe-status-text', 'e => e.textContent')


def wait_status(pg, text, timeout=30000):
    expect(pg.locator('#pipe-status-text')).to_contain_text(text, timeout=timeout)


def download_release(pg, tag):
    pg.select_option('#sel-release', tag)  # waits for the release option to appear
    pg.click('#btn-gh-download')


# ---------------------------------------------------------------- network behaviour
def test_page_load_contacts_nothing_but_itself(browser, server):
    ctx = browser.new_context()
    requests = []
    ctx.on('request', lambda r: requests.append(r.url))
    pg = ctx.new_page()
    pg.goto(BASE)
    pg.wait_for_timeout(1500)
    ctx.close()
    assert requests == [BASE], requests


# ---------------------------------------------------------------- F1 generated config
def test_usb_config_requires_a_typed_port(page):
    advanced(page, 'rns')
    page.select_option('#rns-transport', 'usb-win')
    output = page.eval_on_selector('#rns-output', 'e => e.textContent')
    assert 'COM3' in output and 'Type this RNode’s serial port' in output and 'port = ' not in output
    assert page.is_disabled('#btn-dl-rns')
    page.fill('#rns-port', 'COM9')
    output = page.eval_on_selector('#rns-output', 'e => e.textContent')
    assert '  port = COM9' in output and page.is_enabled('#btn-dl-rns')


# ---------------------------------------------------------------- F4 console allowlist
def test_kiss_frame_boundaries_and_decoder_recovery(page):
    frames = page.evaluate("""() => {
        const decoded = [];
        const consume = kissDecoder((cmd, payload) => decoded.push([cmd, ...payload]));
        // Boot noise, a truncated escape, an invalid escape, and an oversized frame.
        consume([65,66,67,192,8,219,192,8,219,11,192,0]);
        consume(new Uint8Array(4097));
        const data = Uint8Array.from({length:508}, (_,i)=>i%2 ? 219 : 192);
        for (const byte of encodeKissFrame(0,data)) consume([byte]);
        consume([192,8,70,192,8,70,192]);
        return decoded;
    }""")
    assert frames == [[0] + [192, 219] * 254, [8, 70], [8, 70]]


def test_stalled_usb_write_aborts_without_another_command(page):
    outcome = page.evaluate("""async () => {
        const messages = [];
        const usb = {type:'usb', ready:true,
            writer:{write() { messages.push('write'); return new Promise(()=>{}); },
                    async abort() { messages.push('abort'); }, releaseLock() {}},
            reader:{async cancel() {}}, port:{async close() { messages.push('close'); }}};
        changeSession(usb);
        await runAction(async () => {
            await sendKissCommand(KISS.CMD_BLINK,[1]);
            await sendKissCommand(KISS.CMD_BLINK,[1]);
        });
        return [current.type, state.busy, messages];
    }""")
    assert outcome == ['none', False, ['write', 'abort', 'close']]
    wait_toast(page, 'USB write timed out')


def test_console_refuses_saved_setting_commands(page):
    advanced(page, 'eeprom')
    for frame in ('46 01', '63 3D', '6A 02', '45 10'):
        page.fill('#inp-manual-cmd', frame)
        page.press('#inp-manual-cmd', 'Enter')
        wait_toast(page, 'Use its dedicated control')
        page.evaluate("document.getElementById('toast-stack').replaceChildren()")
    page.fill('#inp-manual-cmd', '30 01')  # blink is allowed
    page.press('#inp-manual-cmd', 'Enter')
    page.wait_for_timeout(300)
    assert 'dedicated control' not in toasts(page)


# ---------------------------------------------------------------- F6 serial number
def test_provisioning_requires_a_serial(page):
    advanced(page, 'flash')
    page.click('#btn-run-all-steps')
    wait_toast(page, 'exactly 8 hex digits')


# ---------------------------------------------------------------- F5 releases from GitHub
def test_release_list_shows_every_release_for_the_board(page):
    advanced(page, 'flash')
    expect(page.locator('#sel-release option')).to_have_count(3)
    labels = page.eval_on_selector_all('#sel-release option', 'os => os.map(o => o.textContent)')
    assert labels[0].startswith('1.86 · latest') and labels[1].startswith('1.85') and 'no checksum' in labels[2]
    page.select_option('#sel-release', '1.85')
    assert 'Not for Heltec V4.3' in page.eval_on_selector('#release-note', 'e => e.textContent')
    assert '/releases/download/1.85/' in page.get_attribute('#fw-source', 'href')


@pytest.mark.skipif(not ZIP_186.exists(), reason='local 1.86 ZIP missing')
def test_download_verifies_against_github_checksum_and_installs(page):
    advanced(page, 'flash')
    page.check('#chk-allow-unverified')
    download_release(page, '1.86')
    wait_status(page, '1.86 release ZIP verified (GitHub release checksum)')
    page.uncheck('#chk-allow-unverified')
    assert page.evaluate('selectedPlan.verifiedBy') == 'GitHub release checksum'
    page.fill('#prov-serial', '00000007')
    page.click('#btn-run-all-steps')
    wait_status(page, 'Running and stored application hashes match', 60000)
    assert page.evaluate('[state.device.fwMajor, state.device.fwMinor]') == [1, 86]


@pytest.mark.skipif(not ZIP_186.exists(), reason='local 1.86 ZIP missing')
def test_release_186_honors_pin_even_without_github_digest(page):
    page.route('https://api.github.com/**', lambda r: r.fulfill(
        status=200, content_type='application/json', headers={'Access-Control-Allow-Origin': '*'},
        body=json.dumps([release('1.86', None, '2026-04-24')])))
    advanced(page, 'flash')
    download_release(page, '1.86')
    wait_status(page, '1.86 release ZIP verified (built-in 1.86 checksum)')
    assert 'Built-in 1.86 checksum' in page.inner_text('#release-note')


@pytest.mark.skipif(not ZIP_186.exists(), reason='local 1.86 ZIP missing')
def test_tampered_release_is_rejected(page):
    advanced(page, 'flash')
    download_release(page, '1.85')
    wait_status(page, 'does not match the checksum GitHub publishes')
    assert page.evaluate('selectedPlan') is None


@pytest.mark.skipif(not ZIP_186.exists(), reason='local 1.86 ZIP missing')
def test_release_without_checksum_needs_opt_in(page):
    advanced(page, 'flash')
    download_release(page, '1.82')
    wait_status(page, 'publishes no checksum')
    page.check('#chk-allow-unverified')
    page.click('#btn-gh-download')
    wait_status(page, '1.82 release ZIP unverified')
    page.fill('#prov-serial', '00000008')
    page.click('#btn-run-all-steps')
    wait_status(page, 'Running and stored application hashes match', 60000)
    assert page.evaluate('[state.device.fwMajor, state.device.fwMinor]') == [1, 82]


@pytest.mark.skipif(not ZIP_186.exists(), reason='local 1.86 ZIP missing')
def test_revoking_checksum_exception_disarms_usb_install(page):
    advanced(page, 'flash')
    page.click('#btn-toggle-sim')  # disconnected, no USB port selected
    page.check('#chk-allow-unverified')
    download_release(page, '1.82')
    page.wait_for_selector('body:not([aria-busy]) #btn-step-flash:enabled')
    page.click('#btn-step-flash')
    warning = page.inner_text('#modal-body')
    page.click('#modal-cancel')
    page.uncheck('#chk-allow-unverified')
    assert page.is_disabled('#btn-step-flash') and page.is_disabled('#btn-run-all-steps')
    assert 'unverified' in warning.lower() and 'verified by none' not in warning.lower()
    page.check('#chk-allow-unverified')
    assert page.is_disabled('#btn-step-flash')  # a new load is required


@pytest.mark.skipif(not ZIP_186.exists(), reason='local 1.86 ZIP missing')
@pytest.mark.parametrize('stage', ['download', 'inspection'])
def test_revoking_checksum_exception_cancels_pending_zip(page, stage):
    advanced(page, 'flash')
    page.click('#btn-toggle-sim')
    page.check('#chk-allow-unverified')
    # Recheck before the pending fetch or ZIP reader can finish.
    page.evaluate("""stage => {
        const owner = stage === 'download' ? window : RNodeFlashLib.JSZip;
        const key = stage === 'download' ? 'fetch' : 'loadAsync';
        const read = owner[key].bind(owner);
        owner[key] = async (...args) => {
            if (key === 'fetch' && !String(args[0]).startsWith('/gh/download/')) return read(...args);
            await new Promise(resolve => {
                window.continueZip = resolve;
                document.body.dataset.pendingZip = '1';
            });
            return read(...args);
        };
    }""", stage)
    download_release(page, '1.82')
    page.wait_for_selector('body[data-pending-zip]')
    page.uncheck('#chk-allow-unverified')
    page.check('#chk-allow-unverified')
    page.evaluate('window.continueZip()')
    page.wait_for_selector('body:not([aria-busy])')
    assert page.is_disabled('#btn-step-flash') and page.is_disabled('#btn-run-all-steps')
    assert page.evaluate('selectedPlan') is None


def test_usb_downgrade_warning_before_confirmation(page):
    page.route('**/gh/download/**', lambda route: route.fulfill(
        status=200, body=firmware_fixture('valid'),
        headers={'Content-Type': 'application/zip', 'X-RNode-Proxy': '1'}))
    advanced(page, 'flash')
    page.check('#chk-allow-unverified')
    download_release(page, '1.82')
    wait_status(page, '1.82 release ZIP unverified')
    # Display the USB warning for a synthetic 1.86 connection. Never open a port.
    page.evaluate("""() => {
        window.oldSession=current;
        current={type:'usb', ready:true};
        state.device.fwMajor=1;
        state.device.fwMinor=86;
        refreshFlashUI();
    }""")
    try:
        page.click('#btn-step-flash', timeout=5000)
        warning = page.inner_text('#modal-body')
        assert 'DOWNGRADE from 1.86 to 1.82' in warning
        assert 'V4.3' in warning and 'KCT8103L' in warning and 'Unverified ZIP' in warning
        page.click('#modal-cancel')
    finally:
        page.evaluate('() => { current=window.oldSession; }')


def test_release_zip_limit_includes_exactly_16_mib(page):
    advanced(page, 'flash')
    # At the boundary a dummy ZIP must reach the checksum check, then fail closed.
    load = "size => handleFirmwareFile(new File([new Uint8Array(size)], 'test.zip'))"
    page.evaluate(load, 16 * 1024 * 1024)
    assert 'ZIP SHA-256 mismatch' in status(page)
    page.evaluate(load, 16 * 1024 * 1024 + 1)
    assert 'at most 16 MiB' in status(page)
    assert page.evaluate('selectedPlan') is None


def firmware_fixture(case):
    """Small synthetic ESP32-S3 archive. Only the simulator inspects these bytes."""
    import io
    import zipfile

    stem = ASSET[:-4]
    header = bytearray(24)
    header[0], header[12], header[23] = 0xe9, 9, 1
    image = header + hashlib.sha256(header).digest()
    partition = ('./' if case == 'alias' else '') + stem + '.partitions'
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, 'w', compression=zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr(stem + '.bootloader', image)
        bundle.writestr(partition, bytes(8192 if case in ('oversized', 'underreported') else 4096))
        bundle.writestr(stem + '.boot_app0', bytes(8192))
        if case == 'bad_image':
            image[-1] ^= 1
        bundle.writestr(stem + '.bin', image)
        bundle.writestr('console_image.bin', bytes(4), compress_type=zipfile.ZIP_STORED)
        bundle.writestr('unused.txt', bytes(128 * 1024))
    data = bytearray(archive.getvalue())
    # Change one field in the central directory, leaving the compressed bytes alone.
    target = 'unused.txt' if case == 'irrelevant' else partition
    central = data.index(target.encode(), data.index(b'PK\x01\x02')) - 46
    assert data[central:central + 4] == b'PK\x01\x02'
    if case == 'underreported':
        data[central + 24:central + 28] = (4096).to_bytes(4, 'little')
    elif case in ('bad_crc', 'irrelevant'):
        data[central + 16] ^= 1
    return bytes(data)


@pytest.mark.parametrize(('case', 'message'), [
    ('oversized', 'Invalid ZIP size'),
    ('underreported', 'exceeds its declared size'),
    ('bad_crc', 'CRC32 mismatch'),
    ('bad_image', 'Invalid ESP image digest'),
    ('alias', 'Missing or invalid firmware segment'),
    ('irrelevant', '1.82 release ZIP unverified'),
])
def test_release_extracts_only_bounded_firmware_segments(page, case, message):
    archive = firmware_fixture(case)
    page.route('**/gh/download/**', lambda route: route.fulfill(
        status=200, body=archive, headers={'Content-Type': 'application/zip', 'X-RNode-Proxy': '1'}))
    advanced(page, 'flash')
    page.evaluate("""() => {
        const zip = RNodeFlashLib.JSZip, read = zip.loadAsync.bind(zip);
        window.openedSegments = [];
        zip.loadAsync = async (...args) => {
            const archive = await read(...args);
            archive.forEach((name, entry) => {
                const open = entry.internalStream.bind(entry);
                entry.internalStream = type => {
                    window.openedSegments.push(name);
                    return open(type);
                };
            });
            return archive;
        };
    }""")
    page.check('#chk-allow-unverified')
    download_release(page, '1.82')
    page.wait_for_selector('body:not([aria-busy])')
    assert message in status(page), status(page)
    assert page.evaluate('!!selectedPlan') == (case == 'irrelevant')
    opened = page.evaluate('window.openedSegments')
    assert 'unused.txt' not in opened
    if case in ('oversized', 'alias'):
        assert opened == []
    elif case == 'irrelevant':
        assert len(set(opened)) == len(opened) == 5


# ---------------------------------------------------------------- F2 persistent signing key
def test_two_first_use_tabs_retain_the_same_key(page, context):
    second = context.new_page()
    second.goto(BASE)
    # Both reads must see an empty database before either tab finishes generation.
    for pg in (page, second):
        pg.evaluate("""() => {
          const generate = crypto.subtle.generateKey.bind(crypto.subtle);
          crypto.subtle.generateKey = (...args) => new Promise(resolve => {
            window.resumeKey = () => resolve(generate(...args));
            document.body.dataset.keyReady = '1';
          });
          window.der = SigningKey.publicDer().then(der => Array.from(der));
        }""")
        pg.wait_for_selector('body[data-key-ready]', timeout=5000)
    for pg in (page, second):
        pg.evaluate("() => window.resumeKey()")
    der = page.evaluate('window.der')
    assert der == second.evaluate('window.der')
    second.reload()
    assert der == second.evaluate('async () => Array.from(await SigningKey.publicDer())')


@pytest.mark.skipif(not ZIP_186.exists(), reason='local 1.86 ZIP missing')
def test_trusted_key_validates_a_studio_provisioned_board(context, page):
    advanced(page, 'flash')
    page.click('#btn-copy-trust')
    page.wait_for_selector('#trust-command:not([hidden])')
    command = page.eval_on_selector('#trust-command', 'e => e.textContent')
    assert re.fullmatch(r'rnodeconf --trust-key 30[0-9a-f]+', command)
    download_release(page, '1.86')
    wait_status(page, 'verified')
    page.fill('#prov-serial', '00000007')
    page.click('#btn-run-all-steps')
    wait_status(page, 'Running and stored application hashes match', 60000)
    rom = bytes(page.evaluate('Array.from(state.device.eeprom)'))
    assert rom[3:7] == bytes.fromhex('00000007') and rom[0x9B] == 0x73
    # The check rnodeconf makes for "Validated - Local signature" (RSA-PSS, SHA-256, salt 94).
    key = load_der_public_key(bytes.fromhex(command.split()[-1]))
    key.verify(rom[27:155], rom[11:27], padding.PSS(padding.MGF1(hashes.SHA256()), 94), hashes.SHA256())
    with page.expect_download() as downloaded:
        page.click('#btn-save-pubkey', timeout=3000)
    assert downloaded.value.path().read_bytes() == bytes.fromhex(command.split()[-1])
    # Same key after a reload: one trust step covers every board signed in this browser.
    again = context.new_page()
    again.goto(BASE)
    again.click('#btn-ui-advanced')
    again.click('.adv-tab-btn[data-adv-tab="flash"]')
    again.click('#btn-copy-trust')
    again.wait_for_selector('#trust-command:not([hidden])')
    assert again.eval_on_selector('#trust-command', 'e => e.textContent') == command
    with again.expect_download() as downloaded:
        again.click('#btn-save-pubkey', timeout=3000)
    assert downloaded.value.suggested_filename == 'rnode-browser-public.der'
    assert downloaded.value.path().read_bytes() == bytes.fromhex(command.split()[-1])


# ---------------------------------------------------------------- F3 restore
def test_demo_download_round_trip_and_renamed_usb_rejection(page):
    advanced(page, 'eeprom')
    original = bytes(page.evaluate('Array.from(virtual.rom)'))
    with page.expect_download() as download:
        page.click('#btn-eeprom-backup')
    data = download.value.path().read_bytes()
    assert data == b'RNDEMO1\n' + original
    file = {'name': 'renamed.bin', 'mimeType': 'application/octet-stream', 'buffer': data}
    page.evaluate("() => { window.simSession = current; current = {type:'usb',ready:true}; }")
    page.set_input_files('#inp-eeprom-restore', file)
    wait_toast(page, 'simulator backup only')
    assert not page.is_visible('#modal-confirm')
    page.evaluate('() => { current = simSession; virtual.rom.fill(255); }')
    page.set_input_files('#inp-eeprom-restore', file)
    page.click('#modal-confirm')
    wait_toast(page, 'EEPROM restored and verified after restart')
    assert bytes(page.evaluate('Array.from(virtual.rom)')) == original


def test_usb_rejects_simulator_and_blank_signatures(page):
    advanced(page, 'eeprom')
    result = page.evaluate("""() => {
      const sim = current, backup = state.device.eeprom.slice();
      const check = name => {
        try { checkBackup(backup, name); return 'accepted'; }
        catch (e) { return e.message; }
      };
      try {
        current = {type:'usb', ready:true};
        const rejected = [check('renamed.bin')];
        backup.fill(0,27,155);
        rejected.push(check('blank.bin'));
        backup[27]=1;
        rejected.push(check('rnode-demo-00000010.bin'));
        return rejected;
      } finally { current = sim; }
    }""")
    assert all('simulator' in r or 'signature' in r for r in result), result


def test_restore_does_not_follow_a_replaced_session(page):
    advanced(page, 'eeprom')
    original = bytes(page.evaluate('Array.from(state.device.eeprom)'))
    page.set_input_files('#inp-eeprom-restore', {'name': 'b.bin', 'mimeType': 'application/octet-stream', 'buffer': original})
    page.wait_for_selector('#modal-confirm')
    page.evaluate('() => { current = {...current}; virtual.rom.fill(255); }')
    page.click('#modal-confirm')
    page.wait_for_selector('body:not([aria-busy])')
    assert page.evaluate('virtual.rom.every(x => x === 255)')
    assert 'No active connection' in toasts(page)


def test_backup_restores_onto_a_wiped_board(page):
    advanced(page, 'eeprom')
    original = bytes(page.evaluate('Array.from(state.device.eeprom)'))
    page.set_input_files('#inp-eeprom-restore', files=[{'name': 'b.bin', 'mimeType': 'application/octet-stream', 'buffer': original}])
    page.click('#modal-confirm')
    wait_toast(page, 'Wipe it first')
    page.click('#btn-eeprom-wipe')
    page.click('#modal-confirm')
    wait_toast(page, 'Virtual EEPROM erased')
    assert page.evaluate('state.device.romInfo.blank')
    # A blank identity can have firmware-initialized settings outside the identity.
    assert original[0xaa] == 255
    page.evaluate('() => { virtual.rom[0xaa] = 9; }')
    page.set_input_files('#inp-eeprom-restore', files=[{'name': 'b.bin', 'mimeType': 'application/octet-stream', 'buffer': original}])
    page.click('#modal-confirm')
    wait_toast(page, 'EEPROM restored and verified after restart')
    assert bytes(page.evaluate('Array.from(state.device.eeprom)')) == original


def test_restore_rejects_a_damaged_backup(page):
    advanced(page, 'eeprom')
    damaged = bytearray(page.evaluate('Array.from(state.device.eeprom)'))
    damaged[5] ^= 0xFF  # serial byte: the MD5 checksum no longer matches
    page.set_input_files('#inp-eeprom-restore', files=[{'name': 'd.bin', 'mimeType': 'application/octet-stream', 'buffer': bytes(damaged)}])
    wait_toast(page, 'not a locked RNode identity with a valid checksum')


# ---------------------------------------------------------------- F7–F9 WiFi
def wifi(pg, mode, ssid, psk, channel=None):
    advanced(pg, 'wireless')
    pg.click(f'.wifi-mode-btn[data-wifi-mode="{mode}"]')
    pg.fill('#inp-wifi-ssid', ssid)
    pg.fill('#inp-wifi-psk', psk)
    if channel is not None:
        pg.fill('#inp-wifi-chn', str(channel))
    pg.click('#btn-apply-wifi')


def basic_wifi(page, mode):
    page.click('#btn-ui-basic')
    page.click('[data-basic-tab="wireless"]')
    page.click(f'[data-basic-wifi="{mode}"]')
    page.fill('#basic-wifi-ssid', 'Bench')
    page.fill('#basic-wifi-psk', 'password123')


@pytest.mark.parametrize('saved, expected', [(12, 1), (6, 6)])
def test_basic_hotspot_uses_a_valid_channel(page, saved, expected):
    # A board previously used in another region may already store channel 12.
    page.evaluate('async ch => { virtual.rom[0xbb] = ch; await readRom(); }', saved)
    basic_wifi(page, 2)
    assert f'channel {expected}.' in page.inner_text('#basic-wifi-note')
    page.click('#basic-btn-wifi-save')
    wait_toast(page, 'Network name and password verified')
    assert page.evaluate('Array.from(virtual.rom.slice(0xba,0xbc))') == [2, expected]
    assert page.input_value('#inp-wifi-chn') == str(expected)


def test_basic_join_replaces_previous_static_ip_with_dhcp(page):
    advanced(page, 'wireless')
    page.click('[data-wifi-mode="1"]')
    page.fill('#inp-wifi-ssid', 'OldNetwork')
    page.fill('#inp-wifi-psk', 'password123')
    page.fill('#inp-wifi-ip', '10.0.0.57')
    page.fill('#inp-wifi-nm', '255.255.255.0')
    page.click('#btn-apply-wifi')
    wait_toast(page, 'Network name and password verified')
    assert page.evaluate('Array.from(virtual.cfg.slice(0x42,0x4a))') == [10, 0, 0, 57, 255, 255, 255, 0]
    page.evaluate("document.getElementById('toast-stack').replaceChildren()")
    basic_wifi(page, 1)
    assert 'DHCP' in page.inner_text('#basic-wifi-note')
    page.click('#basic-btn-wifi-save')
    wait_toast(page, 'Network name and password verified')
    assert page.evaluate('Array.from(virtual.cfg.slice(0x42,0x4a))') == [0] * 8
    assert page.input_value('#inp-wifi-ip') == page.input_value('#inp-wifi-nm') == ''
    advanced(page, 'rns')
    page.select_option('#rns-transport', 'tcp')
    assert '10.0.0.57' not in page.inner_text('#rns-output')


def test_basic_join_detects_a_stale_netmask(page):
    # Simulate a device that persisted the credentials but missed the netmask update.
    page.evaluate("""() => {
        virtual.cfg.set([255,255,255,0], 0x46);
        const handle = handleVirtualRNodeCommand;
        handleVirtualRNodeCommand = (cmd, p) => {
            if (cmd !== KISS.CMD_WIFI_NM) handle(cmd, p);
        };
    }""")
    basic_wifi(page, 1)
    page.click('#basic-btn-wifi-save')
    wait_toast(page, 'WiFi credentials readback did not match')


@pytest.mark.parametrize('width,height', [(390, 844), (1280, 800)])
def test_dialog_keyboard_focus_is_contained_and_restored(page, width, height):
    page.set_viewport_size({'width': width, 'height': height})
    advanced(page, 'wireless')
    page.focus('#btn-forget-wifi')
    focused = lambda: page.evaluate('document.activeElement.id')
    for key, target in [('Enter', 'modal-cancel'), ('Tab', 'modal-confirm'),
                        ('Tab', 'modal-cancel'), ('Shift+Tab', 'modal-confirm'),
                        ('Escape', 'btn-forget-wifi'), ('Enter', 'modal-cancel'),
                        ('Enter', 'btn-forget-wifi')]:
        page.keyboard.press(key)
        assert focused() == target
    page.evaluate("openConfirmModal('Test','Check hardware first',()=>{},true)")
    for key, target in [('Tab', 'confirm-hardware'), ('Space', 'confirm-hardware'),
                        ('Shift+Tab', 'modal-confirm'), ('Escape', 'btn-forget-wifi')]:
        page.keyboard.press(key)
        assert focused() == target


def test_bluetooth_unpair_cannot_hide_an_open_pairing_window(page):
    advanced(page, 'wireless')
    page.clock.install()
    page.click('#btn-bt-pair')
    expect(page.locator('#bt-pin-display')).to_have_text(re.compile(r'^[0-9]{6}$'))
    assert page.is_disabled('#btn-bt-unpair')
    assert 'Pairing' in page.inner_text('#bt-pair-status')
    page.clock.fast_forward(36000)
    expect(page.locator('#bt-pin-display')).to_have_text('------')
    assert page.is_enabled('#btn-bt-unpair')
    assert 'startup' in page.inner_text('#bt-pair-status').lower()


def test_pairing_started_while_unpair_dialog_is_open_blocks_removal(page):
    advanced(page, 'wireless')
    page.click('#btn-bt-unpair')
    page.evaluate('handlePairingPin(state.device, 1234)')
    page.click('#modal-confirm')
    wait_toast(page, 'Wait for the pairing window')
    assert not page.evaluate("state.kissLog.some(row=>row.opName==='CMD_BT_UNPAIR')")
    expect(page.locator('#bt-pin-display')).to_have_text('001234')


def test_physical_pairing_pin_is_separate_from_bluetooth_startup_flag(page):
    advanced(page, 'wireless')
    page.clock.install()
    page.click('#btn-bt-off')
    wait_toast(page, 'Bluetooth setting verified')
    # A fresh button hold takes over five seconds. Earlier PINs may be buffered.
    page.clock.fast_forward(6000)
    page.evaluate('handlePairingPin(state.device, 27)')
    expect(page.locator('#bt-pin-display')).to_have_text('000027')
    assert page.inner_text('#bt-status-badge') == 'OFF'
    assert 'Pairing' in page.inner_text('#bt-pair-status')
    assert 'BT startup OFF' in page.text_content('#overview-wireless')
    page.click('#btn-bt-off')
    expect(page.locator('#bt-pin-display')).to_have_text('------')
    page.evaluate('handlePairingPin(state.device, 28)')
    assert page.evaluate('state.device.btPin') is None


def prepare_wifi_forget(page):
    advanced(page, 'wireless')
    page.evaluate("""async () => {
        virtual.rom.set([2,6], 0xba);
        virtual.cfg.fill(0x61, 0, 0x4a);
        virtual.cfg[0x20] = virtual.cfg[0x41] = 0;
        virtual.cfg[0x4a] = 99;
        await readRom();
        window.wifiCommands = [];
        const handle = handleVirtualRNodeCommand;
        handleVirtualRNodeCommand = (cmd, p) => {
            wifiCommands.push(cmd);
            if (cmd !== window.skipWifiCommand) handle(cmd, p);
            if (cmd === window.swapAfterCommand) changeSession({type:'sim', ready:true});
        };
    }""")
    page.fill('#inp-wifi-ssid', 'NetworkDraft')
    page.fill('#inp-wifi-psk', 'SecretDraft')
    page.fill('#inp-wifi-ip', '10.0.0.57')
    page.fill('#inp-wifi-nm', '255.255.255.0')
    page.click('#btn-forget-wifi')


def test_wifi_forget_requires_confirmation_and_verifies_only_network_fields(page):
    prepare_wifi_forget(page)
    assert 'SecretDraft' not in page.inner_text('#modal-body')
    page.click('#modal-cancel')
    assert page.evaluate('wifiCommands') == []
    assert page.input_value('#inp-wifi-psk') == 'SecretDraft'
    page.click('#btn-forget-wifi')
    page.click('#modal-confirm')
    wait_toast(page, 'WiFi off and network details cleared')
    assert page.evaluate('wifiCommands') == [0x6a, 0x51, 0x6b, 0x6c, 0x84, 0x85, 0x6d]
    assert page.evaluate('Array.from(virtual.rom.slice(0xba,0xbc))') == [0, 6]
    assert page.evaluate('Array.from(virtual.cfg.slice(0,0x4b))') == [0] * 74 + [99]
    for field in ('inp-wifi-ssid', 'inp-wifi-psk', 'inp-wifi-ip', 'inp-wifi-nm', 'basic-wifi-ssid', 'basic-wifi-psk'):
        assert page.input_value('#' + field) == ''
    assert page.inner_text('#wifi-status-badge') == 'OFF'
    assert page.evaluate('state.device.wifiMode === 0 && !state.device.wifiDraft')


def test_wifi_forget_requires_off_before_erasing_credentials(page):
    prepare_wifi_forget(page)
    page.evaluate('window.skipWifiCommand = KISS.CMD_WIFI_MODE')
    page.click('#modal-confirm')
    wait_toast(page, 'EEPROM readback did not match')
    assert page.evaluate('wifiCommands') == [0x6a, 0x51]
    assert page.evaluate('virtual.cfg[0x21]') == 0x61


@pytest.mark.parametrize('missed', ['CMD_WIFI_SSID', 'CMD_WIFI_PSK', 'CMD_WIFI_IP', 'CMD_WIFI_NM'])
def test_wifi_forget_detects_partial_clear_without_logging_secrets(page, missed):
    prepare_wifi_forget(page)
    page.evaluate('name => { window.skipWifiCommand = KISS[name]; }', missed)
    page.click('#modal-confirm')
    wait_toast(page, 'WiFi network details were not fully cleared')
    assert 'network details cleared' not in toasts(page)
    assert '616161616161' not in page.evaluate('JSON.stringify(state.kissLog)')
    assert 'SecretDraft' not in page.evaluate('JSON.stringify(state.kissLog)')


def test_wifi_forget_stops_on_session_change(page):
    prepare_wifi_forget(page)
    page.evaluate('window.swapAfterCommand = KISS.CMD_WIFI_SSID')
    page.click('#modal-confirm')
    wait_toast(page, 'No active connection')
    assert page.evaluate('wifiCommands') == [0x6a, 0x51, 0x6b]
    assert page.evaluate('virtual.cfg[0x21]') == 0x61


def test_wifi_forget_requires_supported_device_and_firmware(page):
    advanced(page, 'wireless')
    for update, enabled in [('state.device.fwMinor = 84', False), ('state.device.fwMinor = 85', True),
                            ('current.ready = false', False), ('current.ready = true', True),
                            ('state.device.board = BOARDS.find(b => !b.wifi)', False)]:
        page.evaluate(update + '; renderDeviceControls()')
        assert page.is_enabled('#btn-forget-wifi') == enabled


def test_wifi_credentials_are_read_back(page):
    wifi(page, 1, 'HomeNet', 'correct horse battery')
    wait_toast(page, 'Network name and password verified')


def test_wifi_credential_corruption_is_caught(page):
    # Make the simulated firmware store a damaged password.
    page.evaluate("""(() => { const real = handleVirtualRNodeCommand;
        handleVirtualRNodeCommand = (cmd, p) => real(cmd, cmd === 0x6C ? p.map((b, i) => i === 0 ? b ^ 1 : b) : p); })()""")
    wifi(page, 1, 'HomeNet', 'correct horse battery')
    wait_toast(page, 'WiFi credentials readback did not match')


def test_us_ap_channel_limited_to_11(page):
    wifi(page, 2, 'RNodeAP', 'password123', channel=12)
    wait_toast(page, 'Choose an AP channel from 1 to 11')


def test_long_wifi_password_explains_firmware_limit(page):
    wifi(page, 1, 'HomeNet', 'x' * 40)
    wait_toast(page, 'RNode firmware stores at most 32 bytes')


# ---------------------------------------------------------------- where the radio form's values came from
def radio_note(pg):
    return pg.eval_on_selector('#radio-note', 'e => e.hidden ? "" : e.textContent')


def test_form_says_where_radio_settings_came_from(page):
    advanced(page, 'radio')
    page.evaluate('rebooted(0)')  # host mode, nothing saved: firmware restarts with the radio unconfigured
    assert page.evaluate('state.device.radioSource') == 'defaults'
    assert 'Nothing is saved on this board' in radio_note(page)
    page.click('#btn-apply-radio')
    wait_toast(page, 'Not saved')
    assert 'not saved for startup' in radio_note(page)
    page.evaluate('rebooted(0)')
    assert 'Nothing is saved on this board' in radio_note(page)
    page.click('#btn-save-tnc')
    wait_toast(page, 'TNC startup settings verified')
    page.evaluate('rebooted(0)')
    assert page.evaluate('state.device.radioSource') == 'saved'
    assert 'saved on this board' in radio_note(page)


@pytest.mark.parametrize('fault', ['mismatch', 'device_error'])
def test_radio_apply_keeps_unverified_profile_in_standby_after_rejection(page, fault):
    advanced(page, 'radio')
    saved_rom = page.evaluate('Array.from(virtual.rom)')
    page.evaluate("""fault => {
        const real = handleVirtualRNodeCommand;
        handleVirtualRNodeCommand = (cmd, p) => {
            if (cmd === KISS.CMD_FREQUENCY && p.length === 4 && p.some(Boolean)) {
                if (fault === 'device_error') {
                    handleRealRxFrame(KISS.CMD_ERROR, Uint8Array.of(1));
                    return;
                }
                const changed = p.slice();
                changed[3] ^= 1;
                return real(cmd, changed);
            }
            return real(cmd, p);
        };
    }""", fault)
    page.click('#btn-apply-radio')
    wait_toast(page, 'radio is still in standby')
    assert page.evaluate('[virtual.online, state.device.radioOnline]') == [False, False]
    assert page.evaluate('Array.from(virtual.rom)') == saved_rom
    commands = page.evaluate("state.kissLog.filter(e => e.dir === 'TX').map(e => e.opName).reverse()")
    assert commands.index('CMD_RADIO_STATE') < commands.index('CMD_FREQUENCY')
    assert commands[-1] == 'CMD_FREQUENCY'
    assert 'CMD_CONF_SAVE' not in commands


# ---------------------------------------------------------------- serve.py
def bench_lines(server):
    files = list(server.log_dir.glob('studio-*.jsonl'))
    return [json.loads(line) for f in files for line in f.read_text(encoding='utf-8').splitlines()]


def test_bench_log_records_usb_sessions_only(server, page):
    for f in server.log_dir.glob('*.jsonl'):
        f.unlink()
    page.evaluate("benchLog('toast', {type: 'info', message: 'simulator line'})")
    page.wait_for_timeout(1200)
    assert bench_lines(server) == []
    # Pretend a USB session is active just long enough to log one line.
    page.evaluate("""(() => { const saved = current; current = {type: 'usb'};
        logKiss('RX', 0x25, [0xC0, 0x25, 0xC0], 'Noise floor -94 dBm'); current = saved; })()""")
    page.wait_for_timeout(1200)
    lines = bench_lines(server)
    assert len(lines) == 1, lines
    assert lines[0]['kind'] == 'kiss' and lines[0]['dir'] == 'RX' and lines[0]['op'] == 'CMD_STAT_CHTM'
    assert lines[0]['note'] == 'Noise floor -94 dBm' and lines[0]['serial'] == page.evaluate('state.device.serial')


def test_usb_radio_readbacks_are_readable_in_the_log(page):
    notes = page.evaluate("""(() => { const saved = current; current = {type: 'usb'};
        const u = a => new Uint8Array(a); handleRealRxFrame(KISS.CMD_SF, u([12])); handleRealRxFrame(KISS.CMD_CR, u([5]));
        handleRealRxFrame(KISS.CMD_FREQUENCY, u([0x36, 0x89, 0xCA, 0xC0])); handleRealRxFrame(KISS.CMD_TXPOWER, u([13]));
        current = saved; return state.kissLog.slice(0, 4).map(e => e.note); })()""")
    assert notes == ['13 dBm', '915000000 Hz', 'CR 4/5', 'SF12']


def post(body, origin=None):
    if origin is None:
        origin = BASE.rstrip('/')
    request = urllib.request.Request(BASE + 'bench/log', data=body, method='POST',
                                     headers={'Content-Type': 'application/json', 'Origin': origin})
    try:
        with urllib.request.urlopen(request, timeout=10) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def test_bench_log_refuses_other_origins_and_bad_bodies(server):
    assert post(b'[{"kind": "toast"}]', origin='https://evil.example') == 403
    assert post(b'{"kind": "toast"}') == 400
    assert post(b'not json') == 400
    assert post(b'[{"kind": "toast", "message": "ok"}]') == 204


def get(path, host=None):
    if host is None:
        host = BASE.split('/')[2]
    request = urllib.request.Request(BASE.rstrip('/') + path, headers={'Host': host})
    try:
        with urllib.request.urlopen(request, timeout=90) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


def test_server_sends_csp_and_refuses_foreign_hosts(server):
    code, headers, _ = get('/')
    assert code == 200 and "connect-src 'self' https://api.github.com" in headers['Content-Security-Policy']
    assert get('/', host='evil.example:8799')[0] == 421


@pytest.mark.parametrize('path', ['/gh/download/1.86/../../etc/passwd', '/gh/download/x/rnode_firmware_a.zip',
                                  '/gh/download/1.86/other.zip', '/serve.py'])
def test_server_only_proxies_release_zips(server, path):
    assert get(path)[0] == 404


@pytest.mark.network
def test_proxy_fetches_the_real_release_from_github(server):
    code, headers, body = get('/gh/download/1.86/' + ASSET)
    assert code == 200 and headers.get('X-RNode-Proxy') == '1'
    assert hashlib.sha256(body).hexdigest() == PIN_186
