"""Credit only file read time included in the age of a GPS snapshot."""
import json
import threading
from types import SimpleNamespace
import urllib.request

from test_gps import serve


def test_map_header_covers_read_only_and_rounds_down(tmp_path, monkeypatch):
    peer = 'a'*32
    (tmp_path/'roster.json').write_text(json.dumps({'peers': [peer]}))
    (tmp_path/(peer+'.json')).write_text(json.dumps({
        'peer': peer, 'lat': 0, 'lon': 0, 'fix_ms': 200, 'received_ms': 220}))
    clock = SimpleNamespace(ns=900_000, order=[])
    read = serve.read_private

    def delayed(path, limit):
        clock.order.append('read')
        clock.ns += 80_900_000
        return read(path, limit)

    def monotonic():
        clock.order.append('monotonic')
        return clock.ns

    def wall():
        clock.order.append('wall')
        clock.ns += 90_000_000
        return 400_000_000

    monkeypatch.setattr(serve, 'read_private', delayed)
    # Reproduce the coarse Windows Python 3.11 monotonic clock alongside
    # the high-resolution counter. Only the latter measures the 161 ms read.
    def coarse():
        return monotonic() // 15_625_000 * 15_625_000

    monkeypatch.setattr(serve, 'time', SimpleNamespace(
        perf_counter_ns=monotonic, monotonic_ns=coarse, time_ns=wall))
    with serve.make_server(0, map_dir=tmp_path) as server:
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        try:
            request = urllib.request.Request(
                f'http://127.0.0.1:{server.server_port}/map/positions', headers={'X-Studio-Map':'1'})
            with urllib.request.urlopen(request, timeout=3) as response:
                assert response.headers.get('X-Studio-Map-Read-Ms') == '161'
                assert response.headers.get('X-Studio-Map-Sample-Ms') == '400'
                assert response.headers.get('X-Studio-Map-Tick-Ms') == '162-253'
                data = json.load(response)
            assert sorted(data) == ['enabled','peers','positions']
            assert data['positions'][0]['age'] == 200
            assert clock.order == ['monotonic','read','read','monotonic','wall','monotonic']
        finally:
            server.shutdown()
            worker.join()


def test_no_read_credit_without_valid_roster(tmp_path):
    for directory in (None, tmp_path):
        headers = {}
        assert serve.map_snapshot(directory, timing_headers=headers)['positions'] == []
        assert not headers
