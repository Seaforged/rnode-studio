"""RC7 private peer feed and map. Fake locations only."""
import json
import time
import urllib.error
import urllib.request

import pytest
from playwright.sync_api import expect
from test_gps import FIX, GPS_TAB, frozen_read, page, studio, serve

A, B = 'a'*32, 'b'*32


def snapshot(peer, lat=0, lon=0):
    now = time.time_ns()//1_000_000
    return dict(peer=peer, lat=lat, lon=lon, fix_ms=now-80, received_ms=now)


def test_restrict_private_files(tmp_path):
    (tmp_path/'roster.json').write_text(json.dumps(dict(peers=[A])))
    (tmp_path/(B+'.json')).write_text(json.dumps(snapshot(B)))
    target = tmp_path/(A+'.json')
    for bad in [dict(peer=B),dict(lat=True),dict(lon=-181),dict(lat=float('nan')),
                dict(fix_ms=0),dict(received_ms=2**63),dict(fix_ms=time.time_ns())]:
        target.write_text(json.dumps({**snapshot(A),**bad}))
        assert serve.map_snapshot(tmp_path)['positions']==[]
    target.write_text(json.dumps({**snapshot(A),'unrelated':'private-field'}))
    data=serve.map_snapshot(tmp_path)
    assert len(data['positions'])==1 and data['positions'][0]['lat']==0
    assert 'private-field' not in str(data)
    (tmp_path/'roster.json').write_text(json.dumps(dict(peers=['../x'])))
    assert serve.map_snapshot(tmp_path)['positions']==[]
    assert not serve.map_snapshot(None)['enabled']


def test_restrict_map_requests(tmp_path):
    import threading
    with serve.make_server(0, map_dir=tmp_path) as server:
        threading.Thread(target=server.serve_forever,daemon=True).start()
        try:
            url='http://127.0.0.1:%d/map/positions'%server.server_port
            for headers in ({},{'X-Studio-Map':'1','Origin':'https://other.invalid'}):
                with pytest.raises(urllib.error.HTTPError) as e:
                    urllib.request.urlopen(urllib.request.Request(url,headers=headers),timeout=3)
                assert e.value.code==403
            with urllib.request.urlopen(urllib.request.Request(url,headers={'X-Studio-Map':'1'}),timeout=3) as rsp:
                assert rsp.headers['Cache-Control']=='no-store'
                assert json.load(rsp)==dict(enabled=True,peers=[],positions=[])
        finally:
            server.shutdown()


def test_usb_mask_and_map_clear(page):
    frozen_read(page)
    page.evaluate("document.getElementById('map-toggle').click()")
    expect(page.locator('#map-roster')).not_to_contain_text('-12.345679')
    page.evaluate("document.getElementById('gps-reveal').click()")
    expect(page.locator('#map-roster')).to_contain_text('-12.345679')
    page.evaluate("document.getElementById('gps-reveal').click()")
    expect(page.locator('#map-roster')).not_to_contain_text('-12.345679')
    page.evaluate("document.getElementById('gps-reveal').click(); document.getElementById('gps-toggle').click()")
    expect(page.locator('#map-roster')).not_to_contain_text('-12.345679')
    page.evaluate("document.querySelector('[data-adv-tab=overview]').click()")
    assert page.evaluate("document.getElementById('map-plot').width===1")
    expect(page.locator('#map-roster')).to_be_empty()


def test_map_private_expiry_and_navigation(page):
    page.click(GPS_TAB)
    requests=[]
    peer1=snapshot(A, 1.5, 179.999)
    peer2=snapshot(B, 1.5, -179.999)
    def feed(route):
        requests.append(route.request.headers['x-studio-map'])
        route.fulfill(json={'enabled':True,'peers':[A,B],'positions':[
            dict(peer1,age=5),dict(peer2,age=5)]})
    page.route('**/map/positions',feed)
    assert requests==[]
    page.click('#map-toggle')
    expect(page.locator('#map-total')).to_have_text('2 current · 2 trusted peers')
    expect(page.locator('#map-status')).to_contain_text('Peers stay listed between reports')
    assert requests[0]=='1'
    expect(page.locator('#map-scale')).to_contain_text('Local grid')
    page.click('#map-in')
    page.click('#map-fit')
    page.click('#map-setup summary')
    page.locator('#map-layer').set_input_files({'name':'street.geojson','mimeType':'application/json',
        'buffer':json.dumps(dict(type='FeatureCollection',features=[dict(geometry=dict(type='LineString',
         coordinates=[[179.998,1.502],[179.999,1.501]]))])).encode()})
    expect(page.locator('#map-layer-status')).to_contain_text('1 lines')
    expect(page.locator('#map-total')).to_have_text('0 current · 2 trusted peers',timeout=11000)
    expect(page.locator('#map-roster')).not_to_contain_text('179.999')
    page.click('#map-toggle')
    expect(page.locator('#map-roster')).to_be_empty()
    expect(page.locator('#map-layer-status')).to_be_empty()
    assert not page.evaluate("JSON.stringify({...localStorage,...sessionStorage}).includes('179.999')")


def test_no_rereveal_after_inflight_response(page):
    page.click(GPS_TAB)
    page.evaluate("""()=>{
        const native=window.fetch;
        window.fetch=(url,args)=>url!='/map/positions'?native(url,args):new Promise(ok=>window.late=ok);
    }""")
    page.click('#map-toggle')
    page.click('#map-toggle')
    page.evaluate("""()=>window.late({ok:true,json:async()=>({enabled:true,peers:['a'.repeat(32)],positions:[]})})""")
    expect(page.locator('#map-roster')).to_be_empty()


def test_log_chunking_and_duplicate_receipt(studio, tmp_path):
    import threading
    with serve.make_server(0,log_dir=tmp_path) as server:
        threading.Thread(target=server.serve_forever,daemon=True).start()
        try:
            url='http://127.0.0.1:%d'%server.server_port
            tab=studio[0].new_page()
            tab.goto(url)
            requests=[]
            tab.on('request',lambda r: requests.append(r) if r.url.endswith('/bench/log') else None)
            tab.evaluate("""async()=>{
                changeSession({type:'usb',ready:false,writer:{async write(){}}});
                await flushBenchLog();
                for(let n=0;n<360;n++)benchLog('kiss',{op:'CMD_DETECT',note:'abc'.repeat(60),n});
                await flushBenchLog();
            }""")
            assert len(requests)>2 and all(len(r.post_data_buffer)<49153 for r in requests)
            last=requests[-1]
            duplicate=urllib.request.Request(url+'/bench/log',data=last.post_data_buffer,
                headers={'Origin':url,'X-Studio-Batch':last.headers['x-studio-batch']})
            with urllib.request.urlopen(duplicate,timeout=3) as rsp:
                assert rsp.status==204
            rows=[json.loads(s) for s in next(tmp_path.glob('studio-*.jsonl')).read_text().splitlines()]
            assert [r['n'] for r in rows if 'n' in r]==list(range(360))
            tab.close()
        finally:
            server.shutdown()
