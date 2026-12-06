"""Order page in a headless browser (W7b item 11): the remembered location moves to the top with NO layout shift.

order.js runs before the card list is parsed and marks the stored key on <html>; order.css paints that card
first; the DOM move after parsing changes nothing on screen. Measured with a layout-shift observer at
desktop-class sizes (not mobile emulation, where the old build also showed 0) and a phone emulation.

Needs Playwright and an installed Chrome or Edge (skipped otherwise) and a built site/public/:
    site/.venv/Scripts/python.exe site/tools/build.py --mode preview
    <python with playwright> -m unittest discover -s site/tools/tests -p "test_order_browser.py"
"""
import threading
import unittest
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # the client repo's venv has no Playwright
    sync_playwright = None

HERE = Path(__file__).resolve().parent
PUBLIC = HERE.parent.parent / "public"
# (width, height, is_mobile, device_scale_factor): the sizes where the pre-W7b build shifted, plus a phone
SIZES = [(1440, 900, False, 1), (768, 1024, False, 1), (390, 844, False, 1), (390, 800, False, 1),
         (320, 640, False, 1), (390, 844, True, 2)]

INIT = """(function(stored){ try { if (stored) sessionStorage.setItem('kk-loc', stored); else sessionStorage.removeItem('kk-loc'); } catch (e) {}
window.__cls = 0; window.__shifts = [];
new PerformanceObserver(function (l) { l.getEntries().forEach(function (e) {
  if (!e.hadRecentInput) { window.__cls += e.value; window.__shifts.push(e.value); } }); })
  .observe({ type: 'layout-shift', buffered: true });
})(%s);"""

STATE_JS = """() => {
  const list = document.querySelector('[data-order-list]');
  const kids = Array.from(list.children);
  // G3: with a restaurant chosen the other card is display:none (top 0): order only the cards on screen
  const tops = kids.filter(c => c.getClientRects().length > 0).map(c => ({ loc: c.dataset.loc, top: Math.round(c.getBoundingClientRect().top),
                                left: Math.round(c.getBoundingClientRect().left) }));
  tops.sort((a, b) => a.top - b.top || a.left - b.left);
  return { cls: window.__cls, shifts: window.__shifts, domFirst: kids[0].dataset.loc, seenFirst: tops[0].loc,
           shown: tops.length, mark: document.documentElement.getAttribute('data-kk-first') };
}"""


@unittest.skipIf(sync_playwright is None, "Playwright is not installed in this Python")
@unittest.skipUnless((PUBLIC / "order" / "index.html").is_file(), "site/public is not built")
class OrderNoShift(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        class Quiet(SimpleHTTPRequestHandler):
            def log_message(self, *a):
                pass
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=str(PUBLIC)))
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.pw = sync_playwright().start()
        cls.browser = None
        for kw in ({"channel": "chrome"}, {"channel": "msedge"}, {}):
            try:
                cls.browser = cls.pw.chromium.launch(headless=True, **kw)
                break
            except Exception:
                continue
        if cls.browser is None:
            cls.tearDownClass()
            raise unittest.SkipTest("no headless Chrome or Edge")

    @classmethod
    def tearDownClass(cls):
        if getattr(cls, "browser", None):
            cls.browser.close()
        if getattr(cls, "pw", None):
            cls.pw.stop()
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def load(self, stored, w, h, mobile, dsf):
        ctx = self.browser.new_context(viewport={"width": w, "height": h}, is_mobile=mobile, device_scale_factor=dsf)
        self.addCleanup(ctx.close)
        ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(self.base) else r.abort())
        ctx.add_init_script(INIT % ("'%s'" % stored if stored else "null"))
        pg = ctx.new_page()
        pg.goto(self.base + "/order/", wait_until="load")
        pg.wait_for_timeout(600)
        return pg.evaluate(STATE_JS)

    def test_stored_choice_no_layout_shift(self):
        for stored, first in (("dallas", "dallas"), ("grapevine", "grapevine"), (None, "grapevine")):
            for (w, h, mobile, dsf) in SIZES:
                with self.subTest(stored=stored, size=f"{w}x{h}", mobile=mobile):
                    s = self.load(stored, w, h, mobile, dsf)
                    self.assertEqual(s["cls"], 0, f"layout shift {s['shifts']}")
                    self.assertEqual(s["domFirst"], first, "DOM (reading/Tab) order")
                    self.assertEqual(s["seenFirst"], first, "order on screen")
                    self.assertEqual(s["shown"], 1 if stored else 2, "cards on screen (G3: only the chosen one)")

    def test_bad_stored_value_ignored(self):
        s = self.load("x\" onload=\"", 1440, 900, False, 1)
        self.assertIsNone(s["mark"])
        self.assertEqual(s["domFirst"], "grapevine")
        self.assertEqual(s["cls"], 0)


if __name__ == "__main__":
    unittest.main()
