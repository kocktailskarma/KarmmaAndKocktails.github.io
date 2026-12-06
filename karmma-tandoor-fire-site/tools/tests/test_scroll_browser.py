"""Anchor jumps, focus outlines and scroll restoration in a headless browser (W7 round 3).

W7 rounds 1 and 2 used `content-visibility: auto`; it made links to a spot (#id) land in the wrong place,
clipped keyboard focus rings and lost the scroll position on reload / Back. The manager banned the
property (W7 note 12-02 20:00). These tests prove the three behaviours on the location, accessibility,
privacy, contact, menu and catering pages, and a plain test keeps the property out of the CSS.

Browser part needs Playwright and an installed Chrome or Edge (skipped otherwise) and a built site/public/:
    site/.venv/Scripts/python.exe site/tools/build.py --mode preview
    <python with playwright> -m unittest discover -s site/tools/tests -p "test_scroll_browser.py"
(In this project: studio/.venv/Scripts/python.exe.) A local static server on a free port is started and
stopped by the test; it sends `Cache-Control: no-store`, so Back loads the page again from scratch (no
back/forward cache) and the browser has to restore the scroll offset itself. Every non-local request is
blocked.
"""
import json
import os
import re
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
SITE = HERE.parent.parent
PUBLIC = Path(os.environ.get("KK_PUBLIC") or SITE / "public")   # KK_PUBLIC: test another built copy
CSS_SRC = SITE / "src" / "static" / "css"
WIDTHS = (390, 1440)

# page -> in-page links checked (every in-page link of the page except the skip link, unless noted)
JUMP_PAGES = {
    "/dallas/": ["#hours", "#order", "#delivery", "#bar", "#faq"],
    "/grapevine/": ["#hours", "#order", "#delivery", "#bar", "#faq"],
    "/accessibility/": ["#goal", "#known", "#report"],
    "/privacy/": ["#who", "#ordering", "#counting", "#form", "#contact-us", "#changes"],
    "/catering/": ["#trays", "#inquiry"],
    "/menu/dallas/": "all",
    "/menu/grapevine/": "all",
}
# arriving from another page with a #id in the address
ARRIVALS = ["/dallas/#faq", "/grapevine/#bar", "/accessibility/#report", "/privacy/#changes",
            "/catering/#inquiry", "/menu/dallas/#menu-desserts", "/menu/grapevine/#menu-wings"]
# scroll restoration: page, element put 150 px under the top of the screen before reload / Back
RESTORE = [("/dallas/", "#faq"), ("/grapevine/", "#faq"), ("/accessibility/", "#report"),
           ("/privacy/", "#changes"), ("/contact/", "#enquiries"), ("/catering/", "#inquiry"),
           ("/menu/dallas/", "#menu-desserts"), ("/menu/grapevine/", "#menu-breads")]
FOCUS_PAGES = ["/dallas/", "/grapevine/", "/accessibility/", "/privacy/", "/contact/", "/catering/",
               "/menu/dallas/", "/menu/grapevine/"]
MAX_TABS = 80
TOL = 3   # px

# where the target sits after a jump, and where it should sit (its scroll-margin-top plus the page's
# scroll-padding-top, or as far as the page scrolls)
LANDING_JS = r"""
(sel) => {
  const t = document.querySelector(sel);
  const top = t.getBoundingClientRect().top;
  const want = (parseFloat(getComputedStyle(t).scrollMarginTop) || 0) +
               (parseFloat(getComputedStyle(document.documentElement).scrollPaddingTop) || 0);
  const maxY = document.documentElement.scrollHeight - innerHeight;
  return { top: top, want: want, y: scrollY, atBottom: scrollY >= maxY - 2 };
}
"""

# is the focused element's whole outline painted? (no ancestor that clips paint cuts the ring)
FOCUS_JS = r"""
() => {
  const el = document.activeElement;
  if (!el || el === document.body) return null;
  // headless Chrome moves focus into a date field's month/day/year parts without setting :focus on the
  // input (the W7-start build behaves the same); there is no focus style to measure then
  if (!el.matches(':focus')) return null;
  const cs = getComputedStyle(el);
  const w = parseFloat(cs.outlineWidth) || 0, off = parseFloat(cs.outlineOffset) || 0;
  const r = el.getBoundingClientRect();
  const label = el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') + ' "' +
                (el.innerText || el.getAttribute('aria-label') || '').trim().slice(0, 40) + '"';
  if (cs.outlineStyle === 'none' || w === 0 || r.width === 0) return { label, ring: false, clipped: [] };
  const e = w + off;
  const ring = { l: r.left - e, t: r.top - e, rt: r.right + e, b: r.bottom + e };
  const clipped = [];
  for (let a = el.parentElement; a && a !== document.documentElement; a = a.parentElement) {
    const s = getComputedStyle(a);
    const cv = s.contentVisibility || 'visible';
    const paint = /paint|strict|content/.test(s.contain) || (cv !== 'visible');
    const ox = s.overflowX !== 'visible', oy = s.overflowY !== 'visible';
    // a scroll container (a sideways chip bar) clips by design; only paint containment and hidden/clip overflow count
    const scrolls = /auto|scroll/.test(s.overflowX + s.overflowY);
    const b = a.getBoundingClientRect();
    if (scrolls && !paint) {
      // what lies outside a scroll container is hidden by its scrolling, so outer boxes only see the rest
      if (/auto|scroll/.test(s.overflowX)) { ring.l = Math.max(ring.l, b.left); ring.rt = Math.min(ring.rt, b.right); }
      if (/auto|scroll/.test(s.overflowY)) { ring.t = Math.max(ring.t, b.top); ring.b = Math.min(ring.b, b.bottom); }
      continue;
    }
    if (!(paint || ox || oy)) continue;
    const bl = parseFloat(s.borderLeftWidth), bt = parseFloat(s.borderTopWidth);
    const br = parseFloat(s.borderRightWidth), bb = parseFloat(s.borderBottomWidth);
    const box = { l: b.left + bl, t: b.top + bt, rt: b.right - br, b: b.bottom - bb };
    const cutX = (paint || ox) && (ring.l < box.l - 0.5 || ring.rt > box.rt + 0.5);
    const cutY = (paint || oy) && (ring.t < box.t - 0.5 || ring.b > box.b + 0.5);
    if (cutX || cutY) clipped.push(a.tagName.toLowerCase() + '.' + [...a.classList].join('.') + ' (' + s.contain + ' / ' + cv + ' / ' + s.overflowX + ' ' + s.overflowY + ')');
  }
  return { label, ring: true, clipped };
}
"""


class TestNoContentVisibility(unittest.TestCase):
    """Manager decision 12-02: `content-visibility` (and its `contain-intrinsic-size`) is banned on this site."""

    def test_css_sources_do_not_use_content_visibility(self):
        found = []
        for f in sorted(CSS_SRC.glob("*.css")):
            text = re.sub(r"/\*.*?\*/", "", f.read_text(encoding="utf-8"), flags=re.S)
            for prop in ("content-visibility", "contain-intrinsic-size", "contain-intrinsic-"):
                if prop in text:
                    found.append(f"{f.name}: {prop}")
        self.assertEqual(found, [])


class _Server:
    def __init__(self, root):
        class H(SimpleHTTPRequestHandler):
            def end_headers(self):
                self.send_header("Cache-Control", "no-store")
                super().end_headers()

            def log_message(self, *a):
                pass

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), partial(H, directory=str(root)))
        self.port = self.srv.server_address[1]
        self.t = threading.Thread(target=self.srv.serve_forever, daemon=True)

    def __enter__(self):
        self.t.start()
        return self

    def __exit__(self, *a):
        self.srv.shutdown()
        self.srv.server_close()


@unittest.skipIf(sync_playwright is None, "Playwright is not installed in this Python")
@unittest.skipUnless((PUBLIC / "index.html").is_file(), "site/public is not built")
class TestScrollBrowser(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = _Server(PUBLIC).__enter__()
        cls.base = f"http://127.0.0.1:{cls.server.port}"
        cls.pw = sync_playwright().start()
        cls.browser = None
        for channel in ("chrome", "msedge"):
            try:
                cls.browser = cls.pw.chromium.launch(channel=channel, headless=True)
                break
            except Exception:
                continue
        if cls.browser is None:
            cls.pw.stop()
            cls.server.__exit__()
            raise unittest.SkipTest("no installed Chrome or Edge")

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()
        cls.server.__exit__()

    def page(self, width, reduced=False):
        ctx = self.browser.new_context(viewport={"width": width, "height": 844 if width < 768 else 900},
                                       reduced_motion="reduce" if reduced else "no-preference")
        ctx.route(re.compile(r"^(?!http://127\.0\.0\.1:%d/).*" % self.server.port), lambda r: r.abort())
        self.addCleanup(ctx.close)
        # G3: a stored restaurant choice, so the gateway dialog does not cover the page (the in-page links and
        # targets used here are not restaurant-specific; the restaurant pages choose themselves)
        ctx.add_init_script("try { sessionStorage.setItem('kk-loc', 'dallas'); } catch (e) {}")
        return ctx.new_page()

    def settle(self, pg, ms=6000):
        """Wait until the scroll position has stopped moving (smooth scrolling)."""
        last, still = None, 0
        for _ in range(ms // 100):
            y = pg.evaluate("scrollY")
            still = still + 1 if y == last else 0
            if still >= 4:
                return
            last = y
            pg.wait_for_timeout(100)

    def assert_landed(self, pg, sel, where):
        r = pg.evaluate(LANDING_JS, sel)
        ok = abs(r["top"] - r["want"]) <= TOL or (r["atBottom"] and r["top"] > r["want"] - TOL)
        self.assertTrue(ok, f"{where}: {sel} top {r['top']:.0f}px, want {r['want']:.0f}px (scrollY {r['y']:.0f}, "
                            f"at bottom {r['atBottom']})")

    def test_in_page_links_land_on_target(self):
        for path, links in JUMP_PAGES.items():
            for w in WIDTHS:
                for reduced in (False, True):
                    with self.subTest(page=path, width=w, reduced_motion=reduced):
                        pg = self.page(w, reduced)
                        pg.goto(self.base + path, wait_until="load")
                        hrefs = links if links != "all" else pg.evaluate(
                            "[...new Set([...document.querySelectorAll('main a[href^=\"#menu-\"]')]"
                            ".map(a => a.getAttribute('href')))]")
                        self.assertTrue(hrefs, f"{path}: no in-page links found")
                        clicked = 0
                        for h in hrefs:
                            link = pg.locator(f"main a[href='{h}']:visible").first
                            if link.count() == 0:   # the link is in a part only shown at the other width
                                continue
                            link.scroll_into_view_if_needed()
                            link.click()
                            clicked += 1
                            self.settle(pg)
                            self.assert_landed(pg, h, f"{path} at {w}px, click {h}")
                        # W7b: skipping hidden links must never leave a page and width with nothing tested
                        self.assertGreater(clicked, 0, f"{path} at {w}px: no in-page link was visible to click")

    def test_arriving_with_hash_lands_on_target(self):
        for url in ARRIVALS:
            path, h = url.split("#")
            for w in WIDTHS:
                for reduced in (False, True):
                    with self.subTest(url=url, width=w, reduced_motion=reduced):
                        pg = self.page(w, reduced)
                        pg.goto(self.base + "/about/", wait_until="load")
                        pg.goto(self.base + url, wait_until="load")
                        pg.wait_for_timeout(300)
                        self.settle(pg)
                        self.assert_landed(pg, "#" + h, f"{url} at {w}px")

    def _restore(self, how):
        for path, sel in RESTORE:
            for w in WIDTHS:
                with self.subTest(page=path, target=sel, width=w):
                    pg = self.page(w, reduced=True)
                    pg.goto(self.base + path, wait_until="load")
                    for y in range(0, 30000, 700):   # scroll down like a guest
                        pg.evaluate(f"scrollTo(0, {y})")
                        pg.wait_for_timeout(20)
                    pg.evaluate(f"document.querySelector({json.dumps(sel)}).scrollIntoView({{block: 'start'}})")
                    pg.evaluate("scrollBy(0, -150)")
                    pg.wait_for_timeout(300)
                    before = pg.evaluate(f"document.querySelector({json.dumps(sel)}).getBoundingClientRect().top")
                    if how == "reload":
                        # the restaurant is asked again on every reload (the page behind it shows both
                        # restaurants until a choice is made), so the position is not compared here
                        pg.reload(wait_until="load")
                        pg.wait_for_timeout(300)
                        self.assertTrue(pg.locator("#kk-gate").is_visible(),
                                        f"reload {path} at {w}px: the restaurant question did not come back")
                        continue
                    else:
                        pg.goto(self.base + "/about/", wait_until="load")
                        pg.go_back(wait_until="load")
                    pg.wait_for_timeout(800)
                    after = pg.evaluate(f"document.querySelector({json.dumps(sel)}).getBoundingClientRect().top")
                    self.assertLessEqual(abs(after - before), TOL,
                                         f"{how} {path} at {w}px: {sel} was {before:.0f}px from the top, now {after:.0f}px")

    def test_reload_keeps_scroll_position(self):
        self._restore("reload")

    def test_back_keeps_scroll_position(self):
        self._restore("back")

    def test_focus_rings_are_whole(self):
        for path in FOCUS_PAGES:
            for w in WIDTHS:
                with self.subTest(page=path, width=w):
                    pg = self.page(w, reduced=True)
                    pg.goto(self.base + path, wait_until="load")
                    pg.locator("body").click(position={"x": 1, "y": 1})
                    no_ring, cut, seen = [], [], 0
                    for _ in range(MAX_TABS):
                        pg.keyboard.press("Tab")
                        r = pg.evaluate(FOCUS_JS)
                        if r is None:
                            continue
                        if not r["ring"]:   # a date field can report its :focus style a moment after the key press
                            pg.wait_for_timeout(150)
                            r = pg.evaluate(FOCUS_JS) or r
                        seen += 1
                        if not r["ring"]:
                            no_ring.append(r["label"])
                        if r["clipped"]:
                            cut.append(f"{r['label']} cut by {r['clipped']}")
                    self.assertGreater(seen, 3, f"{path}: keyboard focus did not move")
                    self.assertEqual(no_ring, [], f"{path} at {w}px: focused without a visible outline")
                    self.assertEqual(cut, [], f"{path} at {w}px: focus outline clipped")


if __name__ == "__main__":
    unittest.main()
