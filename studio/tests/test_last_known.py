"""Offline checks for optional, per-receiver last-known peer markers."""
import json
import time

import pytest

from test_map_render import screen, studio
from test_gps import serve

A, B = 'a'*32, 'b'*32
TAG = 'X-Studio-Map-Generation'


def test_generation_requires_verified_roster(tmp_path, monkeypatch):
    roster = tmp_path/'roster.json'

    def generation(session):
        roster.write_text(json.dumps({'peers': [A], 'session': session}))
        headers = {}
        data = serve.map_snapshot(tmp_path, timing_headers=headers)
        assert 'session' not in data
        return headers.get(TAG)

    token = '3'*32
    first = generation(token)
    assert first and first != token and first == generation(token)
    assert generation('4'*32) != first
    assert generation('invalid') is None
    read = serve.read_private

    def changed(path, limit):
        if path != roster:
            roster.write_text(json.dumps({'peers': [A], 'session': '4'*32}))
        return read(path, limit)

    monkeypatch.setattr(serve, 'read_private', changed)
    assert generation(token) is None


def begin(p, *, tagged=True, opt_in=True):
    p.click('[data-adv-tab="gps"]')
    p.clock.install(time='2026-01-01T10:00:00Z')
    p.clock.pause_at('2026-01-01T10:01:00Z')
    p.evaluate("""tagged=>{
        const native=window.fetch, start=Date.now();
        window.testTag=tagged?'1'.repeat(32):'';
        window.mode='normal';
        window.newFix=0;
        window.labels=[];
        const c=document.querySelector('#map-plot').getContext('2d');
        const text=c.fillText.bind(c), clear=c.clearRect.bind(c);
        c.fillText=(s,...args)=>{labels.push(s);text(s,...args)};
        c.clearRect=(...args)=>{labels=[];clear(...args)};
        window.fetch=async(url,...args)=>{
            if(url!=='/map/positions')return native(url,...args);
            if(mode==='failure')throw new TypeError('offline');
            const peer='a'.repeat(32), other='b'.repeat(32), age=Date.now()-start-newFix;
            const headers=new Headers({
                'X-Studio-Map-Sample-Ms':String(Date.now()+(window.serverStep||0)),
                'X-Studio-Map-Tick-Ms':(Date.now()-start)+'-'+(Date.now()-start)
            });
            if(testTag)headers.set('X-Studio-Map-Generation',testTag);
            const peers=mode==='remove'?[other]:[peer,other],positions=[];
            if(mode==='normal' && age<5000)positions.push({peer,lat:newFix?22:12,lon:3,fix_ms:start+newFix,age});
            if(mode==='mixed')positions.push({peer:other,lat:12,lon:3,fix_ms:Date.now(),age:0});
            if(mode==='invalid')positions.push({peer,lat:99,lon:3,fix_ms:Date.now(),age:0});
            if(window.delay)await new Promise(resolve=>setTimeout(resolve,window.delay));
            return {ok:true,headers,json:async()=>({enabled:true,peers,positions})};
        };
        document.querySelector('#map-toggle').click();
    }""", tagged)
    p.clock.run_for(1)
    assert '1 current' in p.inner_text('#map-total')
    if opt_in:
        p.evaluate("document.querySelector('#map-last-known').click()")
        assert p.is_checked('#map-last-known')
    return p.locator('[data-source="'+A+'"]')


def test_five_seconds_stays_strict_and_90_seconds_is_absolute(screen):
    row = begin(screen)
    row.evaluate('b=>b.click()')
    screen.clock.run_for(4998)
    assert row.is_enabled() and 'Last known' not in row.inner_text()
    screen.clock.run_for(1)
    assert row.is_disabled() and row.get_attribute('aria-current')=='false'
    assert 'Last known' in row.inner_text() and '12.000000' in row.inner_text()
    assert '0 current' in screen.inner_text('#map-total') and '1 last known' in screen.inner_text('#map-total')
    assert any('Last known' in s for s in screen.evaluate('labels'))
    screen.clock.run_for(55999)
    assert '12.000000' in row.inner_text() and '60 s' in row.inner_text()
    screen.clock.run_for(29000)
    assert '12.000000' in row.inner_text()
    screen.clock.run_for(1)
    assert '12.000000' not in row.inner_text()
    assert 'last known' not in screen.inner_text('#map-total')
    assert not any('Last known' in s for s in screen.evaluate('labels'))


@pytest.mark.parametrize('tagged',[False,True])
def test_opt_in_requires_current_receiver(screen,tagged):
    row=begin(screen,tagged=tagged,opt_in=False)
    assert screen.is_enabled('#map-last-known')==tagged
    screen.clock.run_for(6000)
    assert '12.000000' not in row.inner_text()
    assert not screen.is_checked('#map-last-known')
    if tagged:
        screen.evaluate("document.querySelector('#map-last-known').click()")
        assert '12.000000' not in row.inner_text()


@pytest.mark.parametrize('change',["mode='failure'", "mode='remove'", "mode='invalid'",
                                    "testTag='2'.repeat(32)", "testTag=''"])
def test_withdraw_history_on_receiver_change(screen,change):
    row=begin(screen)
    screen.clock.run_for(5100)
    assert 'Last known' in row.inner_text()
    screen.evaluate(change)
    screen.clock.run_for(1000)
    assert '12.000000' not in screen.inner_text('#map-roster')
    assert 'last known' not in screen.inner_text('#map-total')
    screen.evaluate("mode='normal'")
    screen.clock.run_for(1200)
    assert '12.000000' not in screen.inner_text('#map-roster')


def test_missed_fresh_sample_cannot_become_history(screen):
    row=begin(screen)
    screen.evaluate("mode='omit'")
    screen.clock.run_for(1200)
    assert row.is_disabled() and '12.000000' not in row.inner_text()
    screen.clock.run_for(5000)
    assert '12.000000' not in row.inner_text()


def test_withdrawal_sampled_before_expiry_arrives_late(screen):
    row=begin(screen)
    screen.clock.run_for(3500)
    screen.evaluate("mode='omit';window.delay=1300")
    screen.clock.run_for(1800)
    assert '12.000000' not in row.inner_text()


def test_slow_reply_that_still_lists_the_fix_is_not_a_withdrawal(screen):
    row=begin(screen)
    screen.clock.run_for(3500)
    # Sampled at four seconds with the fix still listed, delivered after it expires here.
    screen.evaluate("window.delay=1300")
    screen.clock.run_for(1800)
    assert row.is_disabled() and 'Last known' in row.inner_text() and '12.000000' in row.inner_text()
    assert '0 current' in screen.inner_text('#map-total') and '1 last known' in screen.inner_text('#map-total')
    screen.clock.run_for(84000)
    assert 'Last known' in row.inner_text()
    screen.clock.run_for(2000)
    assert '12.000000' not in row.inner_text()


def test_last_known_includes_receiver_clock_jump(screen):
    row=begin(screen)
    screen.clock.run_for(5010)
    assert 'Last known' in row.inner_text()
    screen.evaluate("window.serverStep=80000")
    screen.clock.run_for(1000)
    assert '86 s' in row.inner_text()
    screen.evaluate("window.serverStep=0")
    screen.clock.run_for(4000)
    assert '12.000000' not in row.inner_text()


def test_mixed_cluster_refresh_and_clear(screen):
    row=begin(screen)
    screen.clock.run_for(5010)
    screen.evaluate("mode='mixed'")
    screen.clock.run_for(1000)
    assert '1 current' in screen.inner_text('#map-total') and '1 last known' in screen.inner_text('#map-total')
    assert 'Last known' in row.inner_text()
    assert any('last known' in s for s in screen.evaluate('labels'))
    screen.evaluate("mode='normal';newFix=6000")
    screen.clock.run_for(1000)
    assert row.is_enabled() and '22.000000' in row.inner_text() and 'Last known' not in row.inner_text()
    screen.clock.run_for(5100)
    assert '22.000000' in row.inner_text()
    screen.evaluate("document.querySelector('#map-last-known').click()")
    assert '22.000000' not in row.inner_text()
    screen.evaluate("document.querySelector('#map-last-known').click();document.querySelector('#map-toggle').click()")
    assert not screen.is_checked('#map-last-known')
    assert screen.inner_text('#map-roster')==''
    assert screen.evaluate("document.querySelector('#map-plot').width")==1


def test_two_history_rows_fit_portrait_and_scroll_by_keyboard(screen):
    screen.set_viewport_size({'width':390,'height':844})
    begin(screen)
    screen.evaluate("""()=>{
        const fetch=window.fetch;
        window.fetch=async(...args)=>{
            const response=await fetch(...args), json=response.json;
            response.json=async()=>{
                const data=await json();
                if(data.positions.length){
                    data.positions.push({...data.positions[0],peer:'b'.repeat(32),lat:13});
                }
                if(window.expand)data.peers.push(...['c','d','e','f'].map(c=>c.repeat(32)));
                return data;
            };
            return response;
        };
    }""")
    screen.clock.run_for(5100)
    roster=screen.locator('#map-roster')
    assert roster.locator('button[data-past]:disabled').count()==2
    assert roster.evaluate('el=>el.scrollHeight<=el.clientHeight+1')
    screen.evaluate('window.expand=true')
    screen.clock.run_for(1000)
    assert roster.evaluate('el=>el.scrollHeight>el.clientHeight && el.tabIndex===0')
    roster.focus()
    assert roster.evaluate('el=>el.scrollTop===0')
    screen.keyboard.press('End')
    screen.clock.run_for(500)
    # Chrome scrolls on the compositor clock. Re-read the element from the
    # host so a delayed scroll never invokes in-page string evaluation.
    deadline = time.monotonic() + 2
    while not roster.evaluate('el=>el.scrollTop>0'):
        if time.monotonic() >= deadline:
            pytest.fail('End did not scroll the focusable, read-only roster')
        screen.wait_for_timeout(50)
    assert roster.locator('button:enabled').count()==0
