"""GPS distance on Studio's network map. Synthetic fixes, loopback and isolated Chrome only.

Run from the repository root with Python 3.11, pytest, Playwright and Google Chrome:
python -IB studio/tests/test_studio_distance.py
"""
import math
import random
import sys
from pathlib import Path

import pytest
from playwright.sync_api import expect

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_gps import GPS_TAB, studio, usb  # noqa: E402,F401  studio is the shared browser fixture

R = 6371008.8  # IUGG mean Earth radius in metres, as in Studio
A, B, C, D = 'a'*32, 'b'*32, 'c'*32, 'd'*32
DASH = '—'
LAYOUTS = {'desktop': (1280, 900), 'phone': (320, 568), 'tall-phone': (390, 844),
           'landscape': (844, 390), 'small-landscape': (568, 320)}

FEED = """()=>{
    const native=window.fetch;
    window.feed={peers:[],fixes:{},live:false,mode:'ok',tag:'',start:Date.now()};
    window.fetches=[];
    // The receiver drops a fix at five seconds and resends it unchanged until then.
    // A tag adds the receiver session headers that allow last-known markers.
    window.fetch=async(url,options)=>{
        fetches.push(String(url));
        if(url!=='/map/positions')return native(url,options);
        if(feed.mode==='error')throw new TypeError('Failed to fetch');
        const now=Date.now(), positions=[], headers=new Headers();
        for(const [peer,f] of Object.entries(feed.fixes)){
            if(feed.live)f.born=now;
            if(now-f.born<5000)positions.push({peer,lat:f.lat,lon:f.lon,age:now-f.born,fix_ms:f.born});
        }
        if(feed.tag){
            headers.set('X-Studio-Map-Sample-Ms',String(now));
            headers.set('X-Studio-Map-Tick-Ms',(now-feed.start)+'-'+(now-feed.start));
            headers.set('X-Studio-Map-Generation',feed.tag);
        }
        return {ok:true,headers,json:async()=>({enabled:true,peers:feed.peers,positions})};
    };
    window.place=(peer,lat,lon,age=0)=>{feed.fixes[peer]={lat,lon,born:Date.now()-age};};
}"""


def vector_distance(a, b):
    """Independent check: central angle from 3D unit vectors, atan2(|u×v|, u·v)."""
    def unit(lat, lon):
        p, l = math.radians(lat), math.radians(lon)
        return math.cos(p)*math.cos(l), math.cos(p)*math.sin(l), math.sin(p)
    u, v = unit(*a), unit(*b)
    cross = (u[1]*v[2]-u[2]*v[1], u[2]*v[0]-u[0]*v[2], u[0]*v[1]-u[1]*v[0])
    return R*math.atan2(math.hypot(*cross), sum(x*y for x, y in zip(u, v)))


@pytest.fixture
def page(studio, request):
    browser, url = studio
    width, height = LAYOUTS[getattr(request, 'param', 'desktop')]
    tab = browser.new_page(viewport={'width': width, 'height': height})
    errors, requests, console = [], [], []
    tab.on('pageerror', lambda error: errors.append(str(error)))
    tab.on('request', lambda r: requests.append(r.url))
    tab.on('console', lambda m: console.append(m.text))
    tab.route('**/*', lambda r: r.continue_() if r.request.url.startswith(url) else r.abort())
    try:
        tab.goto(url)
        expect(tab.locator('#pipe-status-text')).to_contain_text('Simulator')
        tab.click('#btn-ui-advanced')
        tab.seen = {'requests': requests, 'console': console}
        yield tab
        assert not errors
    finally:
        tab.close()


def start(page, peers, fixes, *, live=False, clock=True):
    """Open the map on a synthetic receiver feed. fixes: (peer, lat, lon, age_ms)."""
    if page.locator(GPS_TAB).get_attribute('aria-selected') != 'true':
        page.click(GPS_TAB)
    if clock and not page.evaluate('!!window.__clockInstalled'):
        page.clock.install(time='2026-01-01T10:00:00Z')
        page.clock.pause_at('2026-01-01T10:01:00Z')
        page.evaluate('window.__clockInstalled=true')
    page.evaluate(FEED)
    page.evaluate("""([peers,fixes,live])=>{
        feed.peers=peers; feed.live=live;
        for(const [peer,lat,lon,age] of fixes)place(peer,lat,lon,age);
    }""", [peers, fixes, live])
    page.evaluate("document.querySelector('#map-toggle').click()")
    expect(page.locator('#map-roster button:enabled')).to_have_count(len(fixes) + int(usb_shown(page)))


def usb_shown(page):
    return page.evaluate("document.getElementById('gps-reveal').getAttribute('aria-pressed')==='true'")


def choose(page, end, value):
    page.locator('#map-distance-' + end).select_option(value)


def state(page):
    return page.evaluate("""()=>({
        value:document.getElementById('map-distance-value').textContent,
        from:document.getElementById('map-distance-from').value,
        to:document.getElementById('map-distance-to').value,
        fromAge:document.getElementById('map-distance-from-age').textContent,
        toAge:document.getElementById('map-distance-to-age').textContent,
        status:document.getElementById('map-distance-status').textContent,
        panel:document.getElementById('map-distance').textContent})""")


# ---- Calculation -------------------------------------------------------------------

KNOWN = [
    ('one degree of latitude', (0, 0), (1, 0), R*math.pi/180),
    ('quarter of the equator', (0, 0), (0, 90), R*math.pi/2),
    ('antipodes on the equator', (0, 0), (0, 180), R*math.pi),
    ('antipodes off the equator', (10, 20), (-10, -160), R*math.pi),
    ('pole to pole', (90, 0), (-90, 0), R*math.pi),
    ('the same pole at any longitude', (90, 0), (90, 123), 0),
    ('across the north pole', (89.9, 0), (89.9, 180), R*math.radians(.2)),
    ('across the date line', (0, 179.9), (0, -179.9), R*math.radians(.2)),
    ('both signs of the date line', (12, 180), (12, -180), 0),
    ('coincident points', (51.5, -0.12), (51.5, -0.12), 0),
    ('limits of the valid range', (90, 180), (-90, -180), R*math.pi),
]


@pytest.mark.parametrize('name,a,b,expected', KNOWN, ids=[k[0] for k in KNOWN])
def test_great_circle_known_distances(page, name, a, b, expected):
    there, back = page.evaluate('([a,b])=>[gpsDistance(...a,...b),gpsDistance(...b,...a)]', [a, b])
    assert there == pytest.approx(expected, abs=1e-6)
    assert back == pytest.approx(there, abs=1e-6)


def test_published_haversine_example(page):
    """Rosetta Code's haversine task: BNA to LAX is 2887.2599506071106 km with R = 6372.8 km."""
    metres = page.evaluate('gpsDistance(36.12,-86.67,33.94,-118.40)')
    assert metres/R*6372.8 == pytest.approx(2887.2599506071106, abs=1e-6)


def test_matches_independent_vector_formula(page):
    rng = random.Random(20261217)
    pairs = []
    for _ in range(300):
        a = (math.degrees(math.asin(rng.uniform(-1, 1))), rng.uniform(-180, 180))
        pairs.append((a, (math.degrees(math.asin(rng.uniform(-1, 1))), rng.uniform(-180, 180))))
        pairs.append((a, (a[0] + rng.uniform(-1e-6, 1e-6), a[1] + rng.uniform(-1e-6, 1e-6))))
        far = (-a[0] + rng.uniform(-1e-4, 1e-4), (a[1] + 360) % 360 - 180 + rng.uniform(-1e-4, 1e-4))
        pairs.append((a, (max(-90, min(90, far[0])), max(-180, min(180, far[1])))))
    got = page.evaluate('pairs=>pairs.map(([a,b])=>gpsDistance(...a,...b))', pairs)
    for (a, b), metres in zip(pairs, got):
        assert metres == pytest.approx(vector_distance(a, b), rel=1e-9, abs=1e-6), (a, b)


@pytest.mark.parametrize('args', [
    'NaN,0,0,0', '0,NaN,0,0', '0,0,Infinity,0', '0,0,0,-Infinity', '90.0000001,0,0,0',
    '0,0,-90.0000001,0', '0,180.0000001,0,0', '0,0,0,-180.0000001', 'null,0,0,0', '"1",0,0,0',
    '0,0,0', '0,0,0,undefined', '[1],0,0,0',
])
def test_invalid_coordinates_give_no_distance(page, args):
    assert page.evaluate(f'gpsDistance({args})') is None


@pytest.mark.parametrize('metres,text', [
    (0, '0 m'), (.4, '0 m'), (.6922, '1 m'), (999.4, '999 m'), (999.5, '1.00 km'),
    (1111.9508, '1.11 km'), (9994.9, '9.99 km'), (9995, '10.0 km'), (22239.016, '22.2 km'),
    (99949, '99.9 km'), (99950, '100 km'), (2886448.43, '2,886 km'), (R*math.pi, '20,015 km'),
])
def test_distance_text_switches_from_metres_to_kilometres(page, metres, text):
    assert page.evaluate('m=>distanceText(m)', metres) == text


# ---- Control ---------------------------------------------------------------------

def test_two_peers_without_a_local_fix(page):
    start(page, [A, B, C], [(A, 0, 0, 0), (B, 0, .01, 300), (C, 0, .02, 0)])
    assert page.locator('#map-distance-from option[value^="usb:"]').count() == 0
    expect(page.locator('#map-distance h4')).to_have_text('GPS distance')
    s = state(page)
    assert (s['value'], s['from'], s['to']) == (DASH, '', '')
    choose(page, 'from', A)
    expect(page.locator(f'#map-distance-to option[value="{A}"]')).to_be_disabled()
    choose(page, 'to', B)
    expect(page.locator(f'#map-distance-from option[value="{B}"]')).to_be_disabled()
    s = state(page)
    assert s['value'] == '≈ 1.11 km'
    assert (s['fromAge'], s['toAge']) == ('0.0 s old', '0.3 s old')
    assert '°' not in s['panel'] and '0.01' not in s['panel']
    assert 'radio range' in s['panel']
    page.clock.run_for(1000)
    assert state(page)['toAge'] == '1.3 s old'
    # Between polls the ages still tick with the roster's own label.
    page.clock.run_for(500)
    roster = page.locator(f'#map-roster button[data-source="{B}"] > :nth-child(3)').text_content()
    assert (state(page)['toAge'], roster) == ('1.8 s old', '1.8 s old')


def test_positions_sampled_at_different_times_expire_independently(page):
    start(page, [A, B], [(A, 0, 0, 4500), (B, 0, .01, 100)])
    choose(page, 'from', A)
    choose(page, 'to', B)
    s = state(page)
    assert (s['value'], s['fromAge'], s['toAge']) == ('≈ 1.11 km', '4.5 s old', '0.1 s old')
    page.clock.run_for(499)
    assert state(page)['value'] == '≈ 1.11 km'
    page.clock.run_for(1)
    s = state(page)
    assert (s['value'], s['from'], s['to']) == (DASH, A, B)
    assert s['fromAge'] == 'No current fix' and s['toAge'] == '0.6 s old'
    assert 'reference' in s['status'].lower()


@pytest.mark.parametrize('loss', ['omit', 'error', 'expire'])
def test_stale_target_clears_now_and_returns_for_the_same_peer(page, loss):
    start(page, [A, B, C], [(A, 0, 0, 0), (B, 0, .01, 4200 if loss == 'expire' else 0), (C, 0, .02, 0)])
    choose(page, 'from', A)
    choose(page, 'to', B)
    assert state(page)['value'] == '≈ 1.11 km'
    if loss == 'omit':
        page.evaluate(f"delete feed.fixes['{B}']")
    if loss == 'error':
        page.evaluate("feed.mode='error'")
    page.clock.run_for(1000)
    s = state(page)
    assert (s['value'], s['from'], s['to'], s['toAge']) == (DASH, A, B, 'No current fix')
    assert 'target' in s['status'].lower()
    page.evaluate(f"feed.mode='ok'; place('{B}',0,.03)")
    page.clock.run_for(1200)
    s = state(page)
    assert (s['value'], s['from'], s['to']) == ('≈ 3.34 km', A, B)


@pytest.mark.parametrize('page', ['desktop', 'phone'], indirect=True)
def test_temporary_board_labels_follow_full_identity(page):
    twin = A[:6] + 'f'*20 + A[-6:]
    start(page, [A, twin], [(A, 0, 0, 0)], live=True)
    pane = page.locator('#map-labels')
    expect(pane).to_be_hidden()
    page.evaluate("feed.tag='1'.repeat(32)")
    page.clock.run_for(1100)
    pane.locator('summary').click()
    peer = page.locator('#map-label-peer')
    code = page.locator('#map-label-code')
    peer.select_option(twin)
    expect(page.locator('#map-label-id')).to_have_text(twin)
    for invalid in ('A1B2C', '\ufb0023'):  # A ligature can expand to FF when uppercased.
        code.fill(invalid)
        page.locator('#map-label-save').click()
        expect(page.locator('#map-label-info')).to_contain_text('four characters')
    code.fill('a1b2')
    page.evaluate('feed.peers.reverse()')
    page.clock.run_for(1100)
    assert peer.input_value() == twin and code.input_value() == 'a1b2'
    code.press('Enter')
    row = page.locator(f'#map-roster button[data-source="{twin}"]')
    expect(row).to_be_disabled()
    expect(row).to_contain_text('2 · A1B2')
    expect(page.locator(f'#map-distance-from option[value="{twin}"]')).to_contain_text('A1B2')
    peer.select_option(A)
    code.fill('A1B2')
    page.locator('#map-label-save').click()
    expect(page.locator('#map-label-info')).to_contain_text('already in use')
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    peer.select_option(twin)
    page.locator('#map-label-clear').click()
    expect(row).not_to_contain_text('A1B2')
    for action in ('feed.peers.shift()', "feed.tag='2'.repeat(32)", "feed.mode='error'"):
        page.evaluate("ids=>feed.peers=ids", [twin, A])
        page.clock.run_for(1100)
        pane.evaluate('p=>p.open=true')
        peer.select_option(twin)
        code.fill('A1B2')
        page.locator('#map-label-save').click()
        expect(row).to_contain_text('A1B2')
        page.evaluate(action)
        page.clock.run_for(1100)
        assert not peer.input_value() and not code.input_value()
        assert 'A1B2' not in page.locator('#map-view').text_content()
    expect(pane).to_be_hidden()


def test_last_known_marker_never_gives_a_distance(page):
    start(page, [A, B], [(A, 0, 0, 0), (B, 0, .01, 3000)])
    page.evaluate("feed.tag='1'.repeat(32)")
    page.clock.run_for(1000)
    page.evaluate("document.querySelector('#map-last-known').click()")
    expect(page.locator('#map-last-known')).to_be_checked()
    choose(page, 'from', A)
    choose(page, 'to', B)
    assert state(page)['value'] == '≈ 1.11 km'
    page.clock.run_for(1100)
    expect(page.locator(f'#map-roster button[data-source="{B}"][data-past]')).to_have_count(1)
    s = state(page)
    assert (s['value'], s['to'], s['toAge']) == (DASH, B, 'No current fix')
    expect(page.locator(f'#map-distance-to option[value="{B}"]')).to_be_enabled()


def test_preselect_waiting_peers_and_require_overlapping_fixes(page):
    start(page, [A, B], [])
    choose(page, 'from', A)
    choose(page, 'to', B)
    assert state(page)['value'] == DASH
    page.evaluate(f"place('{A}',0,0,3700)")
    page.clock.run_for(1200)
    assert state(page)['value'] == DASH
    page.evaluate(f"place('{B}',0,.01)")
    page.clock.run_for(1200)
    assert state(page)['value'] == DASH
    expect(page.locator(f'#map-roster button[data-source="{A}"]')).to_be_disabled()
    page.evaluate(f"place('{A}',0,0)")
    page.clock.run_for(1200)
    assert state(page)['value'] == '≈ 1.11 km'


@pytest.mark.parametrize('change', ['removed', 'replaced'])
def test_removed_or_replaced_peer_clears_only_that_end(page, change):
    start(page, [A, B, C], [(A, 0, 0, 0), (B, 0, .01, 0), (C, 0, .02, 0)])
    choose(page, 'from', A)
    choose(page, 'to', B)
    page.evaluate(f"""()=>{{
        delete feed.fixes['{B}'];
        feed.peers={[A, D, C] if change == 'replaced' else [A, C]};
        if('{change}'==='replaced')place('{D}',0,.01);
    }}""")
    page.clock.run_for(1000)
    s = state(page)
    assert (s['value'], s['from'], s['to'], s['toAge']) == (DASH, A, '', '')
    assert 'Target cleared' in s['status'] and 'bbbbbb…bbbbbb' in s['status']
    assert page.locator(f'#map-distance-to option[value="{B}"]').count() == 0
    assert page.locator('#map-distance-to').evaluate('s=>s.selectedIndex') == 0
    page.clock.run_for(2000)
    assert state(page)['to'] == ''
    choose(page, 'to', C)
    s = state(page)
    assert (s['value'], s['status'].startswith('Target cleared')) == ('≈ 2.22 km', False)


def test_reordered_roster_keeps_both_choices(page):
    start(page, [A, B, C], [(A, 0, 0, 0), (B, 0, .01, 0), (C, 0, .02, 0)])
    choose(page, 'from', B)
    choose(page, 'to', C)
    before = page.locator('#map-distance-to').evaluate('s=>s.selectedOptions[0].textContent')
    page.evaluate(f"feed.peers={[C, B, A]}")
    page.clock.run_for(1000)
    s = state(page)
    assert (s['value'], s['from'], s['to']) == ('≈ 1.11 km', B, C)
    after = page.locator('#map-distance-to').evaluate('s=>s.selectedOptions[0].textContent')
    assert before != after and 'cccccc…cccccc' in after


def usb_map(page, *peers):
    usb(page)
    page.clock.install(time='2026-01-01T10:00:00Z')
    page.clock.pause_at('2026-01-01T10:01:00Z')
    page.evaluate('window.__clockInstalled=true')
    page.evaluate("document.getElementById('gps-toggle').click()")
    expect(page.locator('#gps-reveal')).to_be_enabled()
    page.evaluate("document.getElementById('gps-reveal').click()")
    start(page, [p[0] for p in peers], list(peers))
    return page.locator('#map-distance-from option[value^="usb:"]').get_attribute('value')


def test_usb_board_as_reference(page):
    board = usb_map(page, (A, -12.3456789, 135.802468, 0))
    choose(page, 'from', board)
    choose(page, 'to', A)
    s = state(page)
    assert s['value'] == '≈ 1.09 km' and s['fromAge'].endswith(' s old')
    assert '135.' not in s['panel'] and '12.34' not in s['panel']
    page.evaluate("document.getElementById('gps-reveal').click()")
    s = state(page)
    assert (s['value'], s['from'], s['fromAge']) == (DASH, board, 'No current fix')
    page.evaluate("document.getElementById('gps-reveal').click()")
    assert state(page)['value'] == '≈ 1.09 km'
    page.evaluate("document.getElementById('gps-toggle').click()")
    s = state(page)
    assert (s['value'], s['from'], s['to'], s['fromAge']) == (DASH, board, A, 'No current fix')
    page.clock.run_for(1500)
    assert state(page)['from'] == board


@pytest.mark.parametrize('action', ['identify(456)', "changeSession({type:'none'})"])
def test_replaced_or_disconnected_usb_board_closes_map_and_forgets_choices(page, action):
    board = usb_map(page, (A, -12.3456789, 135.802468, 0), (B, 0, 0, 0))
    choose(page, 'from', board)
    choose(page, 'to', A)
    page.evaluate(action)
    expect(page.locator('#map-view')).to_be_hidden()
    s = state(page)
    assert (s['value'], s['from'], s['to'], s['fromAge'], s['toAge']) == (DASH, '', '', '', '')
    assert page.locator('#map-distance option').count() == 2


def test_hiding_the_map_forgets_both_choices(page):
    start(page, [A, B], [(A, 0, 0, 0), (B, 0, .01, 0)])
    choose(page, 'from', A)
    choose(page, 'to', B)
    page.evaluate("document.querySelector('#map-toggle').click()")
    assert page.evaluate("""()=>['from','to'].every(end=>{
        const s=document.getElementById('map-distance-'+end);
        return s.value==='' && s.options.length===1;
    })""")
    s = state(page)
    assert (s['value'], s['fromAge'], s['toAge'], s['status']) == (DASH, '', '', '')
    page.evaluate("document.querySelector('#map-toggle').click()")
    page.clock.run_for(100)
    s = state(page)
    assert (s['value'], s['from'], s['to']) == (DASH, '', '')


def test_full_synthetic_roster_is_selectable(page):
    peers = [format(i, '032x') for i in range(64)]
    start(page, peers, [(p, i // 8 / 100, i % 8 / 100, 0) for i, p in enumerate(peers)])
    expect(page.locator('#map-distance-to option')).to_have_count(65)
    choose(page, 'from', peers[0])
    choose(page, 'to', peers[63])
    assert vector_distance((0, 0), (.07, .07)) == pytest.approx(11007.75, abs=.01)
    assert state(page)['value'] == '≈ 11.0 km'


def test_distance_and_coordinates_stay_out_of_logs_storage_and_network(page):
    page.click(GPS_TAB)
    page.evaluate("""()=>{
        window.leaks=[];
        const keep=(name,fn)=>function(...args){leaks.push([name,JSON.stringify(args)]);return fn.apply(this,args);};
        for(const k of ['log','info','warn','error','debug'])console[k]=keep('console.'+k,console[k]);
        benchLog=keep('benchLog',benchLog);
        Storage.prototype.setItem=keep('storage',Storage.prototype.setItem);
        IDBObjectStore.prototype.put=keep('idb',IDBObjectStore.prototype.put);
        IDBObjectStore.prototype.add=keep('idb',IDBObjectStore.prototype.add);
        navigator.sendBeacon=keep('beacon',navigator.sendBeacon.bind(navigator));
        XMLHttpRequest.prototype.open=keep('xhr',XMLHttpRequest.prototype.open);
    }""")
    before, logged = len(page.seen['requests']), len(page.seen['console'])
    start(page, [A, B], [(A, 12.25, 3.5, 0), (B, 12.25, 3.51, 0)])
    choose(page, 'from', A)
    choose(page, 'to', B)
    assert state(page)['value'] == '≈ 1.09 km'
    page.evaluate(f"delete feed.fixes['{B}']")
    page.clock.run_for(2000)
    page.evaluate("document.querySelector('#map-toggle').click()")
    assert page.evaluate('leaks') == []
    assert set(page.evaluate('fetches')) == {'/map/positions'}
    assert page.seen['requests'][before:] == []
    text = ' '.join(page.seen['console'][logged:])
    assert [v for v in ('12.25', '3.51', '1.09', ' km', '°') if v in text] == [], text
    stored = page.evaluate('JSON.stringify({...localStorage,...sessionStorage})')
    assert [v for v in ('12.25', '3.51', '1.09') if v in stored] == [], stored


@pytest.mark.parametrize('page', list(LAYOUTS), indirect=True)
def test_keyboard_and_touch_layout_keeps_map_and_followed_marker_visible(page):
    page.click(GPS_TAB)
    page.evaluate("""()=>{
        window.pins=[];
        const ctx=document.querySelector('#map-plot').getContext('2d');
        const arc=ctx.arc.bind(ctx), clear=ctx.clearRect.bind(ctx);
        ctx.clearRect=(...a)=>{window.pins=[];clear(...a)};
        ctx.arc=(x,y,r,...a)=>{if(r===10)window.pins.push([x,y]);arc(x,y,r,...a)};
    }""")
    start(page, [A, B], [(A, 0, 0, 0), (B, 0, .01, 0)], live=True, clock=False)
    followed = page.locator(f'#map-roster button[title="{A}"]')
    followed.click()
    expect(followed).to_have_attribute('aria-current', 'true')
    reference = page.locator('#map-distance-from')
    reference.focus()
    page.keyboard.press('ArrowDown')
    expect(reference).to_have_value(A)
    page.keyboard.press('Tab')
    target = page.locator('#map-distance-to')
    expect(target).to_be_focused()
    page.keyboard.press('ArrowDown')
    expect(target).to_have_value(B)
    expect(page.locator('#map-distance-value')).to_have_text('≈ 1.11 km')
    expect(target).to_be_in_viewport()
    expect(followed).to_have_attribute('aria-current', 'true')
    geometry = page.evaluate("""()=>{
        const box=id=>document.getElementById(id).getBoundingClientRect();
        const apart=(a,b)=>a.right<=b.left||b.right<=a.left||a.bottom<=b.top||b.bottom<=a.top;
        const panel=box('map-distance'), plot=document.getElementById('map-plot');
        const hit=e=>{const b=e.getBoundingClientRect();
            return e.contains(document.elementFromPoint(b.left+b.width/2,b.top+b.height/2));};
        const ends=['map-distance-from','map-distance-to'].map(id=>document.getElementById(id));
        return {
            overflow:document.documentElement.scrollWidth>innerWidth,
            clear:['map-surface','map-tools'].every(id=>apart(panel,box(id))) &&
                apart(panel,document.querySelector('.map-sidebar').getBoundingClientRect()),
            touch:ends.every(e=>{const b=e.getBoundingClientRect();
                return b.height>=44 && b.left>=0 && b.right<=innerWidth && hit(e);}),
            centered:pins.some(([x,y])=>Math.abs(x-plot.clientWidth/2)<1 && Math.abs(y-plot.clientHeight/2)<1),
        };
    }""")
    assert geometry == {'overflow': False, 'clear': True, 'touch': True, 'centered': True}
    page.locator('#map-tools').scroll_into_view_if_needed()
    for control in ('#map-in', '#map-out', '#map-fit'):
        expect(page.locator(control)).to_be_in_viewport()


if __name__ == '__main__':
    sys.exit(pytest.main([__file__, '-q', '-rs', '-p', 'no:cacheprovider', *sys.argv[1:]]))
