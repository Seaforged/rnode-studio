"""Display memory, render geometry and session isolation. No physical serial port."""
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


ADV = '#oled-preview-frame'
BASIC = '#basic-oled-preview'


def usb_display(page, mode='ok', rotation=255, minor=86):
    page.evaluate("""([mode, rotation, minor]) => {
        const {product,model,platform,boardCode} = virtual.board;
        const rom = virtual.rom.slice();
        rom.set(RNodeProvision.identity({product,model,hwrev:1,serial:123,timestamp:1794960000}));
        rom[184] = rotation;
        window.sent=[]; window.mode=mode;
        const receive=kissDecoder(handleRealRxFrame);
        window.answer=() => {
            const pixels=new Uint8Array(1024);
            pixels.set([0x81,0xc0,0xdb]);
            pixels[511]=1; pixels[512]=0x80; pixels[1023]=1;
            const reply=modeBytes(window.mode,pixels);
            const frame=encodeKissFrame(0x66,reply);
            for (let i=0;i<frame.length;i+=3) receive(frame.slice(i,i+3));
        };
        function modeBytes(how,pixels) {
            return how==='missing'?[255]:how==='short'?pixels.slice(1):how==='long'?[...pixels,0]:pixels;
        }
        changeSession({type:'usb',ready:false,writer:{async write(bytes) {
            sent.push(Array.from(bytes));
            if (bytes[1]===0x66 && window.mode!=='wait') window.answer();
        }}});
        handleRealRxFrame(0x50,Uint8Array.of(1,minor));
        handleRealRxFrame(0x47,Uint8Array.of(boardCode));
        handleRealRxFrame(0x48,Uint8Array.of(platform));
        handleRealRxFrame(0x51,rom);
        current.ready=true;current.initialized=true;
        updateConnectionUI();renderAll();
    }""",[mode,rotation,minor])
    page.click('[data-adv-tab="display"]')


def expect_status(page, status, pane=ADV):
    expect(page.locator(pane+' .screen-status')).to_have_text(status)


def pixels(page, pane=ADV):
    return page.locator(pane+' canvas').evaluate("""canvas=>{
        const {width,height}=canvas;
        const data=canvas.getContext('2d').getImageData(0,0,width,height).data;
        const lit=[];
        for(let i=0;i<data.length;i+=4) if (data[i]>128) lit.push([i/4%width,Math.floor(i/4/width)]);
        return [width,height,lit];
    }""")


def test_simulator_and_disconnect_have_no_fake_hardware_screen(page):
    page.click('[data-adv-tab="display"]')
    expect_status(page,'Simulator')
    expect(page.locator(ADV+' canvas')).to_be_hidden()
    page.click('#btn-toggle-sim')
    expect_status(page,'Offline')
    expect(page.locator(ADV)).not_to_contain_text('915')
    expect(page.locator(ADV+' .screen-toggle')).to_be_hidden()


@pytest.mark.parametrize('rotation',[255,0,1,2,3])
def test_heltec_gfx_canvas_bit_order_and_placement(page,rotation):
    usb_display(page, rotation=rotation)
    expect_status(page,'Live')
    assert page.evaluate('sent.every(p=>p.join() === "192,102,1,192") && sent.length>0')
    width,height,lit=pixels(page)
    points={tuple(p) for p in lit}
    expected={(x,0) for x in [0,7,8,9,16,17,19,20,22,23]}|{(63,63)}
    if rotation in (255,1,3):
        assert (width,height)==(64,128)
        assert points==expected|{(0,64),(63,127)}
    else:
        assert (width,height)==(128,64)
        assert points==expected|{(66,0)}|{(x,y) for x in (0,64) for y in range(64)}
    # Only firmware output belongs on the live canvas. Pending edits do not rotate or dim it.
    page.click('[data-rot="0"]' if height==128 else '[data-rot="3"]')
    page.locator('#inp-disp-int').press('Home')
    expect(page.locator(ADV+' .screen-draft')).to_contain_text('Unsaved')
    assert pixels(page)==[width,height,lit]
    page.click('#btn-ui-basic')
    page.click('[data-basic-tab="wireless"]')
    expect_status(page,'Live',BASIC)
    assert pixels(page,BASIC)==[width,height,lit]
    assert pixels(page)[2]==[]
    assert page.evaluate("!state.kissLog.some(r=>r.opName==='CMD_DISP_READ')")


@pytest.mark.parametrize('mode',['short','long','missing','wait'])
def test_invalid_frame_or_timeout_clears_pixels_and_requires_retry(page,mode):
    usb_display(page)
    expect_status(page,'Live')
    page.evaluate("m=>window.mode=m",mode)
    expect_status(page,'No signal')
    assert pixels(page)[2]==[]
    assert page.evaluate('pending===null')
    count=page.evaluate('sent.length')
    page.evaluate("window.mode='ok';answer()")
    expect_status(page,'No signal')
    assert page.evaluate('sent.length')==count
    page.click(ADV+' .screen-toggle')
    expect_status(page,'Live')


def test_pause_background_pairing_and_disconnect_retire_images(page):
    usb_display(page)
    expect_status(page,'Live')
    page.click(ADV+' .screen-toggle')
    expect_status(page,'Paused')
    assert pixels(page)[2]==[]
    page.click(ADV+' .screen-toggle')
    expect_status(page,'Live')
    page.evaluate("Object.defineProperty(document,'hidden',{value:true,configurable:true}); document.dispatchEvent(new Event('visibilitychange'))")
    assert pixels(page)[2]==[]
    page.evaluate("delete document.hidden; document.dispatchEvent(new Event('visibilitychange'))")
    expect_status(page,'Live')
    page.evaluate('handleRealRxFrame(0x62,Uint8Array.of(0,0,0,42))')
    expect_status(page,'Private')
    assert pixels(page)[2]==[]
    page.evaluate('changeSession({type:"none"})')
    expect_status(page,'Offline')
    assert pixels(page)[2]==[]


def test_late_reply_during_navigation_is_never_drawn(page):
    usb_display(page,'wait')
    expect_status(page,'Reading')
    page.click('[data-adv-tab="wireless"]')
    page.evaluate("window.mode='ok'; answer()")
    assert pixels(page)[2]==[]
    page.click('[data-adv-tab="display"]')
    expect_status(page,'Live')
    page.evaluate("resetReceived()")
    expect_status(page,'Unavailable')
    assert pixels(page)[2]==[]


def test_screen_read_yields_single_usb_waiter_to_user(page):
    usb_display(page,'wait')
    expect_status(page,'Reading')
    page.evaluate("""()=>{window.result='';window.job=runAction(async()=>{
        await sendKissCommand(KISS.CMD_BLINK,[1]);window.result='done';
    })}""")
    assert page.evaluate("sent.map(p=>p[1])")==[102]
    page.evaluate("()=>{window.mode='ok';answer();return job}")
    assert page.evaluate('window.result')=='done'
    assert page.evaluate('sent.map(p=>p[1]).slice(0,2)')==[102,48]
    expect_status(page,'Live')


def test_old_firmware_never_receives_screen_reads(page):
    usb_display(page,minor=78)
    expect_status(page,'Unavailable')
    assert page.evaluate('sent')==[]


def test_show_screen_shortcuts_follow_identified_usb_and_focus_view(page):
    page.set_viewport_size({'width':320,'height':568})
    usb_display(page)
    expect_status(page,'Live')
    page.click('[data-adv-tab="overview"]')
    page.click('#view-screen')
    expect_status(page,'Live')
    expect(page.locator(ADV)).to_be_focused()
    page.click('#btn-ui-basic')
    page.click('#basic-view-screen')
    expect_status(page,'Live',BASIC)
    expect(page.locator(BASIC)).to_be_focused()
    assert page.locator(BASIC).bounding_box()['y'] < 300
    page.evaluate("changeSession({type:'none'})")
    expect(page.locator('#basic-view-screen')).to_be_hidden()


def test_display_save_does_not_write_unedited_sleep_timeout(page):
    page.click('[data-adv-tab="display"]')
    page.evaluate("state.kissLog=[]")
    page.locator('#inp-disp-int').press('Home')
    page.click('#btn-apply-display')
    expect(page.locator('#toast-stack')).to_contain_text('verified in EEPROM')
    assert page.evaluate("state.kissLog.filter(e=>e.dir==='TX').map(e=>e.opName).reverse()")==[
        'CMD_DISP_INT','CMD_ROM_READ']
    page.evaluate("state.kissLog=[]")
    page.click('#btn-apply-display')
    expect(page.locator('#toast-stack')).to_contain_text('No display changes')
    assert page.evaluate("state.kissLog.length")==0
    page.fill('#inp-disp-timeout','14')
    page.click('#btn-apply-display')
    assert page.evaluate("state.kissLog.filter(e=>e.dir==='TX').map(e=>e.opName).reverse()")==[
        'CMD_DISP_BLNK','CMD_ROM_READ']


def test_late_screen_does_not_cross_sessions(page):
    usb_display(page,'wait')
    expect_status(page,'Reading')
    page.evaluate("""()=>{changeSession({type:'none'});window.mode='ok';answer();}""")
    expect_status(page,'Offline')
    assert pixels(page)[2]==[]
    assert page.evaluate("!state.kissLog.some(row=>row.opName==='CMD_DISP_READ')")


def change_board(page):
    page.evaluate("""()=>{
        const {product,model}=virtual.board;
        const rom=state.device.eeprom.slice();
        rom.set(RNodeProvision.identity({product,model,hwrev:1,serial:124,timestamp:1794960001}));
        rom[178]=221;
        handleRealRxFrame(0x51,rom);
    }""")


def test_screen_read_cannot_queue_setting_on_replacement_board(page):
    usb_display(page,'wait')
    expect_status(page,'Reading')
    page.wait_for_function("() => pending?.cmd === 0x66")
    page.locator('#inp-disp-int').press('Home')
    page.click('#btn-apply-display')
    assert page.evaluate("state.busy")
    change_board(page)
    page.evaluate("window.mode='ok';answer()")
    expect(page.locator('#toast-stack')).to_contain_text('Device identity changed')
    expect(page.locator('#inp-disp-int')).to_have_value('221')
    assert not page.evaluate("sent.some(p=>p[1]===0x45)")
    assert not page.evaluate("state.busy")


def test_screen_pause_survives_identity_change(page):
    usb_display(page)
    expect_status(page,'Live')
    page.click(ADV+' .screen-toggle')
    expect_status(page,'Paused')
    change_board(page)
    expect(page.locator('#conn-label')).to_have_text('Refresh USB')
    expect_status(page,'Unavailable')
    assert page.evaluate('screenFeed.paused && !current.ready')
    usb_display(page)
    expect_status(page,'Paused')
    assert pixels(page)[2]==[]


def test_unexpected_reset_discards_drafts_before_repoll(page):
    usb_display(page)
    expect_status(page,'Live')
    page.locator('#inp-disp-int').press('Home')
    page.click('[data-adv-tab="wireless"]')
    page.click('.wifi-mode-btn[data-wifi-mode="1"]')
    page.fill('#inp-wifi-psk','synthetic-test-only')
    assert page.evaluate("!!(state.device.screenDraft.dispInt && state.device.wifiDraft)")
    page.evaluate("""async()=>{
        const {product,model,platform,boardCode}=virtual.board;
        const rom=state.device.eeprom.slice();
        rom.set(RNodeProvision.identity({product,model,hwrev:1,serial:125,timestamp:1794960002}));
        rom[178]=77;
        handleRealRxFrame(0x55,Uint8Array.of(0xf8));
        const replies={8:[0x46],0x50:[1,86],0x48:[platform],0x47:[boardCode],0x51:rom,
            6:[0],1:[54,137,202,192],2:[0,1,232,72],3:[13],4:[7],5:[5],0x21:[0,0,0,0],0x22:[0,0,0,0]};
        current.writer.write=async bytes=>handleRealRxFrame(bytes[1],new Uint8Array(replies[bytes[1]]));
        await pollDeviceHandshake();
    }""")
    expect(page.locator('#conn-label')).to_have_text('USB 00:00:00:7D')
    expect(page.locator('#inp-wifi-psk')).to_have_value('')
    expect(page.locator('#basic-wifi-psk')).to_have_value('')
    expect(page.locator('#inp-disp-int')).to_have_value('77')
    assert page.evaluate("!state.device.wifiDraft && !Object.keys(state.device.screenDraft).length")


def test_retry_before_orphan_screen_arrives(page):
    usb_display(page,'wait')
    expect_status(page,'No signal')
    page.click(ADV+' .screen-toggle')
    page.evaluate("window.mode='ok';answer()")
    assert page.evaluate('sent.length') == 1
    expect_status(page,'No signal')
    assert pixels(page)[2] == []
    page.click(ADV+' .screen-toggle')
    expect_status(page,'Live')
    assert page.evaluate('sent.length') == 2
