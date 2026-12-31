"""The read-only view of an imported Transport host status record, in isolated Chrome.

Every record here is synthetic and written the way transport_relay.py's _Record writes one. These are
local rendering and control checks. No host, profile, port, radio or network is used, and nothing here is
telemetry, a fresh sample, RF or a topology result.
"""
import importlib.util
import json
from pathlib import Path
import re
import sys
import threading
import time
import types

import pytest
from playwright.sync_api import expect

from test_gps import studio, page
from test_receiver_record import count_writes
from test_tool_ui import report_usb
import test_host_export as export


RELAY = Path(__file__).resolve().parents[2] / 'transport-relay'
ENDS = 1798650000.25  # a wall-clock second in a synthetic session
HEADING = 'Imported snapshot; live freshness unverified'
GONE = 'The earlier snapshot was removed from this view.'


def record(**changes):
    """What a host with a guarded USB RNode and a local listener writes, in its own key order."""
    base = dict(state='running', ends=ENDS, interface='Local hub', port=4242, radio=True, clients=2, rx=5120, tx=4096,
                paths=3, links=1, sample_monotonic=86400.5, radio_present=True, radio_online=True,
                listener_online=True, paths_total=3, paths_sampled=3, paths_expired=1, paths_online_interface=2,
                paths_unavailable_interface=0, paths_unknown=0, paths_truncated=False, links_total=1,
                sample_complete=True)
    base.update(changes)
    return base


def radio_only(**changes):
    return record(**dict(dict(interface='RNode on USB', port=None, clients=0, listener_online=None), **changes))


def unavailable(**changes):
    """Every lock was busy: no table was read."""
    return record(**dict(dict(paths=None, links=None, paths_total=None, links_total=None, paths_sampled=0,
                              paths_expired=0, paths_online_interface=0, sample_complete=False), **changes))


def written(found):
    return json.dumps(found).encode('ascii')  # as _Record.tick writes it


def choose(page, data, name='status'):
    page.set_input_files('#hostview-file', dict(name=name, mimeType='application/octet-stream',
                                                buffer=data if isinstance(data, bytes) else written(data)))


def opened(page, session='sim'):
    """The card open in one of Studio's three session states, with every later board command counted."""
    if session == 'usb':
        report_usb(page, 7)
        count_writes(page)
    elif session == 'none':
        page.evaluate("changeSession({type:'none'})")
    page.click('[data-adv-tab="rns"]')
    page.click('#hostview summary')
    page.evaluate("""async () => {
        window.commands = 0;
        const sim = handleVirtualRNodeCommand;
        handleVirtualRNodeCommand = (...args) => { ++commands; return sim(...args); };
        window.before = {session: current, log: state.kissLog.length, local: JSON.stringify(localStorage),
            tab: JSON.stringify(sessionStorage), device: state.device, config: el('rns-output').textContent,
            stores: (await indexedDB.databases()).length, cookie: document.cookie};
    }""")


def untouched(page):
    """No board command, session, setting, export or browser storage changed since opened()."""
    assert page.evaluate("""async () => [commands, window.writes ?? 0, state.kissLog.length === before.log,
        current === before.session, state.device === before.device, JSON.stringify(localStorage) === before.local,
        JSON.stringify(sessionStorage) === before.tab, el('rns-output').textContent === before.config,
        (await indexedDB.databases()).length === before.stores, document.cookie === before.cookie]""") \
        == [0, 0] + [True] * 8


def rows(page):
    expect(page.locator('#hostview-info')).to_be_visible()
    return dict(page.evaluate("""[...document.querySelectorAll('#hostview-rows > div')].map(row =>
        [row.querySelector('dt').textContent, row.querySelector('dd').textContent])"""))


def refused(page, *words):
    expect(page.locator('#hostview-info')).to_be_hidden()
    expect(page.locator('#hostview-feedback')).to_contain_text('Not imported')
    for word in words:
        expect(page.locator('#hostview-feedback')).to_contain_text(word)
    assert page.evaluate("document.querySelector('#hostview-rows').childElementCount") == 0


def test_the_fixture_is_the_record_the_host_writes():
    """The synthetic record against the host's own sampler and writer, read from the source tree. Opens nothing."""
    if not (RELAY / 'topology_status.py').is_file():
        pytest.skip('transport-relay is not part of the Studio package')
    spec = importlib.util.spec_from_file_location('topology_status', RELAY / 'topology_status.py')
    topology = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(topology)

    class Face:
        online, detached = True, False

    class Transport:
        interfaces_lock, path_table_lock, link_table_lock = threading.Lock(), threading.Lock(), threading.Lock()
        interfaces = [Face()]
        now = time.time()
        path_table = {b'a': [now, b'', 1, now + 600, [], interfaces[0], b'', False],
                      b'b': [now, b'', 2, now + 600, [], interfaces[0], b'', False],
                      b'c': [0, b'', 1, 0, [], interfaces[0], b'', False]}
        link_table = {b'l': object()}

    class Guard:
        lost = threading.Event()

    sample = topology.snapshot(Transport, radio=Face(), server=Face(), guard=Guard(), now=86400.5)
    # The lines of _Record.tick that put the record together. A change there must change this view too.
    writer = (RELAY / 'transport_relay.py').read_text(encoding='utf-8')
    for line in ('record = json.dumps(dict(state="running", ends=self.ends, interface=self.found["name"], '
                 'port=self.found["port"],',
                 'radio=radio is not None,', 'clients=len(server.spawned_interfaces) if server else 0,',
                 'rx=(server.rxb if server else 0) + (radio.rxb if radio else 0),',
                 'tx=(server.txb if server else 0) + (radio.txb if radio else 0),',
                 'paths=topology["paths_total"], links=topology["links_total"], **topology))',
                 'new.write_text(record, encoding="ascii")', 'json.loads(_file(profile / "status", 4096))'):
        assert writer.count(line) == 1, line
    host = dict(state='running', ends=ENDS, interface='Local hub', port=4242, radio=True, clients=2, rx=5120, tx=4096,
                paths=sample['paths_total'], links=sample['links_total'], **sample)
    assert host == record() and list(host) == list(record())
    assert topology.MAX_SAMPLE == 512
    # With every lock held elsewhere the host reports null totals, never zero.
    for lock in (Transport.interfaces_lock, Transport.path_table_lock, Transport.link_table_lock):
        lock.acquire()
    busy = topology.snapshot(Transport, radio=Face(), server=Face(), guard=Guard(), now=86400.5)
    assert dict(record(), paths=None, links=None, **busy) == unavailable()


@pytest.mark.parametrize('session', ['none', 'sim', 'usb'])
def test_a_complete_record_is_shown_as_an_unverified_snapshot_and_touches_nothing(page, session):
    opened(page, session)
    expect(page.locator('#hostview-info')).to_be_hidden()
    expect(page.locator('#hostview-clear')).to_be_disabled()
    assert page.get_attribute('#hostview-file', 'accept') is None  # the real file has no extension
    with page.expect_file_chooser() as chooser:
        page.click('#hostview-choose')  # the one way in: one file that the operator picks
    assert not chooser.value.is_multiple() and page.get_attribute('#hostview-file', 'webkitdirectory') is None
    chooser.value.set_files(dict(name='status', mimeType='application/octet-stream', buffer=written(record())))
    assert rows(page) == {
        'Record says': 'running, when the host wrote this file',
        'Interface in the record': 'Local hub: local TCP listener on 127.0.0.1 port 4242, that computer only',
        'Guarded USB RNode interface at the sample': 'online',
        'Local TCP listener at the sample': 'online',
        'Programs connected to the listener at the sample': '2',
        'Bytes through the interfaces': '5120 received, 4096 sent',
        'Cached path entries': '3',
        'Link-table entries': '1',
        'Path entries sampled': '3 (the host samples at most 512)',
        'Sampled entries expired or marked': '1',
        'Sampled entries on an interface seen online': '2',
        'Sampled entries on an unavailable interface': '0',
        'Sampled entries not classified': '0',
        'Sampling': 'Complete: each table and flag was captured and classified. '
                    'That is not a statement of network health.',
        'Planned session end in the record': time.strftime('%Y-%m-%d %H:%M', time.localtime(ENDS)),
    }
    info = page.locator('#hostview-info')
    expect(page.locator('#hostview-title')).to_have_text(HEADING)
    assert page.get_attribute('#hostview-info', 'data-sampling') == 'complete'
    assert re.fullmatch(r'Loaded into this view at \d{4}-\d\d-\d\d \d\d:\d\d:\d\d by this browser’s clock\. '
                        r'That is import time only\. .*', page.text_content('#hostview-loaded'))
    for words in ('import time only', 'not when the host took the sample', 'does not show that a host runs now',
                  'owns a USB port', 'standby', 'can deliver', 'can be reached', 'not an online remote peer',
                  'not reachability or delivery', 'status command on the host computer', 'cannot run it',
                  'does not make it fresher'):
        expect(info).to_contain_text(words)
    # Nothing calls the result current, and the host's own clock value is not put on the page.
    text = page.inner_text('#hostview')
    assert not re.search(r'\b(healthy|up to date|live now|currently running|is running|is online)\b', text, re.I)
    assert '86400' not in text
    expect(page.locator('#hostview-clear')).to_be_enabled()
    untouched(page)
    page.click('#hostview-clear')
    untouched(page)


@pytest.mark.parametrize('found,expected,sampling', [
    (radio_only(radio_online=False), {
        'Interface in the record': 'RNode on USB: guarded USB RNode, no local TCP listener',
        'Guarded USB RNode interface at the sample': 'offline',
        'Local TCP listener at the sample': 'none in this record',
        'Programs connected to the listener at the sample': '0'}, 'complete'),
    (unavailable(radio_online=None, listener_online=None), {
        'Guarded USB RNode interface at the sample': 'unknown',
        'Local TCP listener at the sample': 'unknown',
        'Cached path entries': 'unavailable',
        'Link-table entries': 'unavailable',
        'Path entries sampled': 'none: the path table was unavailable',
        'Sampled entries expired or marked': 'not sampled',
        'Sampled entries on an interface seen online': 'not sampled',
        'Sampled entries on an unavailable interface': 'not sampled',
        'Sampled entries not classified': 'not sampled',
        'Sampling': 'Incomplete: path table unavailable; link table unavailable; USB interface state unknown; '
                    'listener state unknown.'}, 'incomplete'),
    (record(paths=600, paths_total=600, paths_sampled=512, paths_expired=12, paths_online_interface=400,
            paths_unavailable_interface=90, paths_unknown=10, paths_truncated=True, sample_complete=False), {
        'Cached path entries': '600',
        'Path entries sampled': '512 (the host samples at most 512)',
        'Sampled entries on an interface seen online': '400',
        'Sampled entries not classified': '10',
        'Sampling': 'Truncated: 600 cached path entries, 512 sampled; 10 sampled path entries not classified.'},
     'truncated'),
    (record(paths_online_interface=1, paths_unknown=1, sample_complete=False), {
        'Sampled entries not classified': '1',
        'Sampling': 'Incomplete: 1 sampled path entry not classified.'}, 'incomplete'),
    (record(paths=0, paths_total=0, paths_sampled=0, paths_expired=0, paths_online_interface=0, links=0, links_total=0,
            sample_complete=False), {
        'Cached path entries': '0',
        'Link-table entries': '0',
        'Path entries sampled': '0 (the host samples at most 512)',
        'Sampled entries on an interface seen online': '0',
        'Sampling': 'Incomplete: the record does not say which part was missed.'}, 'incomplete'),
])
def test_incomplete_truncated_and_unavailable_samples_are_shown_as_such(page, found, expected, sampling):
    opened(page)
    choose(page, found)
    shown = rows(page)
    assert {label: shown[label] for label in expected} == expected
    assert page.get_attribute('#hostview-info', 'data-sampling') == sampling
    expect(page.locator('#hostview-title')).to_have_text(HEADING)
    untouched(page)


PRIVATE = 'c0ffee' * 8  # stands for an identity, a route hash or a coordinate: never shown, whatever it is


def without(*prefixes):
    return {key: value for key, value in record().items() if not key.startswith(prefixes)}


def text_of(found, **extra):
    return json.dumps(dict(found, **extra)).encode('ascii')


@pytest.mark.parametrize('data,words', [
    (b'', ['empty']),
    (written(record()) + b' ' * (4097 - len(written(record()))), ['4096 bytes']),
    (b'{"state": "running"' + b' ' * 5000 + b'}', ['4096 bytes']),
    (b'Relay: running\nTransport identity: ' + PRIVATE.encode() + b'\n', ['not JSON']),
    (written(record())[:-1], ['not JSON']),
    (written(record()).replace(b'86400.5', b'NaN'), ['not JSON']),
    (json.dumps([record()]).encode(), ['not one JSON object']),
    (b'null', ['not one JSON object']),
    (json.dumps(record(interface='Caf\u00e9'), ensure_ascii=False).encode('utf-8'), ['ASCII']),
    (written(record()) + b'\x00', ['ASCII']),
    (b'\xef\xbb\xbf' + written(record()), ['ASCII']),
    (text_of(record(), identity=PRIVATE), ['a field the host’s status record does not have']),
    (text_of(record(), peers=[PRIVATE]), ['a field the host’s status record does not have']),
    (text_of(record(), __proto__={'state': 'running'}), ['a field the host’s status record does not have']),
    (text_of(without('sample_complete')), ['lacks', 'sample_complete']),
    (text_of(without('paths_', 'links_', 'sample', 'radio_', 'listener')), ['lacks']),  # an earlier relay's record
    (written(record()).replace(b'"clients": 2', b'"clients": 2, "clients": 2'), ['more than once']),
    (written(record()).replace(b'"state"', b'"st\\u0061te"'), ['more than once']),
    (text_of(record(state='stopped')), ['state']),
    (text_of(record(state=PRIVATE)), ['state']),
    (text_of(record(ends='soon')), ['ends']),
    (text_of(record(ends=-1)), ['ends']),
    (text_of(record(ends=1e300)), ['ends']),
    (text_of(record(interface='<img src=x onerror=alert(1)>')), ['interface']),
    (text_of(record(interface=PRIVATE + PRIVATE)), ['interface']),
    (text_of(record(interface={'name': 'Local hub'})), ['interface']),
    (text_of(record(port=80)), ['port']),
    (text_of(record(port='4242')), ['port']),
    (text_of(record(radio=1)), ['radio']),
    (text_of(record(clients=-1)), ['clients']),
    (text_of(record(clients=2.5)), ['clients']),
    (text_of(record(rx='5120')), ['rx']),
    (text_of(record(tx=2 ** 60)), ['tx']),
    (text_of(record(paths=None)), ['contradicts']),
    (text_of(record(sample_monotonic=-5)), ['sample_monotonic']),
    (text_of(record(sample_monotonic=None)), ['sample_monotonic']),
    (text_of(record(radio_online='online')), ['radio_online']),
    (text_of(record(listener_online=0)), ['listener_online']),
    (text_of(record(paths_total=[3])), ['paths_total']),
    (text_of(record(paths_sampled=513)), ['paths_sampled']),
    (text_of(record(paths_expired=None)), ['paths_expired']),
    (text_of(record(paths_truncated=None)), ['paths_truncated']),
    (text_of(record(sample_complete='yes')), ['sample_complete']),
    # Each value is what the host could write, but together they are not one sample.
    (text_of(record(links=2)), ['contradicts']),
    (text_of(record(radio=False)), ['contradicts']),
    (text_of(record(radio=False, radio_present=False)), ['contradicts']),  # no radio, yet a radio flag
    (text_of(record(paths_expired=3)), ['contradicts']),
    (text_of(record(paths_truncated=True)), ['contradicts']),
    (text_of(record(paths=600, paths_total=600)), ['contradicts']),
    (text_of(unavailable(paths_sampled=2)), ['contradicts']),
    (text_of(unavailable(sample_complete=True)), ['contradicts']),
    (text_of(record(paths_online_interface=1, paths_unknown=1)), ['contradicts']),  # complete with an unknown row
    (text_of(record(radio_online=None)), ['contradicts']),
    (text_of(record(links=None, links_total=None)), ['contradicts']),  # complete without the link table
    (text_of(record(paths=600, paths_total=600, paths_sampled=512, paths_expired=112, paths_online_interface=400,
                    paths_truncated=True)), ['contradicts']),  # complete though truncated
    (text_of(radio_only(listener_online=True)), ['contradicts']),  # a listener flag without a listener
    (text_of(radio_only(clients=1)), ['contradicts']),
    (text_of(record(paths=5, paths_total=5)), ['contradicts']),  # five cached, three sampled, not truncated
    (text_of(unavailable(links=1, links_total=1, sample_complete=True)), ['contradicts']),
    (text_of(record(radio=False, radio_online=None)), ['contradicts']),  # the two radio flags differ
    (text_of(record(paths_truncated=True, sample_complete=False)), ['contradicts']),  # truncated at three entries
])
def test_anything_but_the_hosts_record_is_refused_and_removes_the_earlier_snapshot(page, data, words):
    opened(page)
    choose(page, record())
    rows(page)
    choose(page, data)
    refused(page, GONE, *words)
    expect(page.locator('#hostview-clear')).to_be_disabled()
    card = page.text_content('#hostview')
    assert PRIVATE not in page.text_content('body') and '<img' not in card and 'Local hub' not in card
    assert page.locator('#hostview img').count() == 0
    untouched(page)
    # The next good record is shown as usual.
    choose(page, radio_only())
    assert rows(page)['Interface in the record'].startswith('RNode on USB')
    expect(page.locator('#hostview-feedback')).to_be_empty()


def test_a_first_refusal_names_no_earlier_snapshot(page):
    opened(page)
    choose(page, b'[interfaces]\n')
    refused(page, 'not JSON')
    expect(page.locator('#hostview-feedback')).not_to_contain_text('earlier')


def hold_reads(page):
    """Each file read waits until the test lets it finish, in any order."""
    page.evaluate("""() => {
        window.held = [];
        const read = File.prototype.arrayBuffer;
        File.prototype.arrayBuffer = function () {
            return new Promise(done => held.push(() => read.call(this).then(done)));
        };
    }""")


def finish(page, index):
    page.evaluate('index => held[index]()', index)
    page.evaluate('() => new Promise(done => setTimeout(done, 50))')


def test_a_file_over_the_limit_is_refused_without_being_read(page):
    opened(page)
    hold_reads(page)
    choose(page, b' ' * 4097)
    refused(page, '4096 bytes')
    assert page.evaluate('held.length') == 0
    untouched(page)


def test_an_older_read_cannot_replace_a_newer_import(page):
    opened(page)
    choose(page, record())
    rows(page)
    hold_reads(page)
    choose(page, record(clients=7))          # read 0, slow
    # The earlier snapshot is not left on screen while another file is being read.
    expect(page.locator('#hostview-info')).to_be_hidden()
    expect(page.locator('#hostview-status')).to_contain_text('Reading')
    choose(page, radio_only(clients=0))      # read 1, chosen later
    finish(page, 1)
    assert rows(page)['Interface in the record'].startswith('RNode on USB')
    finish(page, 0)
    shown = rows(page)
    assert shown['Interface in the record'].startswith('RNode on USB')
    assert shown['Programs connected to the listener at the sample'] == '0'
    # An older refusal does not remove the newer snapshot either.
    choose(page, b'not a record')            # read 2
    choose(page, record(clients=9))          # read 3
    finish(page, 3)
    finish(page, 2)
    assert rows(page)['Programs connected to the listener at the sample'] == '9'
    expect(page.locator('#hostview-feedback')).to_be_empty()
    untouched(page)


def test_clear_discards_the_record_and_any_read_still_under_way(page):
    opened(page)
    choose(page, record())
    rows(page)
    page.click('#hostview-clear')
    expect(page.locator('#hostview-info')).to_be_hidden()
    expect(page.locator('#hostview-status')).to_contain_text('cleared')
    expect(page.locator('#hostview-clear')).to_be_disabled()
    assert page.evaluate("""[el('hostview-rows').childElementCount, el('hostview-loaded').textContent,
        el('hostview-file').files.length, 'sampling' in el('hostview-info').dataset]""") == [0, '', 0, False]
    assert 'Local hub' not in page.text_content('#hostview')
    hold_reads(page)
    choose(page, record(clients=5))
    expect(page.locator('#hostview-clear')).to_be_enabled()  # a read under way can be discarded
    page.click('#hostview-clear')
    finish(page, 0)
    expect(page.locator('#hostview-info')).to_be_hidden()
    expect(page.locator('#hostview-status')).to_contain_text('cleared')
    assert 'Local hub' not in page.text_content('#hostview')
    untouched(page)


def test_a_read_that_fails_shows_nothing_and_says_so(page):
    opened(page)
    choose(page, record())
    rows(page)
    page.evaluate("""() => {
        File.prototype.arrayBuffer = () => Promise.reject(new DOMException('synthetic', 'NotReadableError'));
    }""")
    choose(page, record(clients=4))
    refused(page, 'could not be read', GONE)
    untouched(page)


def test_the_snapshot_stays_apart_from_the_board_session_and_the_export_still_works(page):
    export.board(page)
    page.click('#hostview summary')
    choose(page, record())
    before = rows(page)
    export.review(page, export.WINDOWS, 4242)
    expected = export.CORE + export.RADIO.format(port=export.WINDOWS) + export.LISTENER.format(listen=4242)
    assert export.shown(page) == expected
    with page.expect_download() as download:
        page.click('#host-download')
    assert download.value.path().read_bytes() == expected.encode('ascii')
    page.click('#host-cancel')
    expect(page.locator('#host-info')).to_be_hidden()
    assert rows(page) == before and page.evaluate('window.writes') == 0
    # The view names no board, so a change of board session neither clears nor relabels it.
    page.evaluate("changeSession({type:'none'})")
    assert rows(page) == before
    expect(page.locator('#hostview-title')).to_have_text(HEADING)
    page.click('#hostview-clear')
    expect(page.locator('#hostview-info')).to_be_hidden()


def host_module(name, monkeypatch):
    """One file of the Transport host, loaded from the source tree under a test name. Loading opens nothing."""
    if not (RELAY / f'{name}.py').is_file():
        pytest.skip('transport-relay is not part of the Studio package')
    monkeypatch.setattr(sys, 'path', list(sys.path))  # transport_relay.py puts its own folder first
    spec = importlib.util.spec_from_file_location(f'studio_check_{name}', RELAY / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_radio_only_export_passes_the_hosts_parser_and_its_own_record_shows_no_listener(
        page, tmp_path, monkeypatch):
    """The forwarder role in one path: Studio's file without a listener, the host's own review of those bytes,
    the host's own sampler and writer on that review, and Studio's view of the bytes they wrote. The board, the
    radio object and the Reticulum tables are synthetic. No host is started and no port, radio or network is used,
    so this is not host telemetry, a serial or firmware check or a forwarding result."""
    if importlib.util.find_spec('RNS') is None:
        pytest.skip('Reticulum is not installed, so the host cannot parse the file')
    page.evaluate("""() => {
        window.choosers = 0;
        for (const [api, ask] of [['serial', 'requestPort'], ['bluetooth', 'requestDevice'], ['usb', 'requestDevice']])
            if (navigator[api]) navigator[api][ask] = () => { ++choosers; return Promise.reject(new Error('unused')); };
    }""")
    export.board(page)
    opened(page)  # the session is the identified USB board; from here every command and stored value is compared
    export.review(page, export.WINDOWS)  # the listener box stays unticked
    expected = export.CORE + export.RADIO.format(port=export.WINDOWS)
    assert export.shown(page) == expected and expected.count('[[') == 1 and 'TCPServerInterface' not in expected
    for words in ('COM7 (Windows)', 'Local application listener: none'):
        expect(page.locator('#host-summary')).to_contain_text(words)
    page.click('#host-copy')
    with page.expect_download() as download:
        page.click('#host-download')
    data = download.value.path().read_bytes()
    assert data == expected.encode('ascii') and page.evaluate('window.copied') == expected

    # The host's own review of exactly those bytes: one RNode, no listener, and nothing rewritten.
    found = host_module('host_config', monkeypatch).review(data, windows=True)
    assert found == dict(name='RNode on USB', port=None, config=data, server=None, radio=dict(
        name='RNode on USB', port=export.WINDOWS, frequency=915000000, bandwidth=125000, txpower=14,
        spreadingfactor=8, codingrate=5))

    relay = host_module('transport_relay', monkeypatch)
    complete = 'Complete: each table and flag was captured and classified. That is not a statement of network health.'
    for online, seen, sampling in ((True, 'online', complete), (False, 'offline', complete),
                                   (None, 'unknown', 'Incomplete: 1 sampled path entry not classified; '
                                                     'USB interface state unknown.')):
        class Radio:  # stands for the one guarded RNodeInterface: the flags and byte counts the host reads, no more
            detached, rxb, txb = False, 2048, 1024

        class Guard:
            radios, lost = [Radio()], threading.Event()

        class Transport:
            interfaces_lock, path_table_lock, link_table_lock = threading.Lock(), threading.Lock(), threading.Lock()
            interfaces = Guard.radios
            path_table = {b'a': [time.time(), b'', 1, time.time() + 600, [], Guard.radios[0], b'', False]}
            link_table = {}

        Radio.online = online
        monkeypatch.setattr(relay, 'RNS', types.SimpleNamespace(Transport=Transport), raising=False)
        # The host's own sampler and writer, as its running loop calls them without a listener: tick(None, guard).
        writer = relay._Record(tmp_path, found, ENDS)
        writer.tick(None, Guard)
        status = (tmp_path / 'status').read_bytes()
        wrote = json.loads(status)
        assert list(wrote) == list(record()) and not (tmp_path / 'status.new').exists()
        assert (wrote['interface'], wrote['port'], wrote['radio'], wrote['clients'], wrote['listener_online'],
                wrote['radio_online'], wrote['rx'], wrote['tx']) == ('RNode on USB', None, True, 0, None, online, 2048, 1024)
        writer.close()
        assert not (tmp_path / 'status').exists()

        choose(page, status)
        shown = rows(page)
        assert {label: shown[label] for label in list(shown)[:8] + ['Sampling']} == {
            'Record says': 'running, when the host wrote this file',
            'Interface in the record': 'RNode on USB: guarded USB RNode, no local TCP listener',
            'Guarded USB RNode interface at the sample': seen,
            'Local TCP listener at the sample': 'none in this record',  # absent: neither offline nor unknown
            'Programs connected to the listener at the sample': '0',
            'Bytes through the interfaces': '2048 received, 1024 sent',
            'Cached path entries': '1',
            'Link-table entries': '0',
            'Sampling': sampling}  # an absent listener adds nothing to what was missed
        # The history warning stays, and nothing reads as a fault, a peer or a delivery.
        expect(page.locator('#hostview-title')).to_have_text(HEADING)
        for words in ('import time only', 'does not show that a host runs now', 'not reachability or delivery',
                      'not an online remote peer', 'status command on the host computer'):
            expect(page.locator('#hostview-info')).to_contain_text(words)
        assert not re.search(r'\b(healthy|connected peers?|delivered|reachable now|is online|failed|error)\b',
                             page.inner_text('#hostview-info'), re.I)
    # The reviewed export is still on screen, unchanged, and nothing else moved.
    assert export.shown(page) == expected
    untouched(page)
    assert page.evaluate('window.choosers') == 0
