"""Exercise identity changes, confirmation and disconnects without opening a device."""
import os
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


def replace_identity(page, report=True):
    page.evaluate("""report => {
        const info = RNodeProvision.inspect(virtual.rom);
        virtual.rom.set(RNodeProvision.identity({...info, serial:info.serial + 1}));
        if (report) handleRealRxFrame(KISS.CMD_ROM_READ, virtual.rom.slice());
    }""", report)


def simulate_usb(page, blank=False):
    """Exercise the real USB write and receive paths against the virtual controller."""
    page.evaluate("""async blank => {
        if (blank) virtual=newSimulator(BOARDS[0],true);
        const tx=window.deviceTrace=[];
        changeSession({type:'usb',ready:false,port:{},writer:{
            async write(frame) {
                kissDecoder((cmd,data)=>{
                    tx.push([cmd,...data]);
                    handleVirtualRNodeCommand(cmd,Array.from(data));
                })(frame);
            }
        }});
        await pollDeviceHandshake();
        tx.length=0;
    }""", blank)


def test_reported_change_retires_radio_and_provisioning_drafts(page):
    simulate_usb(page)
    result=page.evaluate("""async () => {
        editRadio({freqHz:905000000,stAlock:10,ltAlock:13,promisc:true,implicit:true,implicitLength:13});
        setModeUI('tnc');
        el('prov-serial').value='DEADBEEF';
        el('prov-hwrev').value='09';
        el('rns-name').value='RNode Seven';
        el('rns-callsign').value='mycall';
        el('rns-id-int').value='900';
        const info=RNodeProvision.inspect(virtual.rom);
        virtual.rom.set(RNodeProvision.identity({...info,serial:info.serial+1}));
        handleRealRxFrame(KISS.CMD_ROM_READ,virtual.rom.slice());
        renderAll();
        const rejected=!current.ready && !verifiedUsbSerial() && el('btn-apply-radio').disabled &&
          el('basic-btn-apply').disabled && el('btn-save-tnc').disabled;
        await runAction(()=>pushRadioConfigToDevice(true));
        const before=deviceTrace.slice();
        await pollDeviceHandshake();
        const d=state.device;
        const restored=[d.freqHz,d.live.freqHz,d.mode,d.savedMode,d.editedRadio.size,d.stAlock,d.ltAlock,
          d.promisc,d.implicit,d.implicitLength,el('prov-serial').value,el('prov-hwrev').value,
          el('rns-name').value,el('rns-callsign').value,el('rns-id-int').value];
        deviceTrace.length=0;
        await runAction(()=>pushRadioConfigToDevice(d.mode==='tnc'));
        return {rejected,before,restored,applied:u32(Uint8Array.from(virtual.regs.get(1))),
          online:virtual.online,saved:deviceTrace.some(p=>p[0]===KISS.CMD_CONF_SAVE)};
    }""")
    assert result['rejected'] and result['before']==[]
    assert result['restored']==[915000000,915000000,'normal','normal',0,None,None,None,None,64,
                                '','01','RNode LoRa Interface','','600']
    assert result['applied']==915000000 and result['online'] and not result['saved']


@pytest.mark.parametrize('cmd',['CMD_BOARD','CMD_PLATFORM'])
def test_conflict_closes_usb_write_gate_until_handshake(page,cmd):
    simulate_usb(page)
    result=page.evaluate("""async cmd => {
        handleRealRxFrame(KISS[cmd],Uint8Array.of(1));
        await runAction(()=>sendKissCommand(KISS.CMD_RADIO_STATE,[1]));
        await runAction(()=>pushRadioConfigToDevice(true));
        const result=[current.ready,verifiedUsbSerial(),deviceTrace.length];
        await pollDeviceHandshake();
        return [...result,current.ready,!!verifiedUsbSerial()];
    }""", cmd)
    assert result==[False,None,0,True,True]


def test_conflict_during_apply_never_restarts_or_saves(page):
    simulate_usb(page)
    trace=page.evaluate("""async () => {
        const handle=handleVirtualRNodeCommand;
        handleVirtualRNodeCommand=(cmd,data)=>{
            handle(cmd,data);
            if(cmd===KISS.CMD_FREQUENCY && data.some(Boolean))
              handleRealRxFrame(KISS.CMD_BOARD,Uint8Array.of(1));
        };
        await runAction(()=>pushRadioConfigToDevice(true));
        return [current.ready,virtual.online,deviceTrace.at(-1)[0],deviceTrace.some(
          p=>p[0]===KISS.CMD_CONF_SAVE || p[0]===6 && p[1]===1)];
    }""")
    assert trace==[False,False,1,False]


def test_unpair_rechecks_usb_even_if_no_replacement_was_reported(page):
    simulate_usb(page)
    page.click('[data-adv-tab="wireless"]')
    page.click('#btn-bt-unpair')
    replace_identity(page, report=False)
    page.click('#modal-confirm')
    expect(page.locator('#toast-stack')).to_contain_text('identity changed')
    assert page.evaluate('deviceTrace.some(p=>p[0]===KISS.CMD_ROM_READ)')
    assert not page.evaluate('deviceTrace.some(p=>p[0]===KISS.CMD_BT_UNPAIR)')


@pytest.mark.parametrize('step',['flash','hash'])
def test_pipeline_rechecks_initial_blank_or_locked_usb_target(page,step):
    firmware=Path(os.environ.get('STUDIO_ZIP_186', Path.home()/'.config/rnodeconf/update/1.86/rnode_firmware_heltec32v4pa.zip'))
    if not firmware.exists():
        pytest.skip('local Heltec 1.86 release ZIP unavailable')
    simulate_usb(page,blank=step=='flash')
    page.set_input_files('#inp-fw-file',firmware)
    expect(page.locator('#pipe-status-text')).to_contain_text('release ZIP verified',timeout=30000)
    error=page.evaluate("""async step => {
        if(step==='flash') virtual=newSimulator(BOARDS[0]);
        else {
            const info=RNodeProvision.inspect(virtual.rom);
            virtual.rom.set(RNodeProvision.identity({...info,serial:info.serial+1}));
            virtual.appHash=asBytes(selectedPlan.appHash);
        }
        disconnectUsb=async()=>{throw Error('unexpected disconnect')};
        rebooted=async()=>{throw Error('unexpected restart')};
        try {await runPipeline(step,chosenBoard(),selectedPlan,115200,current,true);}
        catch (e) {return e.message;}
    }""",step)
    assert 'identity changed' in error
    assert not page.evaluate('deviceTrace.some(p=>[KISS.CMD_FW_UPD,KISS.CMD_FW_HASH].includes(p[0]))')


@pytest.mark.parametrize('phase',['after_frequency','after_online','save'])
def test_failed_apply_cannot_activate_partial_radio(page,phase):
    result=page.evaluate("""async phase => {
        virtual.online=false;
        state.device.radioOnline=false;
        editRadio({freqHz:905000000});
        const command=handleVirtualRNodeCommand,states=[];
        handleVirtualRNodeCommand=(cmd,data)=>{
            if (cmd===6 && data[0]!==255) states.push(data[0]);
            if ((phase==='after_frequency' && cmd===2) ||
                (phase==='after_online' && cmd===1 && !data.some(Boolean)) ||
                (phase==='save' && cmd===KISS.CMD_CONF_SAVE)) {
              handleRealRxFrame(KISS.CMD_ERROR,Uint8Array.of(1)); return;
            }
            command(cmd,data);
        };
        await runAction(()=>pushRadioConfigToDevice(true));
        return [virtual.online,state.device.radioOnline,states,virtual.rom[0xa7]===0x73];
    }""",phase)
    assert result==[False,False,[0] if phase=='after_frequency' else [0,1,0],False]


def test_v4_warns_before_stock_firmware_selection(page):
    page.click('[data-adv-tab="flash"]')
    expect(page.locator('#flash-hint')).to_contain_text('simulated flash')
    simulate_usb(page)
    expect(page.locator('#flash-hint')).to_contain_text('Stock firmware replaces Studio GPS')
    expect(page.locator('#flash-hint')).to_contain_text('cannot load the custom GPS')


def test_narrow_install_view_names_full_radio_and_firmware(page):
    page.set_viewport_size({'width':320,'height':568})
    page.click('[data-adv-tab="flash"]')
    label=page.locator('#sel-board option:checked').text_content()
    for selector in ['#board-summary','#image-summary']:
        expect(page.locator(selector)).to_contain_text(label)
        assert page.locator(selector).evaluate('e=>e.scrollWidth<=e.clientWidth+1')
    expect(page.locator('#image-summary')).to_contain_text('rnode_firmware_heltec32v4pa.zip')
    assert page.locator('#rns-callsign').evaluate("e=>getComputedStyle(e).textTransform")=='none'


def test_new_identity_cancels_wipe_and_drops_prior_pin(page):
    page.click('[data-adv-tab="eeprom"]')
    page.evaluate('handlePairingPin(state.device, 1234)')
    original = page.evaluate('state.device.serial')
    page.click('#btn-eeprom-wipe')
    replace_identity(page)
    assert page.evaluate('state.device.romInfo.checksumOK')
    assert page.evaluate('state.device.serial') != original
    expect(page.locator('#confirm-modal')).to_be_hidden(timeout=1500)
    expect(page.locator('#bt-pin-display')).to_have_text('------')
    assert page.evaluate('!state.device.btPairing && !state.device.pairingTimer')
    assert page.evaluate("!document.querySelector('main').inert")
    page.evaluate("el('modal-confirm').click()")
    assert not page.evaluate("state.kissLog.some(x => x.opName === 'CMD_UNLOCK_ROM')")


def test_wipe_rereads_identity_before_unlock(page):
    page.click('[data-adv-tab="eeprom"]')
    page.click('#btn-eeprom-wipe')
    replace_identity(page, report=False)  # the replacement has not sent a reply yet
    page.click('#modal-confirm')
    page.wait_for_selector('body:not([aria-busy])')
    assert not page.evaluate("state.kissLog.some(x => x.opName === 'CMD_UNLOCK_ROM')")
    expect(page.locator('#toast-stack')).to_contain_text('identity changed')
    assert page.evaluate('RNodeProvision.inspect(virtual.rom).locked')


def test_changed_target_blocks_other_destructive_confirmations(page):
    page.click('[data-adv-tab="wireless"]')
    page.click('#btn-bt-unpair')
    # Exercise the confirmation guard independently of the incoming frame handler.
    page.evaluate("state.device.serial = '00:00:00:FF'")
    page.click('#modal-confirm')
    assert not page.evaluate("state.kissLog.some(x => x.opName === 'CMD_BT_UNPAIR')")
    expect(page.locator('#toast-stack')).to_contain_text('identity changed')


def test_usb_prompts_name_the_connected_target_and_clear_on_close(page):
    page.click('[data-adv-tab="wireless"]')
    page.click('#btn-bt-unpair')
    assert 'Connected USB serial' not in page.text_content('#modal-body')
    page.click('#modal-cancel')
    serial = page.evaluate("""() => {
        current = {type:'usb', ready:true};
        return state.device.serial;
    }""")
    for button in ('btn-bt-unpair', 'btn-forget-wifi'):
        page.click('#' + button)
        body = page.text_content('#modal-body')
        assert body.startswith('Connected USB serial ' + serial + '. ') and body.count(serial) == 1
        page.click('#modal-cancel')
        assert not page.text_content('#modal-body')
    page.evaluate('state.device.romInfo.checksumOK = false')
    page.evaluate("openConfirmModal('Check board', 'Review this identity.', () => {})")
    assert page.text_content('#modal-body').startswith('Unverified USB serial ' + serial + '. ')
    page.click('#modal-cancel')
    page.evaluate("""() => {
        state.device.serial = null;
        openConfirmModal('Blank board', 'Restore <b>example</b>?', () => {});
    }""")
    assert page.text_content('#modal-body') == 'Restore <b>example</b>?'
    assert not page.locator('#modal-body b').count()


@pytest.mark.parametrize('command', ['CMD_BOARD', 'CMD_PLATFORM'])
def test_changed_hardware_report_invalidates_pending_confirmation(page, command):
    page.click('[data-adv-tab="eeprom"]')
    page.evaluate('handlePairingPin(state.device, 1234)')
    page.click('#btn-eeprom-wipe')
    page.evaluate('cmd => handleRealRxFrame(KISS[cmd], Uint8Array.of(0x01))', command)
    expect(page.locator('#confirm-modal')).to_be_hidden()
    assert page.evaluate('state.device.btPin === null && !state.device.btPairing')


def test_settings_readback_preserves_confirmation_and_pairing(page):
    page.click('[data-adv-tab="eeprom"]')
    page.evaluate('handlePairingPin(state.device, 1234)')
    page.click('#btn-eeprom-wipe')
    page.evaluate("""() => {
        virtual.rom[0xaa] ^= 1;
        handleRealRxFrame(KISS.CMD_ROM_READ, virtual.rom.slice());
    }""")
    expect(page.locator('#confirm-modal')).to_be_visible()
    expect(page.locator('#bt-pin-display')).to_have_text('001234')
    page.click('#modal-confirm')
    expect(page.locator('#toast-stack')).to_contain_text('Virtual EEPROM erased')
    assert page.evaluate('state.device.romInfo.blank && !state.device.btPairing')


@pytest.mark.parametrize('fault', [False, True])
def test_usb_stream_end_clears_prompt_and_pin_but_keeps_warning(page, fault):
    page.click('[data-adv-tab="eeprom"]')
    page.evaluate("""async fault => {
        const session = current = {
            type:'usb', ready:true,
            reader:{
                read:async () => {
                    if (fault) throw new Error('Fake device removed');
                    return {done:true};
                },
                cancel:async () => {}, releaseLock:() => {}
            },
            writer:{releaseLock:() => {}}, port:{close:async () => {}}
        };
        handlePairingPin(state.device, 1234);
        el('btn-eeprom-wipe').click();
        if (!modalConfirmCallback || !state.device.btPairing) throw new Error('Missing test setup');
        await startSerialReadLoop(session);
    }""", fault)
    assert page.evaluate("current.type === 'none' && !modalConfirmCallback && !state.device.btPin")
    expect(page.locator('#confirm-modal')).to_be_hidden()
    expect(page.locator('#bt-pin-display')).to_have_text('------')
    message = 'Fake device removed' if fault else 'The serial stream ended.'
    assert 'USB disconnected. ' + message in page.text_content('#toast-stack')


@pytest.mark.parametrize('panel', ['display', 'gps'])
@pytest.mark.parametrize('response', ['reset', 'error'])
def test_disconnect_cannot_be_cancelled_by_background_read(page, panel, response):
    simulate_usb(page)
    page.evaluate("""() => {
        window.closedPorts=0;
        current.port.close=async()=>{closedPorts++};
        current.reader={cancel:async()=>{}};
        current.writer={write:async()=>{},releaseLock:()=>{}};
    }""")
    page.click(f'[data-adv-tab="{panel}"]')
    if panel == 'gps':
        page.click('#gps-toggle')
    page.wait_for_function('cmd=>pending?.cmd===cmd && !current.cancelWrite',
                           arg=0x76 if panel == 'gps' else 0x66)
    page.evaluate("""response => {
        const session=current;
        el('btn-connect-usb').click();
        // Model startSerialReadLoop's guard on a buffered reply.
        if (current===session) {
            if (response==='reset') handleRealRxFrame(KISS.CMD_RESET,Uint8Array.of(KISS.RESET_BYTE));
            else handleRealRxFrame(KISS.CMD_ERROR,Uint8Array.of(4));
        }
    }""", response)
    page.wait_for_function('!state.busy && !pending && !screenFeed.reading && !gpsPanel.reading')
    assert page.evaluate("current.type==='none' && closedPorts===1")
    expect(page.locator('#conn-label')).to_have_text('Disconnected')
    expect(page.locator('#gps-toggle')).to_be_disabled()
    expect(page.locator('#oled-preview-frame canvas')).to_be_hidden()


def test_gps_ready_when_pairing_expires_on_quiet_usb(page):
    simulate_usb(page)
    page.click('[data-adv-tab="gps"]')
    page.clock.install()
    page.evaluate('handlePairingPin(state.device)')
    expect(page.locator('#gps-status')).to_have_text('Bluetooth pairing')
    expect(page.locator('#gps-toggle')).to_be_disabled()
    page.clock.fast_forward(36000)
    assert not page.evaluate('state.device.btPairing')
    expect(page.locator('#gps-status')).to_have_text('Ready to check GPS')
    expect(page.locator('#gps-toggle')).to_be_enabled()
    assert page.evaluate('!deviceTrace.length')


def test_idle_after_failed_poll_prompts_for_retry(page):
    simulate_usb(page)
    page.clock.install()
    page.evaluate("""() => {
        window.workingWriter=current.writer;
        current.writer={write:async()=>{}};
        el('btn-detect').click();
    }""")
    expect(page.locator('#conn-label')).to_have_text('Checking USB')
    page.clock.fast_forward(2600)
    page.wait_for_function('!state.busy && !pending')
    expect(page.locator('#conn-label')).to_have_text('Refresh USB')
    expect(page.locator('#basic-conn-pill')).to_contain_text('Refresh failed')
    expect(page.locator('#btn-detect')).to_be_enabled()
    expect(page.locator('#btn-blink')).to_be_disabled()
    page.evaluate('current.writer=workingWriter')
    page.click('#btn-detect')
    expect(page.locator('#conn-label')).to_have_text('USB ' + page.evaluate('state.device.serial'))
    expect(page.locator('#btn-blink')).to_be_enabled()


def hold_port_close(page, manual):
    simulate_usb(page)
    serial = page.evaluate("""manual => {
        const serial=verifiedUsbSerial();
        current.port={readable:{},close:()=>new Promise((resolve,reject)=>{
            window.finishClose=resolve;
            window.failClose=()=>reject(new Error('synthetic close failure'));
        })};
        current.reader={read:async()=>({done:true}),cancel:async()=>{},releaseLock:()=>{}};
        current.writer.releaseLock=()=>{};
        if (manual) el('btn-connect-usb').click();
        else current.loop=startSerialReadLoop(current);
        return serial;
    }""", manual)
    page.wait_for_function("typeof window.finishClose==='function'")
    return serial


@pytest.mark.parametrize('failure', [False, True])
def test_interactive_disconnect_shows_close_outcome(page, failure):
    hold_port_close(page, manual=True)
    expect(page.locator('#conn-label')).to_have_text('Closing USB')
    expect(page.locator('#btn-connect-usb')).to_be_disabled()
    assert page.evaluate("state.busy && current.type==='none' && !verifiedUsbSerial()")
    page.evaluate('failClose()' if failure else 'finishClose()')
    page.wait_for_function('!state.busy')
    expect(page.locator('#conn-label')).to_have_text('Close failed' if failure else 'Disconnected')
    expect(page.locator('#btn-connect-usb')).to_be_enabled()
    if failure:
        expect(page.locator('#toast-stack')).to_contain_text('synthetic close failure')


@pytest.mark.parametrize('stage', ['cancel', 'loop', 'close'])
def test_disconnect_deadline_keeps_port_reserved_until_cleanup_finishes(page, stage):
    """Studio allows 3,000 ms total for interactive teardown. A timeout does not release the port."""
    simulate_usb(page)
    page.clock.install(time='2026-12-16T05:00:00Z')
    page.clock.pause_at('2026-12-16T05:01:00Z')
    page.evaluate("""stage=>{
        window.teardown=[];
        const wait=new Promise(resolve=>window.resumeCleanup=resolve);
        current.reader={cancel:async()=>{
            teardown.push('cancel');
            if (stage==='cancel') await wait;
            else await sleep(450);
        }};
        current.loop=stage==='loop'?wait:Promise.resolve();
        current.writer.releaseLock=()=>teardown.push('release');
        window.oldPort=current.port={
            open:async()=>{teardown.push('open');throw new Error('open reached')},
            close:async()=>{teardown.push('close');if (stage==='close') await wait}
        };
        el('btn-connect-usb').click();
    }""", stage)
    page.clock.run_for(2999)
    expect(page.locator('#btn-connect-usb')).to_be_disabled()
    expect(page.locator('#conn-label')).to_have_text('Closing USB')
    page.clock.run_for(1)
    expect(page.locator('#btn-connect-usb')).to_be_enabled()
    expect(page.locator('#conn-label')).to_have_text('Close failed')
    expect(page.locator('#toast-stack')).to_contain_text('port may still be in use')
    assert page.evaluate("!state.busy && !document.body.hasAttribute('aria-busy') && !verifiedUsbSerial()")
    for path in ('attachUsb', 'isResponsiveRNode'):
        message = page.evaluate(f"{path}(oldPort).catch(e=>e.message)")
        assert 'cleanup is still pending' in message
        other = page.evaluate(f"{path}({{open(){{throw new Error('other port reached')}}}}).catch(e=>e.message)")
        assert other == 'other port reached'
    assert page.evaluate('teardown') == (['cancel', 'release', 'close'] if stage == 'close' else ['cancel'])
    page.evaluate('resumeCleanup()')
    expect(page.locator('#conn-label')).to_have_text('Disconnected')
    assert page.evaluate('attachUsb(oldPort).catch(e=>e.message)') == 'open reached'
    assert page.evaluate('teardown') == ['cancel', 'release', 'close', 'open']


@pytest.mark.parametrize('failure', [False, True])
def test_timed_out_close_cannot_overwrite_a_replacement_session(page, failure):
    page.clock.install(time='2026-12-16T05:00:00Z')
    page.clock.pause_at('2026-12-16T05:01:00Z')
    prior = hold_port_close(page, manual=True)
    page.clock.run_for(3000)
    expect(page.locator('#conn-label')).to_have_text('Close failed')
    replace_identity(page, report=False)
    simulate_usb(page)
    current = page.evaluate("""()=>{
        showToast('New board ready');
        window.replacement=current;
        return verifiedUsbSerial();
    }""")
    assert current and current != prior
    page.evaluate('failClose()' if failure else 'finishClose()')
    page.clock.run_for(50)
    assert page.evaluate('current===replacement && current.ready && !state.busy')
    expect(page.locator('#conn-label')).to_have_text('USB ' + current)
    expect(page.locator('#btn-connect-usb')).to_be_enabled()
    expect(page.locator('#previous-usb-warning')).to_be_hidden()
    expect(page.locator('#toast-stack > div')).to_have_count(1)
    expect(page.locator('#toast-stack')).to_contain_text('New board ready')


@pytest.mark.parametrize('failure', [False, True])
def test_delayed_stream_close_is_separate_from_replacement_session(page, failure):
    page.set_viewport_size({'width':320, 'height':568})
    prior = hold_port_close(page, manual=False)
    expect(page.locator('#conn-label')).to_have_text('Closing USB')
    expect(page.locator('#btn-connect-usb')).to_be_enabled()
    page.evaluate("""() => {
        const info=RNodeProvision.inspect(virtual.rom);
        virtual.rom.set(RNodeProvision.identity({...info,serial:info.serial+1}));
    }""")
    simulate_usb(page)
    current = page.evaluate("""() => {
        window.messages=[];
        benchLog=(kind,fields)=>{if (kind==='toast') messages.push(fields.message)};
        showToast('New board ready');
        return verifiedUsbSerial();
    }""")
    assert current and current != prior
    page.evaluate('failClose()' if failure else 'finishClose()')
    warning = page.locator('#previous-usb-warning')
    if failure:
        expect(warning).to_be_visible()
        expect(warning).to_contain_text('Previous USB session')
        expect(warning).to_contain_text(prior)
        assert page.evaluate('document.documentElement.scrollWidth===innerWidth')
        page.click('#dismiss-usb-warning')
    expect(warning).to_be_hidden()
    expect(page.locator('#conn-label')).to_have_text('USB ' + current)
    expect(page.locator('#toast-stack > div')).to_have_count(1)
    expect(page.locator('#toast-stack')).to_contain_text('New board ready')
    assert page.evaluate('messages') == ['New board ready']
