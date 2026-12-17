"""64 synthetic identities, real SINGLE packets, real map files and Chrome.

This is an offline software capacity test. It measures neither on-air
concurrency nor range. The only socket is Studio's loopback web server.
Run with Python 3.11, RNS 1.6.2, Playwright and installed Google Chrome.
"""
from contextlib import ExitStack
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

from playwright.sync_api import sync_playwright, expect
import RNS

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "studio"))
import gps_share as gps
import serve


def packet(receiver, sender, epoch, index):
    # Eight rows by eight columns spaced 0.01 degrees, unrelated to the operator.
    lat, lon = 100000 * (index // 8), 100000 * (index % 8)
    frame = gps.FRAME.pack(b"GPS", 1, 0x27, 0, 1, 0, 10, lat, lon, 0, 0, epoch, 10)
    body = sender.hash + frame
    signed = body + sender.sign(b"RNSG\x01" + receiver.hash + body)
    outgoing = RNS.Packet(receiver, signed)
    outgoing.pack()
    assert signed not in outgoing.raw
    return outgoing.raw


def deliver(receiver, raw):
    incoming = RNS.Packet(None, raw)
    assert incoming.unpack()
    assert incoming.destination_type == RNS.Destination.SINGLE
    assert incoming.destination_hash == receiver.hash
    assert receiver.receive(incoming)


def test_burst():
    assert not sys.flags.optimize
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        folder = Path(tmp) / "positions"
        dests = []
        stack.enter_context(patch.object(RNS.Transport, "register_destination", dests.append))
        stack.enter_context(patch.object(RNS.Transport, "STAMP_DESTINATIONS", False))
        stack.enter_context(patch.object(RNS.Identity, "get_ratchet", lambda *_: None))
        stack.enter_context(patch.object(RNS.Packet, "send", side_effect=AssertionError("unexpected send")))
        stack.enter_context(patch.object(RNS.Reticulum, "__init__", side_effect=AssertionError("network")))
        identity = RNS.Identity()
        roster = [RNS.Identity() for _ in range(64)]
        keys = [i.get_public_key() for i in roster]
        outsider = RNS.Identity()
        session = gps.MapSession(folder, [i.hash for i in roster])
        adapter = SimpleNamespace(online=True)
        try:
            gps.receiver(identity, [], adapter, 1, False, session,
                         beacon_keys=keys + [outsider.get_public_key()])
        except gps.Refused:
            pass
        else:
            raise AssertionError("Oversized roster accepted")

        server = stack.enter_context(serve.make_server(0, map_dir=folder))
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        stack.callback(worker.join, 5)
        stack.callback(server.shutdown)
        url = f"http://127.0.0.1:{server.server_port}/"
        browser = stack.enter_context(sync_playwright()).chromium.launch(channel="chrome", headless=True)
        stack.callback(browser.close)
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        errors = []
        page.on("pageerror", lambda err: errors.append(str(err)))
        page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(url) else route.abort())
        page.goto(url)
        page.click("#btn-ui-advanced")
        page.click('[data-adv-tab="gps"]')
        # Record marker centers while preserving the actual canvas draw calls.
        page.evaluate("""() => {
            const c=document.querySelector('#map-plot').getContext('2d');
            const arc=c.arc.bind(c), clear=c.clearRect.bind(c);
            window.centers = [];
            c.clearRect=(...a)=>{window.centers=[]; return clear(...a)};
            c.arc=(x,y,r,...a)=>{if(r===10) window.centers.push([x,y]); return arc(x,y,r,...a)};
        }""")

        def ready(**data):
            assert data["ready"] and len(dests) == 1
            dest = dests[0]
            page.click("#map-toggle")
            total = page.locator("#map-total")
            expect(total).to_have_text("0 current · 64 trusted peers")
            # Isolate the receiver's budget from the cost of emulating 64
            # separate senders on this same CPU. Prepare the synthetic data
            # for a future second and release it only once that second starts.
            epoch = int(time.time()) + 4
            packets = [packet(dest, sender, epoch, i) for i, sender in enumerate(roster)]
            extra = [packet(dest, outsider, epoch, 1), packet(dest, roster[0], epoch, 60)]
            time.sleep(max(0, epoch - time.time()))
            start = time.monotonic()
            print(f"Start age {time.time()-epoch:.3f} s", flush=True)
            for raw in packets:
                deliver(dest, raw)
            # Test a valid signature from an unenrolled identity and a duplicate
            # epoch with a different position. Neither may replace the result.
            for raw in extra:
                deliver(dest, raw)
            rows = serve.map_snapshot(folder)["positions"]
            elapsed = time.monotonic() - start
            print(f"Snapshot {len(rows)}/64 in {elapsed:.3f} s", flush=True)
            assert len(rows) == 64
            actual = {row["peer"]: (row["lat"], row["lon"]) for row in rows}
            assert actual == {id_.hash.hex(): (i//8 / 100, i%8 / 100) for i, id_ in enumerate(roster)}
            expect(total).to_have_text("64 current · 64 trusted peers", timeout=4500)
            expect(page.locator("#map-roster button:enabled")).to_have_count(64)
            page.click("#map-fit")
            page.wait_for_function("new Set(window.centers.map(x=>JSON.stringify(x))).size===64", timeout=3200)
            print(f"64 distinct Chrome markers in {time.monotonic()-start:.3f} s", flush=True)
            expect(total).to_have_text("0 current · 64 trusted peers", timeout=8000)
            expect(page.locator("#map-roster button:enabled")).to_have_count(0)
            assert not serve.map_snapshot(folder)["positions"]
            assert page.evaluate("window.centers.length") == 0
            page.click("#map-toggle")
            expect(page.locator("#map-roster")).to_be_empty()
            assert not errors

        with session.open(), patch.object(gps, "report", ready):
            assert gps.receiver(identity, [], adapter, 18, False, session, beacon_keys=keys) == 64
        assert not list(folder.iterdir())
        print("PASS unknown sender, duplicate epoch, roster cap, expiry and cleanup")


if __name__ == "__main__":
    test_burst()
