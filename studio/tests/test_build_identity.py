"""Read-only build identification on a synthetic USB session."""
import hashlib

import pytest
from playwright.sync_api import expect
from test_gps import page, studio, usb, serve


def test_page_fingerprint_without_usb_logging(page):
    expected = hashlib.sha256(serve.PAGE.read_bytes()).hexdigest()[:12]
    expect(page.locator('#studio-html')).to_have_text(expected)
    assert page.inner_text('#studio-version') in page.title()
    assert not page.evaluate('benchEnabled')


LABEL = '6765bf1c0db19865dcabeba7f580043f4e8632e20f11e48180ae637d7833aced'
RECOVERY = '0f676a5c6f38953b2f5fd21da2138395efa75659acf84beffe66336f23e8bc94'
CANDIDATE = '9ee98534e1eb75db791674ecd4cb934311146c935d28e578d59fbe35a58ba966'
RELAY_USB = 'e0cdfcee9eb8430c80c2a41b53a6dc99a57b57b72f50f2dfc7da2e0f4358ebc6'
RELAY = '7657944e358dba6a4f593cefea297335acc12aac4d9fb451e069e66b67a79ab6'
RETRY = 'd07c5b47365d008dfade858ae7d155f0198739a04ad57773187b75aff188ef6b'
BATTERY = '23406c8defcfa062d3c29fa4a898968848481dd4d91bdfa6958244d2d984237c'
RC = '8813b6858da1f65c308ec13039183cb62eab19c023fc71120f4f9efd067d3914'
STOCK = 'f312de7d8ec431fe1b80a84067cb01932cdeeaa7cb24f69e1b499f11c0e61d12'
PILOT = '0a5e18079f5645cf49ec9ae30c1a1a1f6cb22347fa8ff9929305911eb56f1eba'
OLD = '11a605640ed5e083d595bb4f1e694db5477948e5f6e8d32d12d2833b44322cb7'


def setup_board(page, running=RC, target=None):
    usb(page)
    page.click('[data-adv-tab="overview"]')
    page.evaluate("""([running,target])=>{
        window.hashReply=(kind,hex)=>handleRealRxFrame(0x60,Uint8Array.of(kind,...hex.match(/../g).map(x=>parseInt(x,16))));
        window.running=running;
        window.stored=target;
        sent.length=0;
        current.writer.write=async bytes=>{
            sent.push(Array.from(bytes));
            if(bytes[1]!==0x60) return;
            const value=bytes[2]===2 ? window.running : window.stored;
            if(value) hashReply(bytes[2],value);
        };
    }""",[running,target or running])
    expect(page.locator('#btn-build')).to_be_visible(timeout=1200)


@pytest.mark.parametrize('image,name',[(RELAY_USB,'fixed relay · 419e1f5'),(RELAY,'fixed relay · 99115dc'),(RETRY,'Battery GPS · 1105919'),(BATTERY,'Battery GPS · 0c43424'),(RC,'82b0ce4'),(PILOT,'GPS pilot'),(OLD,'f22aba0'),
                                        (STOCK,'Stock'),('45'*32,'Unrecognized')])
def test_running_build_and_target_read_only(page, image, name):
    setup_board(page,image)
    page.click('#btn-build')
    status=page.locator('#build-result')
    expect(status).to_contain_text(name)
    expect(status).to_contain_text('Stored and running digests match')
    assert page.evaluate('sent')==[[192,96,2,192],[192,96,1,192]]
    page.evaluate('identify(456)')
    expect(status).to_be_empty()
    expect(page.locator('#build-inspect')).to_be_hidden()


def test_target_is_not_build_identity(page):
    setup_board(page,STOCK,RC)
    page.click('#btn-build')
    expect(page.locator('#build-result')).to_contain_text('Stock')
    expect(page.locator('#build-result')).to_contain_text('Stored and running digests differ')
    expect(page.locator('#build-result')).not_to_contain_text('82b0ce4')
    page.evaluate("changeSession({type:'none'})")
    expect(page.locator('#build-result')).to_be_empty()


def test_missing_and_late_hash_cannot_supply_next_read(page):
    setup_board(page)
    page.evaluate("""()=>{window.running=null;
      const nativeTimeout=window.setTimeout;
      window.setTimeout=(fn,ms,...args)=>nativeTimeout(fn,ms===4000?120:ms,...args);
    }""")
    page.click('#btn-build')
    result=page.locator('#build-result')
    expect(result).to_contain_text('unavailable')
    page.click('#btn-build')
    page.wait_for_function('!state.busy')
    assert len(page.evaluate('sent'))==1
    page.evaluate("hex=>hashReply(2,hex)",OLD)
    page.evaluate("hex=>window.running=hex",RC)
    page.click('#btn-build')
    expect(result).to_contain_text('82b0ce4')
    expect(result).not_to_contain_text('f22aba0')


def test_identity_change_during_hash_read(page):
    setup_board(page)
    page.evaluate('window.stored=null')
    page.click('#btn-build')
    page.wait_for_function('sent.length===2')
    page.evaluate("hex=>{identify(456);hashReply(1,hex)}",RC)
    page.wait_for_function('!state.busy')
    expect(page.locator('#build-result')).to_be_empty()


def test_virtual_has_no_physical_build(page):
    expect(page.locator('#build-inspect')).to_be_hidden()


def label_board(page, suffix='0A1F', serial=123, *, image=LABEL):
    setup_board(page,image)
    page.evaluate("""([suffix,serial])=>{
        const send=current.writer.write;
        window.labelReply=()=>answer([82,73,68,1,0,0,0,serial,...Array.from(suffix,c=>c.charCodeAt(0))]);
        current.writer.write=async bytes=>{
            await send(bytes);
            if(bytes[1]===0x76 && suffix) {
                answer(window.reception); // a late SKY has the same length and opcode
                labelReply();
            }
        };
    }""",[suffix,serial])


def test_label_requires_running_digest_and_bound_serial(page):
    label_board(page)
    page.click('#btn-build')
    expect(page.locator('#build-result')).to_contain_text('3c2ec00')
    expect(page.locator('#build-result')).to_contain_text('RNode 0A1F')
    assert page.evaluate('sent')==[[192,96,2,192],[192,96,1,192],[192,118,6,192]]
    for badge in ['conn-label','basic-conn-pill','basic-bt-name','bt-device-name']:
        expect(page.locator('#'+badge)).to_have_text('RNode 0A1F')
    serial=page.evaluate('verifiedUsbSerial()')
    assert serial in page.title() and 'RNode 0A1F' in page.title()
    expect(page.locator('#conn-label')).to_have_attribute('title','USB '+serial)
    switch = page.locator('#btn-toggle-sim')
    expect(switch).to_have_accessible_name(f'RNode 0A1F · USB {serial}. Switch to simulator')
    page.evaluate('identify(456)')
    expect(page.locator('#build-result')).to_be_empty()
    expect(page.locator('#conn-label')).not_to_contain_text('0A1F')
    expect(page.locator('#bt-device-name')).not_to_contain_text('0A1F')
    assert '0A1F' not in switch.get_attribute('aria-label')
    assert '0A1F' not in page.title()


@pytest.mark.parametrize('image,name',[
    (RECOVERY,'Private V4 PA R2 · Wireless recovery · app cfa96172'),
    (CANDIDATE,'Private V4 PA R2 candidate · Not approved for release · app a3aa32db')])
def test_private_build_is_read_only(page,image,name):
    label_board(page,image=image)
    page.click('#btn-build')
    result=page.locator('#build-result')
    expect(result).to_contain_text(name)
    expect(result).to_contain_text('Stored and running digests match · RNode 0A1F')
    expect(page.locator('#conn-label')).to_have_text('RNode 0A1F')
    assert page.evaluate('sent')==[[192,96,2,192],[192,96,1,192],[192,118,6,192]]
    assert page.evaluate('!selectedPlan && !selectedFile && !state.inPipeline')
    for action in ['step-flash','step-provision','step-hash','run-all-steps']:
        expect(page.locator('#btn-'+action)).to_be_disabled()
    assert not page.evaluate('state.device.radioOnline')
    # A different digest with the same visible prefix must clear the old name.
    page.evaluate("hex=>{window.stored=window.running=hex;sent.length=0}",image[:-1]+'5')
    page.click('#btn-build')
    expect(result).to_contain_text('Unrecognized build')
    expect(page.locator('#conn-label')).not_to_contain_text('0A1F')
    assert page.evaluate('sent')==[[192,96,2,192],[192,96,1,192]]


@pytest.mark.parametrize('running,target',[(LABEL,STOCK),(STOCK,LABEL),(RECOVERY,LABEL),(LABEL,RECOVERY),
                                            (CANDIDATE,RECOVERY),(RECOVERY,CANDIDATE)])
def test_no_label_command_on_mismatch(page,running,target):
    setup_board(page,running,target)
    page.click('#btn-build')
    expect(page.locator('#build-result')).to_contain_text('Stored and running digests differ')
    assert page.evaluate('sent')==[[192,96,2,192],[192,96,1,192]]


@pytest.mark.parametrize('image',[LABEL,CANDIDATE])
@pytest.mark.parametrize('label,serial',[('abc0',123),('----',123),('A01F',124)])
def test_label_rejected_or_missing(page,label,serial,image):
    label_board(page,label,serial,image=image)
    page.click('#btn-build')
    expect(page.locator('#build-result')).to_contain_text('unavailable')
    expect(page.locator('#build-result')).to_contain_text('Stored and running digests match')
    expect(page.locator('#conn-label')).to_contain_text('USB')
    assert not page.evaluate('!!state.device.nodeLabel')
    if label=='----':
        expect(page.locator('#build-result')).to_contain_text('Use Blink')


def test_label_changed_target_during_read(page):
    label_board(page,None)
    page.click('#btn-build')
    page.wait_for_function("pending?.kind==='nodeLabel'")
    page.evaluate("()=>{identify(456);answer([82,73,68,1,0,0,0,123,65,66,67,68])}")
    page.wait_for_function('!state.busy')
    expect(page.locator('#build-result')).to_be_empty()
    assert 'ABCD' not in page.title()
    assert not page.evaluate('!!state.device.nodeLabel')


def test_label_timeout_cannot_supply_position(page):
    label_board(page,None)
    page.click('#btn-build')
    expect(page.locator('#build-result')).to_contain_text('Stored and running digests match · Name unavailable')
    page.evaluate("""()=>{current.writer.write=async bytes=>{
        if(bytes[1]!==118) return;
        answer([82,73,68,1,0,0,0,123,65,66,67,68]);
        answer(bytes[2]===1?window.reply:window.reception);
    }}""")
    page.click('[data-adv-tab="gps"]')
    page.click('#gps-toggle')
    expect(page.locator('#gps-status')).to_have_text('Position fix')
    assert not page.evaluate('!!state.device.nodeLabel')
    assert 'ABCD' not in page.title()


# Synthetic digests holding both bytes that KISS escapes on the wire.
ESCAPED = 'c0db' + '5a'*28 + 'dbc0'
OTHER = 'dbdc' + 'a5'*28 + 'c0dd'


def wire_board(page, running, stored):
    """Answer hash reads with escaped serial frames through Studio's own decoder."""
    setup_board(page, running, stored)
    page.evaluate("""()=>{
        window.copied=[];
        Object.defineProperty(navigator,'clipboard',{configurable:true,value:{writeText:async t=>{copied.push(t)}}});
        window.wire=[];
        const decode=kissDecoder(handleRealRxFrame);
        window.hashReply=(kind,hex)=>{
            const frame=encodeKissFrame(0x60,[kind,...hex.match(/../g).map(x=>parseInt(x,16))]);
            wire.push(frame.length);
            decode(frame);
        };
    }""")


def no_digests(page):
    expect(page.locator('#build-digests')).to_be_hidden()
    assert page.locator('#build-running').text_content() == ''
    assert page.locator('#build-stored').text_content() == ''


@pytest.mark.parametrize('running,stored,words', [
    (RC, RC, ['82b0ce4', 'digests match']),
    (ESCAPED, ESCAPED, ['Unrecognized build · c0db5a5a5a5a', 'digests match']),
    (ESCAPED, OTHER, ['Unrecognized build', 'digests differ']),
    (STOCK, OTHER, ['Stock 1.86', 'digests differ'])])
def test_full_digests_and_explicit_copy(page, running, stored, words):
    wire_board(page, running, stored)
    no_digests(page)
    page.click('#btn-build')
    for text in words:
        expect(page.locator('#build-result')).to_contain_text(text)
    page.wait_for_function('!state.busy')
    expect(page.locator('#build-running')).to_have_text(running)
    expect(page.locator('#build-stored')).to_have_text(stored)
    expect(page.locator('#build-digests')).to_contain_text('does not show')
    expect(page.locator('#build-digests')).to_contain_text('approved')
    if running == ESCAPED:
        assert page.evaluate('wire[0]') == 36 + 4  # four data bytes really were escaped
    assert page.evaluate('copied') == []
    reads = [[192, 96, 2, 192], [192, 96, 1, 192]]
    assert page.evaluate('sent') == reads
    page.get_by_role('button', name='Copy running digest').click()
    page.get_by_role('button', name='Copy stored digest').click()
    assert page.evaluate('copied') == [running, stored]
    assert page.evaluate('sent') == reads


@pytest.mark.parametrize('end', [
    'identify(456)', "changeSession({type:'none'})", 'expectReset()', 'resetReceived()'])
def test_digests_clear_with_the_board(page, end):
    wire_board(page, ESCAPED, OTHER)
    page.click('#btn-build')
    expect(page.locator('#build-running')).to_have_text(ESCAPED)
    page.wait_for_function('!state.busy')
    page.evaluate("""end=>{
        const buttons=['build-copy-running','build-copy-stored'].map(el);
        (0,eval)(end);
        buttons.forEach(b=>b.click());
    }""", end)
    no_digests(page)
    assert page.evaluate('copied') == []


@pytest.mark.parametrize('lost,late', [('running', 2), ('stored', 1)])
def test_failed_read_leaves_no_older_pair(page, lost, late):
    wire_board(page, RC, RC)
    page.evaluate("""()=>{
      const nativeTimeout=window.setTimeout;
      window.setTimeout=(fn,ms,...args)=>nativeTimeout(fn,ms===4000?120:ms,...args);
    }""")
    page.click('#btn-build')
    expect(page.locator('#build-running')).to_have_text(RC)
    page.wait_for_function('!state.busy')
    page.evaluate('lost=>{window[lost]=null}', lost)
    page.click('#btn-build')
    expect(page.locator('#build-result')).to_contain_text('unavailable')
    no_digests(page)
    page.evaluate('([kind,hex])=>hashReply(kind,hex)', [late, OTHER])
    no_digests(page)


def test_late_reply_after_target_change_shows_nothing(page):
    wire_board(page, ESCAPED, ESCAPED)
    page.evaluate('window.stored=null')
    page.click('#btn-build')
    page.wait_for_function('sent.length===2')
    no_digests(page)
    page.evaluate('hex=>{identify(456);hashReply(1,hex)}', ESCAPED)
    page.wait_for_function('!state.busy')
    no_digests(page)
    expect(page.locator('#build-result')).to_be_empty()
