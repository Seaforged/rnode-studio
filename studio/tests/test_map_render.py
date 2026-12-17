"""Offline browser checks for map coordinates and USB display visibility."""
import json

import pytest
from playwright.sync_api import expect

from test_screen import ADV, BASIC, expect_status, pixels, studio, usb_display


@pytest.fixture
def screen(studio):
    browser, url = studio
    page = browser.new_page(viewport={"width": 320, "height": 568})
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(url) else r.abort())
    try:
        page.goto(url)
        expect(page.locator("#pipe-status-text")).to_contain_text("Simulator")
        page.click("#btn-ui-advanced")
        yield page
        assert not errors
    finally:
        page.close()


def show_map(page, coordinates, *, jump=False):
    page.click('[data-adv-tab="gps"]')
    page.evaluate("""coords => {
        window.coords = coords;
        window.pins = [];
        const ctx = document.querySelector('#map-plot').getContext('2d');
        const arc = ctx.arc.bind(ctx), clear = ctx.clearRect.bind(ctx);
        // Observe marker centers without replacing the actual drawing calls.
        ctx.clearRect=(...args)=>{window.pins=[]; clear(...args)};
        ctx.arc=(x,y,r,...args)=>{if(r===10) window.pins.push([x,y]); arc(x,y,r,...args)};
        const original=window.fetch;
        window.fetch=(url,...args)=>url!='/map/positions'?original(url,...args):Promise.resolve({
            ok:true,json:async()=>{
                const peers=window.coords.map((_,i)=>String(i+1).repeat(32));
                return {enabled:true,peers,positions:window.coords.map(([lat,lon],i)=>({
                    lat,lon,peer:peers[i],age:window.fixAge ?? 1,fix_ms:Date.now()
                }))};
            }
        });
    }""", coordinates)
    page.click('#map-jump' if jump else '#map-toggle')
    expect(page.locator('#map-roster button:enabled')).to_have_count(len(coordinates))


def centers(page):
    return page.locator('#map-plot').evaluate("""p=>window.pins.map(([x,y])=>
        [x-p.clientWidth/2,y-p.clientHeight/2])""")


@pytest.mark.parametrize("width,height", [(320, 568), (1280, 900)])
def test_keyboard_focus_fits_inside_roster_when_scrolled(screen, width, height):
    screen.set_viewport_size({"width": width, "height": height})
    show_map(screen, [[i, i] for i in range(8)], jump=True)
    screen.locator('#map-plot').press('Shift')
    for peer in range(8):
        screen.keyboard.press('Tab')
        row = screen.locator('#map-roster button:enabled').nth(peer)
        expect(row).to_be_focused()
        assert row.evaluate("""button => {
            const style=getComputedStyle(button), box=button.getBoundingClientRect();
            const extra=parseFloat(style.outlineOffset)+parseFloat(style.outlineWidth);
            const list=button.parentNode, bounds=list.getBoundingClientRect();
            return style.outlineStyle!=='none' && box.left-extra>=bounds.left &&
                box.right+extra<=bounds.left+list.clientWidth+1 &&
                box.top-extra>=bounds.top-1 && box.bottom+extra<=bounds.top+list.clientHeight+1;
        }""")


@pytest.mark.parametrize("width,height", [(320,568), (386,760)])
def test_follow_keeps_marker_and_keyboard_row_visible_on_phone(screen, width, height):
    screen.set_viewport_size({"width":width, "height":height})
    show_map(screen, [[i,i] for i in range(4)], jump=True)
    screen.locator('#map-plot').focus()
    for _ in range(4):
        screen.keyboard.press('Tab')
    last = screen.locator('#map-roster button').last
    expect(last).to_be_focused()
    # A user may have scrolled the map above the viewport to read the roster.
    screen.evaluate('''()=>{
        const p=document.querySelector('#map-plot').getBoundingClientRect();
        window.scrollBy(0,p.top+p.height/2-4);
    }''')
    screen.keyboard.press('Enter')
    expect(last).to_have_attribute('aria-current','true')
    expect(last).to_be_focused()
    expect(last).to_be_in_viewport(ratio=.99)
    assert screen.locator('#map-plot').evaluate('''p=>{
        const h=document.querySelector('header.sticky'), r=p.getBoundingClientRect();
        const top=h && getComputedStyle(h).position==='sticky'?h.getBoundingClientRect().bottom:0;
        return r.top+r.height/2>=top+16;
    }''')
    # Later telemetry updates must not pull the page back to the selection.
    screen.evaluate('scrollTo(0,0)')
    screen.wait_for_timeout(1150)
    assert screen.evaluate('scrollY') == 0


@pytest.mark.parametrize('width,height', [(320,568), (726,280), (844,390), (640,320)])
def test_small_phone_map_shortcut_exposes_controls_and_entire_canvas(screen,width,height):
    screen.set_viewport_size({'width':width, 'height':height})
    show_map(screen, [[12, -33], [-12, 33]], jump=True)
    expect(screen.locator('#map-toggle')).to_be_focused()
    for selector in ('#map-toggle', '#map-tools', '#map-plot', '#map-total'):
        assert screen.locator(selector).evaluate("""e=>{
            const b=e.getBoundingClientRect();
            return b.top>=0 && b.bottom<=innerHeight &&
                e.contains(document.elementFromPoint(b.left+b.width/2,b.top+1));
        }"""), selector
    screen.click('#map-toggle')
    expect(screen.locator('#map-view')).to_be_hidden()
    assert screen.locator('#map-toggle').evaluate("""e=>{
        const b=e.getBoundingClientRect();
        return e.contains(document.elementFromPoint(b.left+2,b.top+b.height/2));
    }""")


def test_map_age_does_not_count_time_before_server_snapshot_twice(screen):
    screen.click('[data-adv-tab="gps"]')
    screen.evaluate("""()=>{
        const wall=Date.now(), start=performance.now(), peer='c'.repeat(32);
        let elapsed=0;
        Date.now=()=>wall+elapsed;
        performance.now=()=>start+elapsed;
        window.fetch=async()=>({ok:true,json:async()=>{
            // The snapshot already includes 900 ms waiting on the server.
            // The body takes another 200 ms to reach the browser.
            elapsed=1100;
            return {enabled:true,peers:[peer],positions:[
                {peer,lat:12,lon:-33,age:1900,fix_ms:wall-1000}
            ]};
        }});
    }""")
    screen.click('#map-toggle')
    assert '2.1 s old' in screen.locator('#map-roster button').last.inner_text()


def test_map_age_never_displays_expired_value_on_current_row(screen):
    # Hold both clocks just inside the cutoff, then advance them to exactly five seconds.
    screen.evaluate("""()=>{
        const t=Date.now(), tick=performance.now();
        window.fixAge=4999;
        window.delta=0;
        Date.now=()=>t+window.delta;
        performance.now=()=>tick+window.delta;
    }""")
    show_map(screen, [[12, -33]])
    row = screen.locator('#map-roster button').last
    assert '4.9 s old' in row.inner_text()
    screen.evaluate("window.delta=1; document.querySelector('#map-fit').click()")
    expect(row).to_be_disabled()
    assert '°' not in row.inner_text() and not centers(screen)


@pytest.mark.parametrize("width", [320, 390, 1280])
def test_fitted_markers_are_visible_and_zoom_reversible(screen, width):
    screen.set_viewport_size({"width": width, "height": 740})
    show_map(screen, [[1, 1], [0, 2], [1.05, 1.3]])
    screen.click('#map-in')
    screen.click('#map-fit')
    assert len(centers(screen)) == 3
    assert screen.locator("#map-plot").evaluate("""p=>{
        const box=p.getBoundingClientRect();
        const tools=document.getElementById('map-tools').getBoundingClientRect();
        const ctx=p.getContext('2d');
        return document.documentElement.scrollWidth<=innerWidth && window.pins.every(([x,y])=>{
            const left=box.left+x,top=box.top+y;
            const rgb=ctx.getImageData(Math.round(x)-6,Math.round(y),1,1).data;
            return x>=10 && x<=box.width-10 && y>=10 && y<=box.height-10 &&
                rgb[1]>160 && rgb[2]>180 &&
                (left+10<tools.left || left-10>tools.right || top+10<tools.top || top-10>tools.bottom);
        });
    }""")
    fitted=centers(screen)
    screen.click('#map-out')
    for new,old in zip(centers(screen),fitted):
        assert new == pytest.approx([value/2 for value in old])
    screen.click('#map-in')
    for new,old in zip(centers(screen),fitted):
        assert new == pytest.approx(old)


def test_group_centers_on_selected_peer_and_tracks_until_manual_pan(screen):
    show_map(screen, [[1, 1], [1.0002, 1.0004]])
    assert len(centers(screen)) == 1
    selected=screen.locator('#map-roster button').last
    selected.click()
    assert centers(screen)[0] == pytest.approx([0, 0], abs=.01)
    screen.evaluate("window.coords=[[1,1],[1.04,1.03]]")
    expect(selected).to_contain_text("1.040000")
    assert any(abs(x)<.01 and abs(y)<.01 for x,y in centers(screen))
    screen.locator("#map-plot").press("ArrowLeft")
    expect(selected).to_have_attribute("aria-current", "false")
    assert any(abs(x-50)<.01 and abs(y)<.01 for x,y in centers(screen))


def test_geojson_segment_crossing_date_line_is_continuous(screen):
    show_map(screen, [[1, 179.999], [1, -179.999]])
    screen.click('#map-setup summary')
    layer=dict(type='FeatureCollection',features=[dict(
        type='Feature', geometry=dict(type='LineString',coordinates=[[179.999, 1],[-179.999, 1]]))])
    screen.locator('#map-layer').set_input_files(
        dict(name="line.geojson",mimeType="application/json",buffer=json.dumps(layer).encode()))
    expect(screen.locator('#map-layer-status')).to_contain_text("1 lines")
    assert screen.locator('#map-plot').evaluate("""p=>{
        const ctx=p.getContext('2d');
        const bytes=ctx.getImageData(p.width/2-6,p.height/2-1,12,2).data;
        return Array.from(bytes).filter((b,i)=> i%4===0 && b>55).length>=12;
    }""")


@pytest.mark.parametrize("pane", [ADV, BASIC])
def test_shortcut_exposes_whole_portrait_after_first_reply(screen, pane):
    usb_display(screen)
    expect_status(screen,'Live')
    if pane == BASIC:
        screen.click('#btn-ui-basic')
        screen.click('#basic-view-screen')
    else:
        screen.click('[data-adv-tab="overview"]')
        screen.click('#view-screen')
    expect_status(screen,'Live',pane)
    assert screen.locator(pane+' canvas').evaluate("""c=>new Promise(resolve=>
        requestAnimationFrame(()=>requestAnimationFrame(()=>{
            const b=c.getBoundingClientRect(), h=document.querySelector('header').getBoundingClientRect();
            resolve(b.top>=h.bottom && b.bottom<=innerHeight &&
                document.elementFromPoint(b.left+1,b.top+1)===c);
        })))""")


def test_read_blocked_by_another_writer_retires_live_badge_and_pixels(screen):
    usb_display(screen)
    expect_status(screen,'Live')
    screen.evaluate("current.cancelWrite=()=>{}")
    expect_status(screen,'Waiting')
    assert pixels(screen)[2]==[]
    screen.evaluate("current.cancelWrite=null")
    expect_status(screen,'Live')
    assert pixels(screen)[2]
