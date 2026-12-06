"""Header and mobile bar CSS in a headless browser (W1b rules, saved as a test in W7b).

Under 48em (768 px): the header's Order chooser is display:none (gone from view and from the accessibility
tree; the bar's Order control is the only one), the mobile bar is fixed to the bottom, and both bars are solid
(opaque background, no blur). From 48em: the header's Order chooser shows and the mobile bar is hidden.

Needs Playwright and an installed Chrome or Edge (skipped otherwise) and a built site/public/:
    site/.venv/Scripts/python.exe site/tools/build.py --mode preview
    <python with playwright> -m unittest discover -s site/tools/tests -p "test_bars_browser.py"
"""
import json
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
PAGES = ["/", "/dallas/", "/menu/grapevine/", "/catering/", "/contact/"]
PHONE, WIDE = (320, 390, 767), (768, 1024, 1440)

BARS_JS = r"""
() => {
  const solid = (el) => {
    if (!el) return null;
    const s = getComputedStyle(el);
    const m = s.backgroundColor.match(/rgba?\(([^)]+)\)/);
    const alpha = m ? (m[1].split(/[ ,\/]+/).filter(Boolean)[3] ?? '1') : '0';
    return { bg: s.backgroundColor, alpha: parseFloat(alpha), blur: (s.backdropFilter || 'none') !== 'none' ||
             (s.webkitBackdropFilter || 'none') !== 'none', position: s.position, display: s.display };
  };
  // G3: with a restaurant chosen the header's order control is that restaurant's direct link
  const loc = document.documentElement.getAttribute('data-kk-loc');
  const ho = loc ? document.querySelector('.site-header .btn--order[data-for="' + loc + '"]')
                 : document.querySelector('.site-header .chooser--order');
  const bar = document.querySelector('.mbar');
  const r = bar ? bar.getBoundingClientRect() : null;
  return {
    headerOrder: ho ? { display: getComputedStyle(ho).display, visible: ho.getClientRects().length > 0 } : null,
    barOrder: bar ? bar.querySelectorAll('.chooser--order').length : 0,
    barVisibleOrder: bar ? [...bar.querySelectorAll('.chooser--order, .btn--order')].filter((e) => e.checkVisibility()).length : 0,
    loc,
    header: solid(document.querySelector('.site-header')),
    bar: solid(bar),
    barAtBottom: r ? Math.abs(r.bottom - innerHeight) <= 1 : false,
  };
}
"""


@unittest.skipIf(sync_playwright is None, "Playwright is not installed in this Python")
@unittest.skipUnless((PUBLIC / "index.html").is_file(), "site/public is not built")
class BarsInBrowser(unittest.TestCase):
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

    def state(self, path, width, loc=None):
        ctx = self.browser.new_context(viewport={"width": width, "height": 800})
        self.addCleanup(ctx.close)
        if loc:   # G3: a stored choice (None: first visit, the dialog is open over the page)
            ctx.add_init_script("try { sessionStorage.setItem('kk-loc', '%s'); } catch (e) {}" % loc)
        ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(self.base) else r.abort())
        pg = ctx.new_page()
        pg.goto(self.base + path, wait_until="load")
        pg.evaluate("window.scrollTo(0, 600)")
        return pg, pg.evaluate(BARS_JS)

    @staticmethod
    def cases(widths):
        # G3: no choice (first visit; the restaurant's own pages choose themselves), then each stored choice
        for path in PAGES:
            for w in widths:
                for loc in (None, "dallas", "grapevine"):
                    yield path, w, loc

    def test_phone_widths(self):
        for path, w, loc in self.cases(PHONE):
                with self.subTest(page=path, width=w, loc=loc):
                    pg, s = self.state(path, w, loc)
                    self.assertIsNotNone(s["headerOrder"], "header Order chooser missing from the markup")
                    self.assertEqual(s["headerOrder"]["display"], "none", json.dumps(s))
                    self.assertFalse(s["headerOrder"]["visible"])
                    # gone from the accessibility tree too: no "Order online" summary from the header
                    tree = json.dumps(pg.accessibility.snapshot(root=pg.query_selector(".site-header")) or {})
                    self.assertNotIn("Order online", tree)
                    self.assertEqual(s["barOrder"], 1, "one Order chooser in the bar")
                    self.assertEqual(s["barVisibleOrder"], 1, "one visible Order control in the bar")
                    self.assertEqual(s["bar"]["position"], "fixed")
                    self.assertTrue(s["barAtBottom"], "the bar is not at the bottom of the screen")
                    for name in ("header", "bar"):
                        self.assertEqual(s[name]["alpha"], 1.0, f"{name} background is not solid: {s[name]['bg']}")
                        self.assertFalse(s[name]["blur"], f"{name} uses a backdrop blur")

    def test_wide_widths(self):
        for path, w, loc in self.cases(WIDE):
                with self.subTest(page=path, width=w, loc=loc):
                    _, s = self.state(path, w, loc)
                    self.assertNotEqual(s["headerOrder"]["display"], "none")
                    self.assertTrue(s["headerOrder"]["visible"])
                    self.assertEqual(s["bar"]["display"], "none")
                    self.assertEqual(s["header"]["alpha"], 1.0)


if __name__ == "__main__":
    unittest.main()
