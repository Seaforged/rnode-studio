"""Exercise the real console and loopback logger with synthetic events only."""
import hashlib
import http.client
import json
import sys
import threading
import urllib.request
from pathlib import Path

import pytest
from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import serve  # noqa: E402


@pytest.fixture
def local_server(request, tmp_path):
    args = {'log_dir': tmp_path} if request.param else {}
    server = serve.make_server(0, **args)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        yield server, f'http://127.0.0.1:{server.server_port}'
    finally:
        server.shutdown()
        server.server_close()
        worker.join()


@pytest.fixture(scope='module')
def chrome():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel='chrome', headless=True)
        yield browser
        browser.close()


def post(origin, entries):
    request = urllib.request.Request(origin + '/bench/log', data=json.dumps(entries).encode(),
                                     headers={'Origin': origin, 'Content-Type': 'application/json'})
    with urllib.request.urlopen(request, timeout=5) as response:
        assert response.status == 204


@pytest.mark.parametrize('local_server', [True], indirect=True)
def test_rejected_log_posts_return_complete_response_and_write_nothing(local_server):
    server, origin = local_server
    payload = json.dumps([{'kind':'toast','message':'x' * 80000}]).encode()
    for path, source, status, body in [
        ('/bench/log', 'https://unrelated.example', 403, b'Forbidden'),
        ('/missing', origin, 404, b'Not found'),
    ]:
        client = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=3)
        try:
            client.request('POST', path, body=payload, headers={'Origin':source})
            reply = client.getresponse()
            assert (reply.status, reply.read()) == (status, body)
        finally:
            client.close()
    assert not list(server.log_dir.iterdir())


@pytest.mark.parametrize('local_server', [False], indirect=True)
def test_usb_bench_logging_requires_opt_in(chrome, local_server):
    server, origin = local_server
    # Never post to a server configured with the user's real log directory.
    assert server.log_dir is None
    page = chrome.new_page()
    requests = []
    page.on('request', lambda request: requests.append(request.url))
    page.goto(origin)
    page.evaluate("""() => {
        changeSession({type:'usb'});
        showToast('test');
        dispatchEvent(new PageTransitionEvent('pagehide', {persisted:true}));
        changeSession({type:'none'});
    }""")
    page.wait_for_timeout(800)
    page.close()
    assert origin + '/bench/log' not in requests
    # An older page can still have a queued POST when the server is restarted.
    post(origin, [{'kind': 'toast', 'message': 'stale'}])


@pytest.mark.parametrize('local_server', [True], indirect=True)
def test_private_frames_stay_out_of_usb_log(chrome, local_server, tmp_path):
    _, origin = local_server
    page = chrome.new_page()
    page.goto(origin)
    with page.expect_response(origin + '/bench/log', timeout=8000) as response:
        console = page.evaluate("""() => {
            const saved = current;
            try {
                current = {type:'usb'};
                state.kissLog = [];
                for (const op of [KISS.CMD_WIFI_SSID, KISS.CMD_WIFI_PSK, KISS.CMD_WIFI_IP,
                        KISS.CMD_WIFI_NM, KISS.CMD_CFG_READ, KISS.CMD_BT_PIN, KISS.CMD_DATA,
                        KISS.CMD_ROM_WRITE, KISS.CMD_ROM_READ, KISS.CMD_DEV_SIG]) {
                    for (const dir of ['TX','RX']) {
                        logKiss(dir, op, encodeKissFrame(op, [192,0,2,25]), 'synthetic-marker');
                    }
                }
                logKiss('RX', KISS.CMD_TXPOWER, [192,3,13,192], '13 dBm');
                return state.kissLog;
            } finally { current = saved; }
        }""")
    assert response.value.status == 204
    uploaded = response.value.request.post_data_json
    page.close()
    assert len(console) == len(uploaded) == 21
    for line in console[1:]:
        if line['opName'] in ('CMD_DATA', 'CMD_ROM_WRITE', 'CMD_ROM_READ', 'CMD_DEV_SIG'):
            assert 'DB DC 00 02 19' in line['hex']  # useful to the live inspector
        else:
            assert line['hex'] == '[redacted]' and line['note'] == 'Private payload'
    assert all(line['hex'] == '[redacted]' and line['note'] == 'Private payload'
               for line in uploaded[:-1])
    assert uploaded[-1]['hex'] == 'C0 03 0D C0' and uploaded[-1]['note'] == '13 dBm'
    # A stale browser build can still submit unredacted frames to an opted-in server.
    post(origin, [dict(line, hex='synthetic-marker', note='synthetic-marker')
                  for line in uploaded[:-1]])
    logged = next(tmp_path.glob('studio-*.jsonl')).read_text(encoding='utf-8')
    assert 'synthetic-marker' not in logged
    assert '13 dBm' in logged


@pytest.mark.parametrize('local_server', [True], indirect=True)
def test_screen_frames_never_reach_console_or_persisted_payloads(chrome, local_server, tmp_path):
    _, origin = local_server
    page = chrome.new_page()
    page.goto(origin)
    with page.expect_response(origin+'/bench/log') as response:
        assert page.evaluate("""async()=>{
            current={type:'usb'}; state.kissLog=[];
            const pixels=new Uint8Array(1024).fill(170);
            for (const cmd of [0x66,0x42,0x76]) {
                logKiss('TX',cmd,encodeKissFrame(cmd,[1]),'synthetic-marker');
                handleRealRxFrame(cmd,pixels);
            }
            await flushBenchLog();
            return state.kissLog.length===0;
        }""")
    uploaded=response.value.request.post_data_json
    page.close()
    assert len(uploaded)==6 and all(r['hex']=='[redacted]' for r in uploaded)
    post(origin,[{'kind':'kiss','op':op,'hex':'synthetic-marker','note':'synthetic-marker'}
                 for op in ('CMD_DISP_READ','CMD_FB_READ','0x66','0x42','CMD_GPS','0x76','CMD_BEACON','0x77')])
    logged=next(tmp_path.glob('studio-*.jsonl')).read_text(encoding='utf-8')
    assert 'synthetic-marker' not in logged and 'AA AA AA AA' not in logged


def paused_page(chrome, origin):
    page = chrome.new_page()
    page.goto(origin)
    # Installing the clock before navigation hides the server timing opt-in.
    page.clock.install(time='2026-01-01T00:00:00Z')
    page.clock.pause_at('2026-01-01T00:01:00Z')
    return page


@pytest.mark.parametrize('local_server', [True], indirect=True)
def test_usb_disconnect_flushes_and_separates_handshakes(chrome, local_server):
    _, origin = local_server
    page = paused_page(chrome, origin)
    sessions, tabs = set(), set()
    for number in (17, 34, 17):
        with page.expect_response(origin + '/bench/log', timeout=3000) as result:
            page.evaluate("""async number => {
                changeSession({type:'usb', port:{async close() {}},
                    reader:{async cancel() {}}, writer:{releaseLock() {}}});
                handleRealRxFrame(KISS.CMD_DETECT, Uint8Array.of(0x46));
                const rom = new Uint8Array(200);
                rom.set([0x12, 0x34, 0x56, number], 3);
                handleRealRxFrame(KISS.CMD_ROM_READ, rom);
                handleRealRxFrame(KISS.CMD_DETECT, Uint8Array.of(0x46));
                await disconnectUsb();
            }""", number)
        assert result.value.status == 204
        batch = result.value.request.post_data_json
        assert [(row['kind'], row['event']) for row in (batch[0], batch[-1])] == [
            ('session', 'open'), ('session', 'end')]
        assert batch[0]['serial'] is None
        assert batch[0]['studioHtml'] == hashlib.sha256(serve.PAGE.read_bytes()).hexdigest()[:12]
        assert all('studioHtml' not in row for row in batch[1:])
        assert batch[-1]['serial'] == f'12:34:56:{number:02X}'
        assert [row['serial'] for row in batch if row.get('op') == 'CMD_DETECT'] == [
            None, batch[-1]['serial']]
        assert all(row['transport'] == 'usb' and row['session'] == batch[0]['session']
                   and row['session'] for row in batch)
        sessions.add(batch[0]['session'])
        tabs.update(row['tab'] for row in batch)
    page.close()
    assert len(tabs) == 1 and len(sessions) == 3


@pytest.mark.parametrize('local_server', [True], indirect=True)
def test_silent_usb_detect_logs_each_timeout_before_disconnect(chrome, local_server):
    _, origin = local_server
    page = paused_page(chrome, origin)
    records = []
    url = origin + '/bench/log'
    page.on('request', lambda req: records.extend(req.post_data_json) if req.url == url else None)
    # Writes complete but the device never answers. Use the real handshake and retry loop.
    page.evaluate("""() => {
        const port = {async open() {}, async close() {},
            readable:new ReadableStream(), writable:new WritableStream()};
        runAction(() => attachUsb(port));
    }""")
    with page.expect_response(lambda r: r.url == url and r.request.post_data_json[-1].get('event') == 'end',
                              timeout=5000):
        page.clock.run_for(6600)
    assert records[0]['event'] == 'open' and records[-1]['event'] == 'end'
    assert all(row['transport'] == 'usb' and row['session'] == records[0]['session']
               and row['serial'] is None for row in records)
    probes = [row for row in records if row['kind'] in ('kiss', 'timeout')]
    assert [(row['kind'], row.get('dir'), row['op']) for row in probes] == [
        ('kiss', 'TX', 'CMD_DETECT'), ('timeout', None, 'CMD_DETECT')] * 5
    for row in probes[1::2]:
        assert row['timeoutMs'] == 1300
        assert set(row) == {'kind', 'op', 'timeoutMs', 't', 'tab', 'session', 'transport', 'serial', 'fw'}
    message = page.locator('#toast-stack').inner_text()
    assert message.startswith('No valid CMD_DETECT response')
    assert 'Bluetooth' in message and 'TCP' in message and 'reconnect USB' in message
    page.close()


@pytest.mark.parametrize('local_server', [True], indirect=True)
def test_pagehide_flushes_without_splitting_a_suspended_usb_session(chrome, local_server):
    _, origin = local_server
    page = paused_page(chrome, origin)
    with page.expect_response(origin + '/bench/log', timeout=3000) as result:
        page.evaluate("""() => {
            changeSession({type:'usb'});
            showToast('before suspension');
            dispatchEvent(new PageTransitionEvent('pagehide', {persisted:true}));
        }""")
    first = result.value.request.post_data_json
    assert first[-1]['message'] == 'before suspension'
    with page.expect_response(origin + '/bench/log', timeout=3000) as result:
        page.evaluate("""() => {
            showToast('after suspension');
            changeSession({type:'none'});
        }""")
    last = result.value.request.post_data_json
    assert last[0]['message'] == 'after suspension'
    assert {row['session'] for row in first + last} == {first[0]['session']}
    assert [row['event'] for row in first + last if row['kind'] == 'session'] == ['open', 'end']
    page.close()


@pytest.mark.parametrize('local_server', [True], indirect=True)
@pytest.mark.parametrize('failure', ['http', 'network'])
def test_bench_upload_failure_warns_once_without_logging_the_warning(chrome, local_server, failure):
    _, origin = local_server
    page = chrome.new_page()
    page.goto(origin)
    batches = []

    def fail(route):
        batches.append(route.request.post_data_json)
        if failure == 'http':
            route.fulfill(status=503)
        else:
            route.abort()

    page.route(origin + '/bench/log', fail)
    page.evaluate("changeSession({type:'usb'})")
    warning = page.locator('#toast-stack > div').filter(has_text='USB bench log')
    expect(warning).to_have_count(1, timeout=3000)
    with page.expect_request(origin + '/bench/log', timeout=3000):
        page.evaluate("benchLog('status', {text:'second attempt'})")
    page.wait_for_timeout(750)  # allow an accidental recursive upload to fire
    expect(warning).to_have_count(1)
    assert len(batches) == 2
    assert all(row['kind'] != 'toast' for batch in batches for row in batch)
    page.close()
