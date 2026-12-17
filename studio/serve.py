"""Serve RNode Studio on localhost and fetch RNode firmware releases from GitHub for it.

Browsers may read GitHub's release API cross-origin but not the release files, so Studio
downloads ZIPs from /gh/download/<tag>/<asset> on this server. The proxy only fetches;
Studio verifies ZIP checksums when available. Missing digests require explicit opt-in.

    python -I serve.py            # then open http://127.0.0.1:8765/
    python -I serve.py --log-dir ./logs   # opt in to USB diagnostic logs
"""
import argparse
from concurrent.futures import CancelledError, ThreadPoolExecutor
import datetime
import hashlib
import http.server
import json
import math
from collections import deque
import re
import stat
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

PAGE = Path(__file__).resolve().parent / 'index.html'
ASSET = re.compile(r'^/gh/download/(\d{1,3}\.\d{1,3})/(rnode_firmware_[a-z0-9_]+\.zip)$')
UPSTREAM = 'https://github.com/markqvist/RNode_Firmware/releases/download/{}/{}'
MAX_BYTES = 16 * 1024 * 1024
MAX_LOG_POST = 256 * 1024
# Also protect against older tabs that still submit raw KISS payloads.
PRIVATE_KISS_OPS = ('CMD_WIFI_SSID', 'CMD_WIFI_PSK', 'CMD_WIFI_IP', 'CMD_WIFI_NM',
                    'CMD_CFG_READ', 'CMD_BT_PIN', 'CMD_DATA', 'CMD_ROM_READ',
                    'CMD_ROM_WRITE', 'CMD_DEV_SIG', 'CMD_DISP_READ', 'CMD_FB_READ', '0x66', '0x42',
                    'CMD_GPS', '0x76', 'CMD_BEACON', '0x77')
# The page may talk only to itself (this proxy) and the GitHub release API.
CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; font-src data:; "
       "img-src data: blob:; connect-src 'self' https://api.github.com; base-uri 'none'; "
       "form-action 'none'; frame-ancestors 'none'")


MAX_DAILY_LOG = 64 * 1024 * 1024
MAX_TOTAL_LOG = 256 * 1024 * 1024
PEER = re.compile(r'[0-9a-f]{32}')


def read_private(path, limit):
    # On Windows a concurrent replace can briefly deny open() with EACCES
    # and no winerror. Recheck the path on each attempt, never reuse a fix.
    for delay in (0, .001, 0, .002, None):
        try:
            # One metadata query per record. Do not follow a link or a
            # Windows reparse point when checking the entry type.
            info = path.lstat()
            if (not stat.S_ISREG(info.st_mode) or
                    getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                return None
            with path.open('rb', buffering=0) as source:
                raw = source.read(limit+1)
            break
        except FileNotFoundError:
            return None
        except PermissionError:
            if delay is None:
                raise
            time.sleep(delay)
    return json.loads(raw) if len(raw) <= limit else None


def map_snapshot(directory, readers=None, *, timing_headers=None):
    """Only serve the local receiver's selected peers, without arbitrary file access."""
    result = {'enabled': directory is not None, 'peers': [], 'positions': []}
    if not directory:
        return result
    if timing_headers is not None:
        # On Windows Python 3.11 monotonic_ns can step in 15.625 ms
        # increments. The browser discards credit larger than request time.
        started = time.perf_counter_ns()
    try:
        roster = read_private(directory/'roster.json', 8192)
        peers = roster.get('peers') if isinstance(roster, dict) else None
        if (not isinstance(peers, list) or len(peers) > 64 or
                any(not isinstance(peer, str) or not PEER.fullmatch(peer) for peer in peers)):
            return result
        # Old receivers supplied neither tag. Never combine two sessions
        # when a receiver stops or restarts during this snapshot.
        if 'session' in roster and (not isinstance(roster['session'], str)
                                    or not PEER.fullmatch(roster['session'])):
            return result
        result['peers'] = list(dict.fromkeys(peers))
    except (OSError, ValueError, RecursionError):
        return result
    def read_position(peer):
        try:
            item = read_private(directory / (peer+'.json'), 1024)
            if (not isinstance(item, dict) or item.get('peer') != peer
                    or ('session' in item) != ('session' in roster)
                    or item.get('session') != roster.get('session')):
                return None
            fix, received = item.get('fix_ms'), item.get('received_ms')
            if type(fix) is not int or type(received) is not int:
                return None
            lat, lon = item.get('lat'), item.get('lon')
            if any(type(x) not in (float, int) or not -limit <= x <= limit or not math.isfinite(x)
                   for x, limit in [(lat, 90), (lon, 180)]):
                return None
            return peer, lat, lon, fix, received
        except (OSError, ValueError, RecursionError):
            return None

    # A new file can be slow to open on Windows. Share one small pool across
    # tabs. Consume the ordered iterator fully before sampling the clock.
    peers = result['peers']
    read_all = readers.map if readers is not None and len(peers) >= 8 else map
    candidates = [row for row in read_all(read_position, peers) if row is not None]
    if 'session' in roster:
        try:
            if read_private(directory/'roster.json', 8192) != roster:
                return dict(enabled=True, peers=[], positions=[])
        except (OSError, ValueError, RecursionError):
            return dict(enabled=True, peers=[], positions=[])
    # An atomic replacement can occur after the request starts. Use one
    # cutoff after all reads so a new fix is not mistaken for a future one,
    # and a fix that expired while we were reading is never returned.
    # Age already includes these reads. Only credit whole milliseconds
    # before the cutoff, never serialization, queued work or delivery.
    if timing_headers is not None:
        before = time.perf_counter_ns()
    now = time.time_ns() // 1_000_000
    if timing_headers is not None:
        after = time.perf_counter_ns()
        timing_headers['X-Studio-Map-Read-Ms'] = str((before - started) // 1_000_000)
        timing_headers['X-Studio-Map-Sample-Ms'] = str(now)
        # Round outwards. Consecutive snapshots can then bound the shortest
        # elapsed time between wall samples even if this thread was paused.
        timing_headers['X-Studio-Map-Tick-Ms'] = (
            f'{before // 1_000_000}-{(after + 999_999) // 1_000_000}')
        if 'session' in roster:
            # Never carry a last-known marker across receiver restarts. Derive
            # the generation only after the second roster read has matched.
            tag = ('studio-map-view/' + roster['session']).encode('ascii')
            timing_headers['X-Studio-Map-Generation'] = hashlib.sha256(tag).hexdigest()[:32]
    for peer, lat, lon, fix, received in candidates:
        if now-5000 < fix <= received <= now:
            result['positions'].append(dict(peer=peer, lat=lat, lon=lon, fix_ms=fix, age=now-fix))
    return result


class LocalServer(http.server.ThreadingHTTPServer):
    map_readers = None

    def __init__(self, *args, **kwargs):
        self.slots = threading.BoundedSemaphore(32)
        super().__init__(*args, **kwargs)

    def server_close(self):
        super().server_close()
        if self.map_readers is not None:
            self.map_readers.shutdown(cancel_futures=True)

    def process_request(self, request, address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()


class Handler(http.server.BaseHTTPRequestHandler):
    timeout = 10
    server_version = 'RNodeStudio'

    def do_GET(self):
        # Refuse other Host names so a DNS-rebinding page cannot drive this server.
        if self.headers.get('Host', '') not in self.server.allowed_hosts:
            return self._reply(421, b'Misdirected request', 'text/plain')
        path = self.path.split('?', 1)[0]
        if path in ('/', '/index.html'):
            page = PAGE.read_bytes()
            fingerprint = hashlib.sha256(page).hexdigest()[:12]
            headers = {'Content-Security-Policy': CSP, 'Server-Timing': 'studio-html-' + fingerprint}
            if self.server.log_dir is not None:
                # Navigation timing exposes this flag without changing the release HTML.
                headers['Server-Timing'] += ', rnode-bench'
            return self._reply(200, page, 'text/html; charset=utf-8', headers)
        if path == '/map/positions':
            if (self.headers.get('X-Studio-Map') != '1' or
                    self.headers.get('Sec-Fetch-Site', 'same-origin') != 'same-origin' or
                    self.headers.get('Origin', 'http://' + self.headers['Host']) != 'http://' + self.headers['Host']):
                return self._reply(403, b'Forbidden', 'text/plain')
            try:
                headers = {}
                snapshot = map_snapshot(self.server.map_dir, self.server.map_readers, timing_headers=headers)
            except (RuntimeError, CancelledError):
                # A simultaneous server close can cancel queued reads.
                return self._reply(503, b'Map unavailable', 'text/plain')
            data = json.dumps(snapshot, allow_nan=False).encode()
            return self._reply(200, data, 'application/json', headers)
        match = ASSET.match(path)
        if match:
            return self._proxy(*match.groups())
        self._reply(404, b'Not found', 'text/plain')

    def _reject_post(self, code, body):
        self._reply(code, body, 'text/plain')
        # Closing with unread bytes can reset the connection on Windows and
        # lose the HTTP error. Discard only bounded bytes after replying.
        self.close_connection = True
        try:
            remaining = min(int(self.headers.get('Content-Length', '0')), MAX_LOG_POST)
            deadline = time.monotonic() + 0.25
            while remaining > 0:
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                self.connection.settimeout(left)
                chunk = self.rfile.read1(min(remaining, 16384))
                if not chunk:
                    break
                remaining -= len(chunk)
        except (ValueError, OSError):
            pass

    def do_POST(self):
        # Bench log from the page's real-USB sessions. Origin must be this server, so another
        # site open in the browser cannot write here.
        if (self.headers.get('Host', '') not in self.server.allowed_hosts
                or self.headers.get('Origin') not in self.server.allowed_origins):
            return self._reject_post(403, b'Forbidden')
        if self.path != '/bench/log':
            return self._reject_post(404, b'Not found')
        try:
            length = int(self.headers.get('Content-Length', ''))
        except ValueError:
            return self._reply(411, b'Length required', 'text/plain')
        if not 0 < length <= MAX_LOG_POST:
            return self._reject_post(413, b'Log batch too large')
        try:
            deadline = time.monotonic() + 5
            body = bytearray()
            while len(body) < length:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise TimeoutError()
                self.connection.settimeout(left)
                chunk = self.rfile.read1(length - len(body))
                if not chunk:
                    raise ValueError()
                body.extend(chunk)
            entries = json.loads(body)
            if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
                raise ValueError('expected a JSON array of objects')
        except TimeoutError:
            return self._reply(408, b'Upload timeout', 'text/plain')
        except (ValueError, RecursionError):
            return self._reply(400, b'Expected a JSON array of objects', 'text/plain')
        log_dir = self.server.log_dir
        if log_dir is None:
            return self._reply(204, b'', 'text/plain')
        key = self.headers.get('X-Studio-Batch', '')
        if key and not re.fullmatch(r'[a-f0-9-]{36}', key):
            return self._reply(400, b'Invalid batch identifier', 'text/plain')
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
            path = log_dir / f'studio-{datetime.date.today().isoformat()}.jsonl'
            lines = bytearray()
            for entry in entries:
                if entry.get('kind') == 'kiss' and entry.get('op') in PRIVATE_KISS_OPS:
                    entry.update(hex='[redacted]', note='Private payload')
                lines.extend((json.dumps(entry, ensure_ascii=False, allow_nan=False) + '\n').encode())
            with self.server.log_lock:
                if not key or key not in self.server.batches:
                    if ((path.exists() and path.stat().st_size + len(lines) > MAX_DAILY_LOG) or
                            sum(f.stat().st_size for f in log_dir.glob('studio-*.jsonl')) + len(lines) > MAX_TOTAL_LOG):
                        return self._reply(507, b'Log limit reached', 'text/plain')
                    with path.open('ab') as f:
                        f.write(lines)
                    if key:
                        self.server.batches.append(key)
        except (ValueError, RecursionError):
            return self._reply(400, b'Invalid event', 'text/plain')
        except OSError:
            return self._reply(507, b'Log storage error', 'text/plain')
        self._reply(204, b'', 'text/plain')

    def _proxy(self, tag, name):
        request = urllib.request.Request(UPSTREAM.format(tag, name), headers={'User-Agent': 'rnode-studio-proxy'})
        try:
            with urllib.request.urlopen(request, timeout=60) as upstream:
                body = upstream.read(MAX_BYTES + 1)
        except urllib.error.HTTPError as error:
            return self._reply(error.code, f'GitHub returned HTTP {error.code}'.encode(), 'text/plain', proxy=True)
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            return self._reply(502, f'GitHub unreachable: {error}'.encode(), 'text/plain', proxy=True)
        if len(body) > MAX_BYTES:
            return self._reply(502, b'Release file larger than 16 MiB', 'text/plain', proxy=True)
        self._reply(200, body, 'application/zip', proxy=True)

    def _reply(self, code, body, content_type, headers=None, proxy=False):
        self.send_response(code)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        if proxy:
            self.send_header('X-RNode-Proxy', '1')
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        try:
            self.wfile.write(body)
        except ConnectionError:
            # The user may have closed the map or navigated away mid-snapshot.
            self.close_connection = True


def make_server(port, log_dir=None, map_dir=None):
    server = LocalServer(('127.0.0.1', port), Handler)
    port = server.server_port  # OS-assigned port for isolated tests
    server.allowed_hosts = {f'127.0.0.1:{port}', f'localhost:{port}'}
    server.allowed_origins = {'http://' + host for host in server.allowed_hosts}
    server.log_dir = Path(log_dir) if log_dir is not None else None
    server.log_lock = threading.Lock()
    server.batches = deque(maxlen=4096)
    server.map_dir = Path(map_dir).resolve() if map_dir else None
    if server.map_dir is not None:
        server.map_readers = ThreadPoolExecutor(max_workers=8, thread_name_prefix="studio-map")
    return server


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--log-dir', type=Path, help='enable local USB diagnostic logs in this directory')
    parser.add_argument('--map-dir', type=Path, help='private directory shared only with gps_share.py receive')
    args = parser.parse_args()
    with make_server(args.port, args.log_dir, args.map_dir) as server:
        print(f'RNode Studio: http://127.0.0.1:{server.server_port}/   bench log: {args.log_dir or "off"}   (Ctrl+C to stop)', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
