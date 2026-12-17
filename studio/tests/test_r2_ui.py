"""Local archive check. Synthetic browser files, no Web Serial or release requests."""
import os
from pathlib import Path

import pytest
from playwright.sync_api import expect

from test_live_ui import page, studio  # noqa: F401


SIZE = 8_904_126
DIGEST = '4307793a4e25a874e1c5284e599b0b899ac246ff47b44cb268a3bf14262f014d'


def open_review(p):
    # The independent stock panel normally requests release metadata on tab entry.
    p.route('**/*', lambda r: r.fulfill(status=200, json=[]))
    p.click('[data-adv-tab="flash"]')
    p.wait_for_function("()=>RNodeReleases.list() !== null && !releasesLoading")
    p.locator('#r2-review summary').press('Enter')
    expect(p.locator('#r2-choose')).to_be_visible()
    p.evaluate("""()=>{
        window.operations=[];
        for (const [obj,key] of [[window,'fetch'],[RNodeFlashLib.JSZip,'loadAsync'],
                                 [Storage.prototype,'setItem']]) {
            obj[key]=()=>{operations.push(key); throw new Error(key)};
        }
    }""")
    return p.locator('#r2-result')


def stock(p):
    return p.evaluate("""()=>[selectedPlan, selectedFile, loadNumber, state.inPipeline, current.type,
        el('inp-fw-file').files.length,el('fw-file-label').textContent,el('fw-hash-preview').textContent,
        el('btn-step-flash').disabled,el('btn-run-all-steps').disabled]""")


def synthetic(p, size=SIZE):
    p.evaluate("""size=>{
        const data=new DataTransfer();
        data.items.add(new File([new Uint8Array(size)],'arbitrary-local-name.zip'));
        const input=el('r2-file');
        input.files=data.files;
        input.dispatchEvent(new Event('change',{bubbles:true}));
    }""", size)
    assert p.locator('#r2-file').evaluate('i=>!i.files.length && !i.value')


def fake_digest(p, *, pause=False):
    p.evaluate("""([hex,pause])=>{
        window.calls=[];
        crypto.subtle.digest=async(algorithm,bytes)=>{
            calls.push([algorithm,bytes.byteLength]);
            if(pause)await new Promise(resolve=>window.resumeHash=resolve);
            return Uint8Array.from(hex.match(/../g),h=>parseInt(h,16)).buffer;
        };
    }""", [DIGEST,pause])


def test_check_does_not_load_a_stock_plan(page):
    result=open_review(page)
    before=stock(page)
    synthetic(page)
    expect(result).to_contain_text('ZIP mismatch')
    fake_digest(page)
    for size in (SIZE-1,SIZE+1):
        synthetic(page,size)
        expect(result).to_contain_text('Size mismatch')
    assert page.evaluate('calls') == []
    synthetic(page)
    expect(result).to_contain_text('ZIP matches 3c2ec00')
    expect(result).to_contain_text('Board eligibility and rollback remain unchecked')
    assert page.evaluate('calls') == [['SHA-256',SIZE]]
    # Optional local read of the actual review ZIP with the browser's real digest.
    if path:=os.environ.get('STUDIO_R2_REVIEW_ZIP'):
        page.evaluate('delete crypto.subtle.digest')
        with page.expect_file_chooser() as selection:
            page.locator('#r2-choose').press('Enter')
        expect(result).to_be_empty()
        selection.value.set_files(Path(path))
        expect(result).to_contain_text('ZIP matches 3c2ec00')
        assert page.locator('#r2-file').evaluate('i=>!i.files.length && !i.value')
    assert stock(page)==before
    assert page.evaluate('operations')==[]
    assert 'arbitrary-local-name' not in page.inner_text('#r2-review')


@pytest.mark.parametrize('change', ['new','hide','leave','pagehide','session','stock'])
def test_late_digest_cannot_restore_a_result(page,change):
    result=open_review(page)
    fake_digest(page,pause=True)
    synthetic(page)
    page.wait_for_function("()=>!!window.resumeHash")
    if change=='new':
        synthetic(page,1)
    elif change=='hide':
        page.locator('#r2-review summary').press('Space')
    elif change=='leave':
        page.click('[data-adv-tab="overview"]')
    elif change=='session':
        page.evaluate("changeSession({type:'none'})")
    elif change=='stock':
        page.evaluate("el('sel-board').dispatchEvent(new Event('change',{bubbles:true}))")
    else:
        page.evaluate("dispatchEvent(new PageTransitionEvent('pagehide'))")
    page.evaluate("async()=>{resumeHash();await new Promise(r=>setTimeout(r,0));}")
    if change=='new':
        expect(result).to_contain_text('Size mismatch')
    else:
        expect(result).to_be_empty()


def test_failed_reads_and_digest_fail_closed(page):
    result=open_review(page)
    fake_digest(page)
    page.evaluate("()=>{File.prototype.arrayBuffer=async()=>{throw new Error('read failure')}}")
    synthetic(page)
    expect(result).to_contain_text('Could not check')
    assert page.evaluate('calls') == []
    page.evaluate("()=>{delete File.prototype.arrayBuffer;crypto.subtle.digest=async()=>{throw new Error('hash failure')}}")
    synthetic(page)
    page.wait_for_function("()=>el('r2-result').dataset.state==='error'")
    expect(result).to_contain_text('Could not check')
    page.evaluate("Object.defineProperty(crypto,'subtle',{value:null})")
    synthetic(page)
    expect(result).to_contain_text('SHA-256 unavailable')


@pytest.mark.parametrize('width,height', [(320,568),(390,844),(844,390),(1280,760)])
def test_keyboard_file_selection_and_fit(page,width,height):
    page.set_viewport_size(dict(width=width,height=height))
    result=open_review(page)
    # Arm Chromium's file dialog interception before keyboard navigation.
    # An immediate Enter after subscribing can result in a native cancel.
    with page.expect_file_chooser() as selection:
        page.keyboard.press('Tab')
        expect(page.locator('#r2-choose')).to_be_focused()
        page.keyboard.press('Enter')
    selection.value.set_files(dict(name='short.zip',mimeType='application/zip',buffer=b'bad'))
    expect(result).to_contain_text('Size mismatch')
    assert page.locator('#r2-review').evaluate("""panel=>{
        const button=panel.querySelector('button').getBoundingClientRect();
        const stock=document.getElementById('flash-fields').getBoundingClientRect();
        return button.height>=44 && panel.scrollWidth<=panel.clientWidth+1 &&
            panel.getBoundingClientRect().bottom<=stock.top &&
            [...panel.querySelectorAll('button, summary, p, li, code')].every(node=>{
                const r=node.getBoundingClientRect();
                return r.left>=-1 && r.right<=innerWidth+1;
            });
    }""")
