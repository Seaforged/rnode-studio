"""Optional Studio browser observation of an isolated synthetic map session."""
from contextlib import ExitStack
import importlib.util
import re
import threading

from playwright.sync_api import sync_playwright, expect


class BrowserMap:
    def __init__(self, helper, folder, peer):
        self.errors = []
        self.stack = ExitStack()
        spec = importlib.util.spec_from_file_location("studio_server", helper.with_name("serve.py"))
        serve = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(serve)
        try:
            server = self.stack.enter_context(serve.make_server(0, map_dir=folder))
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            self.stack.callback(worker.join, 4)
            self.stack.callback(server.shutdown)
            play = self.stack.enter_context(sync_playwright())
            browser = play.chromium.launch(channel="chrome", headless=True)
            self.stack.callback(browser.close)
            tab = browser.new_page(viewport={"width": 1280, "height": 940})
            origin = f"http://127.0.0.1:{server.server_port}/"
            # Keep local polling independent of the synchronous runner while
            # it waits for the command. Only external requests are intercepted.
            tab.route(re.compile(r"^https?://(?!" + re.escape(origin.split("//", 1)[1]) + ")"), lambda r: r.abort())
            tab.on("pageerror", lambda _: self.errors.append(True))
            response = tab.goto(origin)
            if response.body() != helper.with_name("index.html").read_bytes():
                raise RuntimeError("wrong Studio page")
            tab.click("#btn-ui-advanced")
            tab.click('[data-adv-tab="gps"]')
            tab.click("#map-jump")
            self.row = tab.locator(f'#map-roster button[title="{peer}"]')
            self.total = tab.locator("#map-total")
            self.plot = tab.locator("#map-plot")
            expect(self.total).to_have_text("0 current · 1 trusted peer", timeout=12000)
            expect(self.row).to_be_disabled()
        except BaseException:
            self.close()
            raise

    def verify(self, coords):
        expect(self.total).to_have_text("1 current · 1 trusted peer", timeout=4000)
        expect(self.row).to_be_enabled()
        lat, lon = coords
        if self.row.locator("span:first-of-type").text_content() != f"{lat/1e7:.6f}°, {lon/1e7:.6f}°":
            raise RuntimeError("location mismatch")
        # Pin fill for a remote source, independent of the text fields.
        return self.marker_visible()

    def marker_visible(self):
        return self.plot.evaluate("""canvas => {
            const {width:w, height:h} = canvas;
            const data = canvas.getContext('2d').getImageData(0,0,w,h).data;
            let count=0;
            for (let n=0; n<data.length; n+=4)
                if (data[n]===118 && data[n+1]===223 && data[n+2]===255) count++;
            return count >= 30;
        }""")

    def expired(self):
        expect(self.total).to_have_text("0 current · 1 trusted peer", timeout=3000)
        expect(self.row).to_be_disabled()
        return not self.errors and not self.marker_visible() and "°" not in self.row.inner_text()

    def close(self):
        self.stack.close()
