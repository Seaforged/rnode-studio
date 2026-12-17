"""Offline regression checks for peer refresh, identity, keyboard and phone layout."""
import pytest
from playwright.sync_api import expect

from test_map_render import screen, show_map, studio


def start_feed(screen):
    screen.click('[data-adv-tab="gps"]')
    screen.clock.install(time='2026-01-01T10:00:00Z')
    screen.clock.pause_at('2026-01-01T10:01:00Z')
    screen.evaluate("""()=>{
        const native=window.fetch;
        window.starts=[];
        window.delay=200;
        window.header='200';
        window.mode='full';
        window.epoch=Date.now();
        window.fetch=async (url,options)=>{
            if(url!=='/map/positions')return native(url,options);
            starts.push(Date.now()-epoch);
            await new Promise((resolve,reject)=>{
                const timer=setTimeout(resolve,delay);
                options.signal.addEventListener('abort',()=>{
                    clearTimeout(timer); reject(new Error('cancelled'));
                });
            });
            if(mode==='error')throw new Error('missing response');
            if(mode==='network')throw new TypeError('Failed to fetch');
            if(mode==='http')return {ok:false};
            const peer='a'.repeat(32), other='b'.repeat(32);
            const peers=mode==='remove'?[other]:[peer,other];
            if(mode==='reorder')peers.reverse();
            const positions=[{peer:other,lat:0,lon:5,age:0,fix_ms:window.sample ?? Date.now()}];
            if(mode==='full'||mode==='reorder'){
                const age=window.sampleAge ?? 10;
                positions.push({peer,lat:window.peerLat ?? 12,lon:3,age,fix_ms:window.fixTime ?? Date.now()-age});
            }
            const headers=new Headers(header===null?{}:{'X-Studio-Map-Read-Ms':header});
            if(window.sample!==undefined)headers.set('X-Studio-Map-Sample-Ms',String(sample));
            if(window.tickRange!==undefined)headers.set('X-Studio-Map-Tick-Ms',tickRange);
            return {ok:true,headers,
                json:async()=>({enabled:true,peers,positions})};
        };
        document.querySelector('#map-toggle').click();
    }""")
    return screen.locator('#map-roster button').nth(1)


def test_poll_uses_start_deadline_and_single_flight_with_error_backoff(screen):
    start_feed(screen)
    screen.clock.run_for(2200)
    assert screen.evaluate('starts') == [0, 1000, 2000]
    screen.evaluate('window.delay=2100')
    screen.clock.run_for(2900)
    assert screen.evaluate('starts') == [0, 1000, 2000, 3000]
    screen.evaluate('window.delay=3000')
    screen.clock.run_for(2600)
    assert screen.evaluate('starts') == [0, 1000, 2000, 3000, 5200]
    expect(screen.locator('#map-status')).to_contain_text('unavailable')
    screen.clock.run_for(999)
    assert len(screen.evaluate('starts')) == 5
    screen.clock.run_for(1)
    assert screen.evaluate('starts.at(-1)') == 8700


@pytest.mark.parametrize('mode', ['omit', 'error'])
def test_missing_position_clears_now_then_follows_same_peer_on_return(screen, mode):
    row = start_feed(screen)
    screen.clock.run_for(200)
    row.evaluate('b=>b.click()')
    expect(row).to_have_attribute('aria-current', 'true')
    screen.evaluate('m=>window.mode=m', mode)
    screen.clock.run_for(1000)
    expect(row).to_be_disabled()
    expect(row).not_to_contain_text('12.000000')
    expect(row).to_have_attribute('aria-current', 'false')
    screen.evaluate("window.mode='full'")
    screen.clock.run_for(1200)
    expect(row).to_be_enabled()
    expect(row).to_have_attribute('aria-current', 'true')


def test_follow_survives_one_timeout_if_previous_fix_is_fresh(screen):
    row = start_feed(screen)
    screen.clock.run_for(200)
    row.evaluate('b=>b.click()')
    screen.evaluate('window.delay=3000')
    screen.clock.run_for(3300)
    expect(row).to_be_disabled()
    expect(row).not_to_contain_text('12.000000')
    screen.evaluate('window.delay=200')
    screen.clock.run_for(1200)
    expect(row).to_have_attribute('aria-current', 'true')


@pytest.mark.parametrize('cancel', [False, True])
def test_timeout_retries_before_followed_fix_expires(screen, cancel):
    row = start_feed(screen)
    # CC B observed a four-second-old fix when the timeout fired. A full
    # second of backoff used the rest of the follow window.
    screen.evaluate('window.sampleAge=740')
    screen.clock.run_for(200)
    row.evaluate('b=>b.click()')
    screen.evaluate('window.delay=3000')
    screen.clock.run_for(3300)
    expect(row).to_be_disabled()
    expect(row).not_to_contain_text('12.000000')
    if cancel:
        screen.evaluate("document.querySelector('#map-fit').click()")
    screen.evaluate('window.delay=200;window.sampleAge=50')
    screen.clock.run_for(350)
    assert screen.evaluate('starts') == [0, 1000, 3600]
    expect(row).to_be_enabled()
    expect(row).to_have_attribute('aria-current', 'false' if cancel else 'true')


@pytest.mark.parametrize('mode,first_retry', [('network', 1300), ('http', 2200)])
def test_one_fast_retry_only_on_transport_loss(screen, mode, first_retry):
    row = start_feed(screen)
    screen.clock.run_for(200)
    screen.evaluate('m=>window.mode=m', mode)
    screen.clock.run_for(1000)
    expect(row).to_be_disabled()
    expect(row).not_to_contain_text('12.000000')
    screen.clock.run_for(first_retry-1200+1199)
    assert screen.evaluate('starts') == [0, 1000, first_retry]
    screen.clock.run_for(1)
    assert screen.evaluate('starts.at(-1)') == first_retry+1200


def test_age_ticks_update_labels_without_repainting_unchanged_positions(screen):
    row = start_feed(screen)
    screen.clock.run_for(200)
    initial = row.inner_text()
    screen.evaluate("""()=>{
        window.paints=0;
        const ctx=document.querySelector('#map-plot').getContext('2d');
        const clear=ctx.clearRect.bind(ctx);
        ctx.clearRect=(...args)=>{window.paints++;clear(...args)};
    }""")
    screen.clock.run_for(750)
    assert row.inner_text() != initial
    assert screen.evaluate('window.paints') == 0
    screen.clock.run_for(250)
    assert screen.evaluate('window.paints') >= 1


@pytest.mark.parametrize('cancel', ['fit', 'pan', 'other', 'remove', 'expiry', 'twice', 'hide'])
def test_follow_grace_does_not_override_user_action_or_outlive_fix(screen, cancel):
    row = start_feed(screen)
    if cancel == 'expiry':
        screen.evaluate('window.sampleAge=3700')
    screen.clock.run_for(200)
    row.evaluate('b=>b.click()')
    screen.evaluate("m=>window.mode=m", 'remove' if cancel == 'remove' else 'omit')
    screen.clock.run_for(1000)
    if cancel == 'fit':
        screen.evaluate("document.querySelector('#map-fit').click()")
    if cancel == 'pan':
        screen.locator('#map-plot').press('ArrowRight')
    if cancel == 'other':
        screen.locator('#map-roster button').last.evaluate('b=>b.click()')
    if cancel == 'twice':
        screen.clock.run_for(1000)
    if cancel == 'hide':
        screen.evaluate("document.querySelector('#map-toggle').click()")
    screen.evaluate("window.mode='full'; window.sampleAge=10")
    if cancel == 'hide':
        screen.evaluate("document.querySelector('#map-toggle').click()")
    screen.clock.run_for(1000)
    expect(row).to_be_enabled()
    expect(row).to_have_attribute('aria-current', 'false')
    if cancel == 'other':
        expect(screen.locator('#map-roster button').last).to_have_attribute('aria-current', 'true')


@pytest.mark.parametrize('header,life_ms', [
    ('180', 80), ('120', 20), ('200', 80), (None, 0), ('180ms', 0), ('9999', 0),
])
def test_only_measured_server_work_can_be_deducted_from_age(screen, header, life_ms):
    row = start_feed(screen)
    # A snapshot taken 180 ms into a 200 ms request contains a 4,900 ms old fix.
    # It has 80 ms left upon arrival. The 20 ms delivery delay must count.
    screen.evaluate('h=>{window.header=h; window.sampleAge=4900; window.fixTime=epoch-4720}', header)
    screen.clock.run_for(200)
    if life_ms:
        expect(row).to_be_enabled()
        expect(row).to_contain_text('4.9 s old')
        screen.clock.run_for(life_ms - 1)
        expect(row).to_be_enabled()
        screen.clock.run_for(1)
    expect(row).to_be_disabled()
    expect(row).not_to_contain_text('12.000000')


@pytest.mark.parametrize('offset', [-90000, 0, 90000])
def test_queued_repeat_does_not_flicker_or_extend_position(screen, offset):
    row = start_feed(screen)
    screen.evaluate("""offset=>{
        window.sample=epoch+200+offset;
        window.tickRange='200-200';
        window.sampleAge=3200;
        window.fixTime=sample-sampleAge;
    }""", offset)
    screen.clock.run_for(200)
    assert row.is_enabled()
    # Response two queues for 600 ms before sampling the same point.
    # The server already included the queue in its 4600 ms age.
    screen.evaluate("""()=>{
        delay=600; header='0'; sample=fixTime+4600; sampleAge=4600;
        tickRange='1600-1600';
    }""")
    screen.clock.run_for(1400)
    assert row.is_enabled() and '12.000000' in row.inner_text()
    screen.clock.run_for(399)
    assert row.is_enabled()
    screen.clock.run_for(1)
    assert row.is_disabled() and '12.000000' not in row.inner_text()


@pytest.mark.parametrize('difference', [
    'new-time', 'mismatch', 'missing', 'failure', 'older', 'legacy', 'moved',
    'wall-step', 'no-tick', 'bad-tick', 'reversed-ticks', 'late-body',
])
def test_queued_repeat_never_restores_withdrawn_or_unverified_fix(screen, difference):
    row = start_feed(screen)
    screen.evaluate("""()=>{
        window.sample=epoch+200;
        window.tickRange='200-200';
        window.sampleAge=3200;
        window.fixTime=sample-sampleAge;
    }""")
    screen.clock.run_for(200)
    assert row.is_enabled()
    screen.evaluate("""reason=>{
        delay=600; header='0'; sample=fixTime+4600; sampleAge=4600;
        tickRange='1600-1600';
        if(reason==='new-time'){fixTime++; sampleAge--;}
        if(reason==='moved')window.peerLat=13;
        if(reason==='no-tick')tickRange=undefined;
        if(reason==='bad-tick')tickRange='unknown';
        if(reason==='reversed-ticks')tickRange='1600-1500';
        // Server wall jumps by 400 ms, then the body takes 600 ms in flight.
        // Its 4400 ms sample has expired even though our first estimate is 4600.
        if(reason==='wall-step'){sampleAge=4400; sample=fixTime+4400; tickRange='1000-1000';}
        if(reason==='late-body'){sampleAge=4500; sample=fixTime+4500; tickRange='1100-1100';}
        if(reason==='mismatch')sampleAge--;
        if(reason==='missing')mode='omit';
        if(reason==='failure')mode='http';
        if(reason==='older'){sample+=150; sampleAge+=150;}
        if(reason==='legacy')window.sample=undefined;
    }""", difference)
    screen.clock.run_for(1400)
    assert row.is_disabled() and '12.000000' not in row.inner_text()


def test_fix_expiring_during_canvas_paint_is_withdrawn_in_same_turn(screen):
    # The drawing work can cross the five-second boundary before the
    # expiry timer is armed. Observe synchronously, without advancing it.
    row = start_feed(screen)
    screen.evaluate("""()=>{
        window.sampleAge=4990;
        const now=performance.now.bind(performance);
        let paintTime=0;
        Object.defineProperty(performance, 'now', {configurable:true,value:()=>now()+paintTime});
        const ctx=document.querySelector('#map-plot').getContext('2d');
        const clear=ctx.clearRect.bind(ctx);
        ctx.clearRect=(...args)=>{
            if(document.querySelector('#map-roster button[title="'+ 'a'.repeat(32) +'"]:enabled'))
                paintTime=20;
            clear(...args);
        };
    }""")
    screen.clock.run_for(200)
    assert row.evaluate("b=>b.disabled && !b.textContent.includes('12.000000')")
    expect(screen.locator('#map-total')).to_contain_text('1 current')


def test_late_body_is_expired_even_with_read_time_header(screen):
    row = start_feed(screen)
    screen.evaluate('window.header="180";window.sampleAge=4980;window.fixTime=epoch-4800')
    screen.clock.run_for(200)
    expect(row).to_be_disabled()


@pytest.mark.parametrize('offset', [-2102, 0, 2102, 6500])
def test_phone_clock_offset_does_not_change_expiry(screen, offset):
    row = start_feed(screen)
    screen.evaluate("""skew=>{
        window.header='180';
        window.sample=epoch+180-skew;
        window.sampleAge=4900;
        window.fixTime=sample-sampleAge;
    }""", offset)
    screen.clock.run_for(200)
    expect(row).to_be_enabled(timeout=600)
    expect(row).to_contain_text('4.9 s old')
    screen.clock.run_for(79)
    expect(row).to_be_enabled()
    screen.clock.run_for(1)
    expect(row).to_be_disabled()


@pytest.mark.parametrize('offset,expected', [(0,'1.0 s old'),(2102,'1.1 s old'),(-2102,'1.1 s old')])
def test_age_label_distinguishes_client_queue_time_from_body_delay(screen, offset, expected):
    row = start_feed(screen)
    # 150 ms queued, 30 ms reading, 20 ms delivering the body. Only an
    # aligned sample timestamp can locate the queue within this request.
    screen.evaluate("""skew=>{
        window.header='30';window.sample=epoch+180-skew;
        window.sampleAge=1000;window.fixTime=sample-sampleAge;
    }""", offset)
    screen.clock.run_for(200)
    expect(row).to_contain_text(expected,timeout=600)


def test_phone_skew_cannot_revive_a_late_fix_or_mismatched_timestamp(screen):
    row = start_feed(screen)
    screen.evaluate("""()=>{
        window.header='180';window.sample=epoch+2250;
        window.sampleAge=4980;window.fixTime=sample-sampleAge;
    }""")
    screen.clock.run_for(200)
    expect(row).to_be_disabled()
    screen.evaluate('window.sampleAge=2')
    screen.clock.run_for(1000)
    expect(row).to_be_disabled(timeout=600)


@pytest.mark.parametrize('change', ['reorder', 'remove', 'omit', 'expire', 'timeout', 'moved'])
def test_roster_focus_tracks_identity_without_activating_a_replacement(screen, change):
    start_feed(screen)
    if change == 'expire':
        screen.evaluate('window.sampleAge=4750')
    screen.clock.run_for(200)
    target = screen.locator('#map-roster button[title="' + 'a'*32 + '"]')
    current = screen.locator('#map-roster button[aria-current=true]')
    screen.locator('#map-plot').focus()
    screen.keyboard.press('Tab')
    expect(target).to_be_focused()
    if change == 'timeout':
        screen.evaluate('window.delay=3000')
    else:
        screen.evaluate('m=>window.mode=m', 'omit' if change=='moved' else change)
    screen.clock.run_for({'timeout':3300, 'expire':250}.get(change, 1000))
    expect(current).to_have_count(0)
    if change == 'reorder':
        expect(target).to_be_focused(timeout=600)
        screen.keyboard.press('Enter')
        expect(target).to_have_attribute('aria-current', 'true')
        return
    expect(screen.locator('#map-roster')).not_to_contain_text('12.000000')
    assert screen.evaluate("['map-roster','map-plot'].includes(document.activeElement.id)")
    screen.keyboard.press('Enter')
    expect(current).to_have_count(0)
    if change == 'moved':
        screen.locator('#map-in').focus()
    screen.evaluate("window.mode='full';window.delay=200;window.sampleAge=10")
    screen.clock.run_for({'timeout':1200, 'expire':750}.get(change, 1000))
    expect(target).to_be_enabled()
    expect(current).to_have_count(0)
    if change == 'moved':
        expect(screen.locator('#map-in')).to_be_focused(timeout=600)
    elif change == 'remove':
        assert screen.evaluate("['map-roster','map-plot'].includes(document.activeElement.id)")
    else:
        expect(target).to_be_focused(timeout=600)


def test_roster_keys_skip_missing_fixes_without_changing_follow(screen):
    screen.click('[data-adv-tab="gps"]')
    screen.evaluate("""()=>{
        const peers=Array.from({length:64},(_,i)=>i.toString(16).padStart(32,'0'));
        window.fetch=async()=>({ok:true,json:async()=>({enabled:true,peers,
            positions:peers.filter((_,i)=>i!==62).map(peer=>({peer,lat:0,lon:0,
                fix_ms:Date.now(),age:0}))})});
    }""")
    screen.click('#map-jump')
    rows=screen.locator('#map-roster button')
    expect(rows).to_have_count(65)
    rows.nth(1).click()
    for key, index in [('End',64),('ArrowUp',62),('ArrowDown',64),('Home',1)]:
        screen.keyboard.press(key)
        expect(rows.nth(index)).to_be_focused()
        expect(rows.nth(1)).to_have_attribute('aria-current','true')
        expect(rows.nth(index)).to_be_in_viewport(ratio=.95)


@pytest.mark.parametrize('width,height', [(568,320),(1066,386)])
@pytest.mark.parametrize('scroll_away', [False, True])
def test_rotation_keeps_visible_map_in_view_without_chasing_scroll(screen, scroll_away, width, height):
    screen.set_viewport_size({'width':height,'height':width})
    show_map(screen, [[0, 1], [1, 0]], jump=True)
    if scroll_away:
        screen.evaluate('scrollTo(0,0)')
        expect(screen.locator('#map-plot')).not_to_be_in_viewport()
    else:
        screen.locator('#map-roster button').last.click()
        expect(screen.locator('#map-plot')).to_be_in_viewport()
    screen.evaluate('()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))')
    screen.set_viewport_size({'width':width,'height':height})
    screen.evaluate('()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))')
    if scroll_away:
        assert screen.evaluate('scrollY') == 0
    else:
        expect(screen.locator('#map-toggle')).to_be_in_viewport(ratio=.98)
        expect(screen.locator('#map-plot')).to_be_in_viewport(ratio=.98)
        expect(screen.locator('#map-roster button').last).to_have_attribute('aria-current','true')


@pytest.mark.parametrize('old_age,follows', [(3899, True), (3900, False)])
def test_instant_loss_recovers_at_changed_position(screen, old_age, follows):
    row = start_feed(screen)
    screen.evaluate("""age=>{
        window.sampleAge=age;
        const mocked=window.fetch;
        window.fetch=async(url,options)=>{
            if(url==='/map/positions' && window.lost){
                window.lost=false; starts.push(Date.now()-epoch);
                throw new TypeError('Failed to fetch');
            }
            const r=await mocked(url,options);
            if(url!=='/map/positions' || !window.moved)return r;
            return {...r,json:async()=>{
                const data=await r.json();
                Object.assign(data.positions.find(p=>p.peer==='a'.repeat(32)),
                    {lat:-33.5,lon:151.25});
                return data;
            }};
        };
        const ctx=document.querySelector('#map-plot').getContext('2d');
        const clear=ctx.clearRect.bind(ctx), arc=ctx.arc.bind(ctx);
        ctx.clearRect=(...a)=>{window.marks=[];clear(...a)};
        ctx.arc=(...a)=>{marks.push(a);arc(...a)};
    }""", old_age)
    screen.clock.run_for(200)
    row.evaluate('b=>b.click()')
    screen.evaluate('window.lost=window.moved=true;window.sampleAge=4900')
    for step in (800, 299):  # Loss, then 1 ms before recovery
        screen.clock.run_for(step)
        expect(row).to_be_disabled()
        expect(row).not_to_contain_text('12.000000')
    screen.clock.run_for(1)
    assert screen.evaluate('starts') == [0, 1000, 1100]
    expect(row).to_contain_text('-33.500000°, 151.250000°')
    expect(row).to_have_attribute('aria-current', str(follows).lower())
    assert screen.evaluate("""()=>{
        const p=document.querySelector('#map-plot');
        return marks.some(([x,y])=>Math.abs(x-p.clientWidth/2)<1 &&
            Math.abs(y-p.clientHeight/2)<1);
    }""") == follows
    screen.clock.run_for(99)
    expect(row).to_be_enabled()
    for step in (1, 899):  # Expiry, then 1 ms before the next reply
        screen.clock.run_for(step)
        expect(row).to_be_disabled()
        expect(row).not_to_contain_text('-33.5')
