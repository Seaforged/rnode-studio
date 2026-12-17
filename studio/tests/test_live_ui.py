"""Keep reported radio state separate from the form. No physical serial access."""
import sys
import threading
from decimal import Decimal, ROUND_HALF_UP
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


def text(page, element):
    return page.text_content('#' + element)


@pytest.mark.parametrize('end', ['disconnect', 'swap', 'reset'])
def test_usb_reading_ages_track_each_source_and_clear_with_identity(page, end):
    page.clock.install(time='2026-12-16T05:00:00Z')
    page.clock.pause_at('2026-12-16T05:01:00Z')
    page.evaluate("""()=>{
        changeSession({type:'usb',ready:true});
        for(const [name,bytes] of [
            ['RADIO_STATE',[1]],['STAT_BAT',[1,61]],['STAT_TEMP',[161]],
            ['STAT_RSSI',[86]],['STAT_SNR',[25]],['STAT_CHTM',[0,1,0,2,0,3,0,4,51,46,255]],
            ['STAT_RX',[0,0,0,3]],['STAT_TX',[0,0,0,1]]
        ])handleRealRxFrame(KISS['CMD_'+name],Uint8Array.from(bytes));
        renderAll();
    }""")
    page.clock.run_for(7900)
    ages=['kpi-radio-age','kpi-battery-age','kpi-signal-age','kpi-traffic-age']
    if end == 'swap':
        page.set_viewport_size({'width': 320, 'height': 568})
    for k in ages:
        badge = page.locator('#' + k)
        assert badge.is_visible() and '7s ago' in badge.inner_text()
        assert badge.evaluate('n=>n.getBoundingClientRect().right<=innerWidth')
    assert '7s ago' in text(page,'basic-batt-age') and '7s ago' in text(page,'basic-signal-age')
    page.evaluate("""()=>{
        handleRealRxFrame(KISS.CMD_STAT_BAT,Uint8Array.of(2,66));
        handleRealRxFrame(KISS.CMD_STAT_RSSI,new Uint8Array());
        handleRealRxFrame(KISS.CMD_STAT_CHTM,new Uint8Array(8));
        renderAll();
    }""")
    assert 'just now' in text(page,'basic-batt-age')
    assert '7s ago' in text(page,'basic-signal-age')
    assert '7s ago' in text(page,'kpi-battery-age')  # temperature did not refresh
    assert '7s ago' in text(page,'kpi-traffic-age')  # counters did not refresh
    page.evaluate("""end=>{
        if(end==='reset')resetReceived();
        else changeSession(end==='swap'?{type:'usb',ready:true}:{type:'none'});
        renderAll();
    }""",end)
    page.clock.run_for(1500)
    assert all(text(page,k)=='' for k in ages+['basic-batt-age','basic-signal-age'])
    assert 'Charging' not in text(page, 'kpi-temp')


@pytest.mark.parametrize('reason', ['identity', 'reset', 'expected_reset'])
def test_telemetry_does_not_survive_identity_or_reset(page, reason):
    page.evaluate("""()=>{
        const before=state.device.eeprom.slice();
        changeSession({type:'usb',ready:true,initialized:true});
        parseEepromToDevice(before);
        handleRealRxFrame(KISS.CMD_STAT_BAT, Uint8Array.of(2,61));
        handleRealRxFrame(KISS.CMD_STAT_RSSI, Uint8Array.of(86));
        handleRealRxFrame(KISS.CMD_STAT_CHTM, Uint8Array.of(0,1,0,2,0,3,0,4,51,46,39));
        renderAll();
    }""")
    assert 'Charging' in text(page,'kpi-temp')
    assert '61%' in text(page,'kpi-battery')
    assert page.evaluate('state.device.currentRssi===-106 && state.device.interference===-118')
    page.evaluate("""reason=>{
        if(reason==='identity'){
            const after=state.device.eeprom.slice();
            after[6]^=1;
            current.expectedIdentity=after.slice(0,0x9c);
            parseEepromToDevice(after);
        }else{
            if(reason==='expected_reset')expectReset();
            resetReceived();
        }
        renderAll();
    }""",reason)
    assert 'Charging' not in text(page,'kpi-temp')
    assert '61%' not in text(page,'kpi-battery')
    assert not text(page,'basic-batt-age') and not text(page,'basic-signal-age')
    assert page.evaluate("""()=>{
        const d=state.device;
        return !d.reportTimes && d.currentRssi==null && d.interference==null &&
           d.rssi==null && Object.values(state.telemetryHistory).every(s=>!s.length);
    }""")


def test_bitrate_rounding_for_all_reported_and_draft_profiles(page):
    rows = page.evaluate("""() => {
        changeSession({type:'usb', ready:true});
        const report=(cmd,data)=>handleRealRxFrame(cmd,Uint8Array.from(data));
        report(6,[1]); report(1,be32(915000000)); report(3,[14]);
        const rows=[];
        for(const option of el('inp-bw').options) {
            const bwHz=Number(option.value);
            report(2,be32(bwHz));
            for(let sf=5;sf<=12;sf++) for(let cr=5;cr<=8;cr++) {
                report(4,[sf]); report(5,[cr]);
                // Sweep the draft in reverse so using it for a live value fails.
                Object.assign(state.device,{bwHz,sf:17-sf,cr});
                renderAll();
                rows.push([bwHz,sf,cr,el('overview-bitrate').textContent,
                    el('basic-sum-bitrate').textContent,el('calc-bitrate').textContent]);
            }
        }
        return rows;
    }""")
    assert len({tuple(row[:3]) for row in rows}) == 448

    def display(bw, sf, cr, draft=False):
        bps = Decimal(bw * sf * 4) / (2**sf * cr)
        if draft and bps < 1000:
            return str(bps.quantize(Decimal('1'), rounding=ROUND_HALF_UP)) + ' bps'
        return str((bps / 1000).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)) + ' kbps'

    errors = []
    for bw, sf, cr, reported, basic, calc in rows:
        live = display(bw, sf, cr)
        draft = display(bw, 17 - sf, cr, draft=True)
        if (reported, basic, calc) != (live, draft, draft):
            errors.append(((bw, sf, cr), (reported, basic, calc), (live, draft, draft)))
    assert not errors


def test_radio_summaries_age_only_the_fields_they_display(page):
    page.clock.install(time='2026-12-16T05:00:00Z')
    page.clock.pause_at('2026-12-16T05:01:00Z')
    page.evaluate("""()=>{
        changeSession({type:'usb',ready:true});
        for (const [cmd,data] of [[6,[1]],[1,be32(915000000)],[2,be32(125000)],
                [3,[14]],[4,[8]],[5,[5]]]) handleRealRxFrame(cmd,Uint8Array.from(data));
        renderAll();
    }""")
    page.clock.run_for(7900)
    page.evaluate("""()=>{
        handleRealRxFrame(6,Uint8Array.of(1));
        handleRealRxFrame(1,Uint8Array.from(be32(915100000)));
        handleRealRxFrame(4,Uint8Array.of(9));
        handleRealRxFrame(3,new Uint8Array());
        renderAll();
    }""")
    # The header contains state, frequency and SF, but no TX, CR or bandwidth.
    assert 'just now' in text(page,'header-phy-age')
    assert 'just now' in text(page,'kpi-radio-age')
    for k in ('basic-reported-age','radio-reported-age','overview-phy-age','overview-bitrate-age'):
        assert '7s ago' in text(page,k)
    page.evaluate("""()=>{
        handleRealRxFrame(2,Uint8Array.from(be32(250000)));
        handleRealRxFrame(5,Uint8Array.of(6));
        renderAll();
    }""")
    assert 'just now' in text(page,'overview-bitrate-age')
    assert '7s ago' in text(page,'overview-phy-age')  # still waiting for TX
    page.evaluate("handleRealRxFrame(3,Uint8Array.of(14));renderAll()")
    assert 'just now' in text(page,'overview-phy-age')
    # The sample arrived at 7.9s. The one-second UI timer ticks at 68s.
    page.clock.run_for(60100)
    assert '1m ago' in text(page,'basic-reported-age')
    page.evaluate("handleRealRxFrame(6,Uint8Array.of(0));renderAll()")
    assert 'just now' in text(page,'header-phy-age')
    assert '1m ago' in text(page,'radio-reported-age')
    page.evaluate("changeSession({type:'none'})")
    assert all(not text(page,k) for k in ('basic-reported-age','radio-reported-age',
               'header-phy-age','overview-phy-age','overview-bitrate-age'))


def test_unsent_region_change_never_replaces_reported_phy(page):
    page.click('#btn-ui-basic')
    page.click('[data-region="eu868"]')
    assert '867.200 MHz' in text(page, 'basic-sum-freq')
    assert '915.000 MHz' in text(page, 'header-phy-summary')
    assert '915.000 MHz' in text(page, 'basic-reported')
    assert 'Draft' in text(page, 'basic-radio-note')
    page.click('#basic-btn-refresh')
    expect(page.locator('#toast-stack')).to_contain_text('refreshed')
    assert '867.200 MHz' in text(page, 'basic-sum-freq')
    assert '915.000 MHz' in text(page, 'header-phy-summary')
    page.click('#basic-btn-apply')
    expect(page.locator('#toast-stack')).to_contain_text('Radio online')
    expect(page.locator('#header-phy-summary')).to_contain_text('867.200 MHz')
    assert 'Draft' not in text(page, 'basic-radio-note')


def test_disconnected_controls_and_readouts_hide_simulated_state(page):
    page.click('#btn-toggle-sim')
    expect(page.locator('#conn-label')).to_have_text('Disconnected')
    for name in ('header-phy-summary','basic-reported','overview-phy','overview-bitrate'):
        assert 'MHz' not in text(page, name) and 'kbps' not in text(page, name)
    for name in ('btn-apply-radio','basic-btn-apply','btn-save-tnc','btn-set-normal',
                 'btn-detect','btn-blink','basic-btn-blink','basic-btn-refresh','btn-leave','btn-hard-reset'):
        assert page.is_disabled('#' + name), name
    assert page.locator('#chk-ia').evaluate('e => e.indeterminate')
    assert 'Offline' in text(page, 'basic-radio-note')
    page.click('#btn-toggle-sim')
    expect(page.locator('#btn-apply-radio')).to_be_enabled()
    expect(page.locator('#btn-detect')).to_be_enabled()


def test_simulated_host_boot_and_repoll_update_form_origin(page):
    page.evaluate("""async () => {
        virtual.online=false;
        for (const [cmd, value] of [[1,be32(0)],[2,be32(0)],[3,[255]],[4,[0]],[5,[5]]])
            virtual.regs.set(cmd, value);
        await pollDeviceHandshake();
    }""")
    assert page.evaluate('state.device.radioSource') == 'defaults'
    assert 'Studio defaults' in text(page, 'radio-note')
    assert 'Standby' in text(page, 'basic-reported')
    assert 'MHz' not in text(page, 'header-phy-summary')
    assert 'MHz' not in text(page, 'overview-phy')
    assert 'kbps' not in text(page, 'overview-bitrate')
    page.evaluate("""async () => {
        virtual.online=true;
        for (const [cmd,value] of [[1,be32(867200000)],[2,be32(125000)],[3,[14]],[4,[9]],[5,[5]]])
            virtual.regs.set(cmd,value);
        await pollDeviceHandshake();
    }""")
    assert page.evaluate('state.device.radioSource') == 'live'
    assert '867.200 MHz' in text(page, 'header-phy-summary')
    assert 'Studio defaults' not in text(page, 'radio-note')


def test_tnc_clear_no_longer_labels_form_as_saved(page):
    page.click('[data-adv-tab="radio"]')
    page.click('#btn-save-tnc')
    expect(page.locator('#toast-stack')).to_contain_text('startup settings verified')
    expect(page.locator('#radio-note')).to_contain_text('saved on this board')
    page.click('#btn-set-normal')
    page.click('#modal-confirm')
    expect(page.locator('#toast-stack')).to_contain_text('Host startup verified')
    assert 'saved on this board' not in text(page, 'radio-note')
    assert 'Normal' in text(page, 'kpi-mode')
    assert 'Normal' in text(page, 'radio-startup')


def test_live_reapply_of_saved_profile_keeps_startup_description(page):
    page.click('[data-adv-tab="radio"]')
    page.click('#btn-save-tnc')
    expect(page.locator('#toast-stack')).to_contain_text('startup settings verified')
    page.click('#btn-apply-radio')
    expect(page.locator('#toast-stack')).to_contain_text('Radio online. Firmware reports')
    assert 'saved on this board' in text(page, 'radio-note')
    assert 'differ' not in text(page, 'radio-note')
    assert 'forgets' not in text(page, 'toast-stack')
    assert 'TNC' in text(page, 'basic-apply-caption')
    page.click('#mode-btn-normal')
    assert 'TNC' not in text(page, 'basic-apply-caption')
    assert 'TNC' in text(page, 'radio-startup')


def test_external_report_warns_form_is_outdated_until_poll(page):
    page.evaluate("""() => {
        virtual.regs.set(4,[9]);
        handleRealRxFrame(KISS.CMD_SF, Uint8Array.of(9));
        renderAll();
    }""")
    assert 'SF9' in text(page, 'header-phy-summary')
    assert 'SF8' in text(page, 'basic-sum-profile')
    assert 'differs' in text(page, 'radio-note')
    page.click('#btn-detect')
    expect(page.locator('#toast-stack')).to_contain_text('refreshed')
    assert 'SF9' in text(page, 'basic-sum-profile')
    assert 'differs' not in text(page, 'radio-note')


def test_incomplete_usb_reports_do_not_generate_undefined_or_infinite_metrics(page):
    page.evaluate("""() => {
        changeSession({type:'usb',ready:false});
        for (const [op,v] of [[6,[1]],[1,be32(915000000)],[2,be32(125000)],[4,[8]]])
            handleRealRxFrame(op,Uint8Array.from(v));
        current.ready=true; renderAll();
    }""")
    assert 'MHz' not in text(page, 'overview-phy')
    assert 'kbps' not in text(page, 'overview-bitrate')
    page.evaluate("""() => {
        Object.assign(state.device,{sf:0,bwHz:0,txp:255});
        renderAll();
    }""")
    for name in ('calc-sens','calc-toa-64','calc-toa-255','calc-ldro','calc-bitrate','val-txp'):
        value=text(page, name)
        assert not any(piece in value for piece in ('undefined','Infinity','NaN','e+','255 dBm')), value


@pytest.mark.parametrize('reset', ['readings', 'disconnect'])
def test_telemetry_burst_batches_draws_and_cancels_pending_on_reset(page, reset):
    result = page.evaluate("""async reset => {
        const frame = () => new Promise(resolve => requestAnimationFrame(resolve));
        changeSession({type:'usb', ready:true});
        await frame();
        const draws = [];
        const update = telemetryChart.update;
        telemetryChart.update = function(mode) {
            if (mode === 'none') draws.push([...this.data.datasets[2].data]);
            return update.call(this, mode);
        };
        const channel = n => handleRealRxFrame(KISS.CMD_STAT_CHTM,
            Uint8Array.of(0,n,0,18,0,26,0,77,51,40,255));
        for (let i = 1; i <= 30; ++i) channel(i);
        const before = draws.length;
        const samples = [...state.telemetryHistory.airtime];
        await frame();
        channel(31);
        channel(32);
        await frame();
        channel(33);
        if (reset === 'readings') clearUsbReadings(state.device);
        else changeSession({type:'none', ready:false});
        const atReset = draws.length;
        await frame();
        return {before, samples, draws, atReset, history:state.telemetryHistory};
    }""", reset)
    assert result['before'] == 0
    assert result['samples'] == [n / 100 for n in range(17, 31)]
    assert result['draws'] == [result['samples'], [n / 100 for n in range(19, 33)], []]
    assert result['atReset'] == 3
    assert not any(result['history'].values())


def test_telemetry_samples_distinguish_channel_updates_from_packet_receipts(page):
    page.evaluate("""() => {
        handleRealRxFrame(KISS.CMD_STAT_CHTM,Uint8Array.of(0,32,0,18,0,26,0,77,51,40,255));
        handleRealRxFrame(KISS.CMD_STAT_RSSI,Uint8Array.of(57));
        handleRealRxFrame(KISS.CMD_STAT_SNR,Uint8Array.of(12));
    }""")
    history=page.evaluate("state.telemetryHistory")
    assert history['rssi'][-2:] == [None, -100]
    assert history['snr'][-2:] == [None, 3]
    assert history['airtime'][-2:] == [0.32, None]
    assert len({len(values) for values in history.values()}) == 1
    expect(page.locator('#kpi-channel-rssi')).to_contain_text('-106 dBm')
    expect(page.locator('#kpi-rssi')).to_have_text('-100 dBm')
