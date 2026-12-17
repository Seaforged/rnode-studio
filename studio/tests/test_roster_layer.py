"""Keyboard access to enrolled peers and precedence of asynchronous file selections."""
import json
import time

import pytest
from playwright.sync_api import expect

from test_map_render import centers, screen, show_map, studio


@pytest.mark.parametrize("live", [0, 1, 64])
def test_waiting_rows_remain_keyboard_readable(screen, live):
    screen.set_viewport_size({"width": 390, "height": 844})
    screen.click('[data-adv-tab="gps"]')
    screen.evaluate("""live=>{
        const peers=Array.from({length:64},(_,i)=>i.toString(16).padStart(32,'0'));
        window.fetch=async()=>({ok:true,headers:new Headers(),json:async()=>({
            enabled:true,peers,positions:peers.slice(0,live).map(peer=>({
                peer,lat:0,lon:0,fix_ms:Date.now(),age:0}))
        })});
    }""", live)
    screen.click('#map-jump')
    roster=screen.locator('#map-roster')
    rows=roster.locator('button')
    expect(rows).to_have_count(65)
    expect(roster.locator('button:enabled')).to_have_count(live)
    assert roster.evaluate('e=>e.scrollHeight>e.clientHeight')
    screen.locator('#map-plot').focus()
    screen.keyboard.press('Tab')
    expect(rows.nth(1) if live==64 else roster).to_be_focused(timeout=1000)
    screen.keyboard.press('End')
    if live==64:
        expect(rows.last).to_be_focused()
    else:
        expect(rows.last).to_be_disabled()
        deadline=time.monotonic()+3
        while not roster.evaluate("e=>e.scrollTop+e.clientHeight>=e.scrollHeight-1"):
            assert time.monotonic()<deadline, 'Cannot scroll through waiting peers'
            screen.wait_for_timeout(30)
        expect(roster).to_be_focused()
        if live:
            screen.keyboard.press('Tab')
            expect(rows.nth(1)).to_be_focused()
    expect(roster.locator('[aria-current=true]')).to_have_count(0)


@pytest.mark.parametrize('late_valid',[True,False])
def test_map_file_newer_selection_wins(screen,late_valid):
    screen.click('[data-adv-tab="gps"]')
    screen.click('#map-jump')
    screen.click('#map-setup summary')
    screen.evaluate("""()=>{
        const read=File.prototype.text;
        File.prototype.text=function(){
            if(this.name==='slow.geojson'){
                return new Promise(resolve=>{
                    window.releaseFile=async()=>{resolve(await read.call(this));};
                });
            }
            return read.call(this);
        };
    }""")
    layer=screen.locator('#map-layer')
    status=screen.locator('#map-layer-status')
    def upload(name,n):
        feature={'type':'Feature','properties':{},'geometry':{'type':'LineString','coordinates':[[0,0],[1,2]]}}
        payload={'type':'FeatureCollection','features':[feature]*n}
        layer.set_input_files(dict(name=name,mimeType='application/geo+json',buffer=json.dumps(payload).encode()))
    upload('slow.geojson',1 if late_valid else 0)
    upload('recent.geojson',2)
    expect(status).to_have_text('2 lines loaded locally.')
    screen.evaluate('()=>releaseFile()')
    assert layer.evaluate("e=>e.files[0].name")=='recent.geojson'
    assert status.text_content()=='2 lines loaded locally.'


def load_trail(page, coords):
    geometry = dict(type="LineString", coordinates=coords)
    layer = dict(type="FeatureCollection", features=[dict(type="Feature", geometry=geometry)])
    page.locator("#map-layer").set_input_files(dict(
        name="trail.geojson", mimeType="application/geo+json", buffer=json.dumps(layer).encode()))
    expect(page.locator("#map-layer-status")).to_contain_text("1 lines")


@pytest.mark.parametrize("coords", [
    [[179.89, 1], [-179.89, 1]],
    [[0, 1], [0.2, 1]] * 50000,
])
def test_trail_navigation_without_reports(screen, coords):
    show_map(screen, [], jump=True)
    screen.click("#map-setup summary")
    plot = screen.locator("#map-plot")
    def snapshot():
        return plot.evaluate("p => p.toDataURL()")
    initial = snapshot()
    load_trail(screen, coords)
    expect(screen.locator("#map-scale")).to_contain_text("Local grid", timeout=2000)
    fitted = snapshot()
    screen.click("#map-in")
    magnified = snapshot()
    assert magnified != fitted
    plot.press("ArrowUp")
    moved = snapshot()
    assert magnified != moved
    screen.wait_for_timeout(1100)
    assert snapshot() == moved
    screen.click("#map-fit")
    assert snapshot() == fitted
    screen.click("#map-toggle")
    screen.click("#map-toggle")
    assert snapshot() == initial


def test_first_and_last_peer_replace_trail_view(screen):
    show_map(screen, [], jump=True)
    screen.click("#map-setup summary")
    load_trail(screen, [[22, 1], [22.2, 1]])
    plot = screen.locator("#map-plot")
    fitted = plot.evaluate("p => p.toDataURL()")
    plot.press("ArrowRight")
    assert plot.evaluate("p => p.toDataURL()") != fitted
    screen.evaluate("window.coords=[[51, -2]]")
    live = screen.locator("#map-roster button:enabled")
    expect(live).to_have_count(1)
    assert centers(screen) == [[0, 0]]
    screen.click("#map-in")
    screen.evaluate("window.coords=[]")
    expect(live).to_have_count(0)
    assert plot.evaluate("p => p.toDataURL()") == fitted
