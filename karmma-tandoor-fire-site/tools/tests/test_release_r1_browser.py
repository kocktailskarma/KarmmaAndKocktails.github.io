"""R1: fixes from the release gate (12-03), browser part (items 1, 2, 3, 9, 11, 12, 13).

Needs Playwright and an installed Chrome or Edge (skipped otherwise) and a built site/public/:
    site/.venv/Scripts/python.exe site/tools/build.py --mode preview
    <python with playwright> -m unittest discover -s site/tools/tests -p "test_release_r1_browser.py"
(In this project: studio/.venv/Scripts/python.exe.) KK_PUBLIC=<folder> tests another built copy (the R1
proof runs these tests on the build from before the card: they fail there and pass on the new build).
A local static server on a free port is started and stopped by the test; every other request is blocked.
Smooth scrolling is turned off (reduced motion), so each position is measured after the scroll is done.
"""
import os
import re
import unittest
from pathlib import Path

from test_scroll_browser import _Server, sync_playwright

HERE = Path(__file__).resolve().parent
SITE = HERE.parent.parent
PUBLIC = Path(os.environ.get("KK_PUBLIC") or SITE / "public")
TOL = 1   # px

# "from the page bottom": focus the last focusable control of the page (the bottom bar is left out)
FOCUS_LAST_JS = r"""
() => {
  const all = [...document.querySelectorAll('a[href], button, input, select, textarea, summary')]
    .filter(el => !el.disabled && el.tabIndex >= 0 && el.getClientRects().length && !el.closest('.mbar'));
  const last = all[all.length - 1];
  last.focus();
  return last.outerHTML.slice(0, 80);
}
"""

# item 2: how much of the focused control is under the sticky header and rail (or the bottom bar)
COVER_JS = r"""
() => {
  const el = document.activeElement;
  if (!el || el === document.body) return null;
  if (el.closest('.site-header, .lp-rail, .mbar')) return { skip: true };
  const r = el.getBoundingClientRect();
  const rect = s => { const n = document.querySelector(s); if (!n || getComputedStyle(n).display === 'none') return null; return n.getBoundingClientRect(); };
  const hdr = rect('.site-header'), rail = rect('.lp-rail'), bar = rect('.mbar');
  const railSticky = rail && getComputedStyle(document.querySelector('.lp-rail')).position === 'sticky';
  let topCover = hdr ? hdr.bottom : 0;
  if (railSticky && rail.top <= (hdr ? hdr.bottom : 0) + 1 && rail.width > innerWidth / 2) topCover = Math.max(topCover, rail.bottom);
  const botCover = bar ? bar.top : innerHeight;
  const visTop = Math.max(r.top, topCover), visBot = Math.min(r.bottom, botCover);
  const shown = Math.max(0, visBot - visTop);
  return { label: el.tagName.toLowerCase() + ' "' + (el.innerText || el.getAttribute('aria-label') || '').trim().slice(0, 40) + '"',
           top: Math.round(r.top), bottom: Math.round(r.bottom), topCover: Math.round(topCover), shown, h: r.height };
}
"""


@unittest.skipIf(sync_playwright is None, "Playwright is not installed in this Python")
@unittest.skipUnless((PUBLIC / "index.html").is_file(), "site/public is not built")
class TestReleaseR1Browser(unittest.TestCase):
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

    def page(self, w, h, loc="dallas", **kw):
        ctx = self.browser.new_context(viewport={"width": w, "height": h}, reduced_motion="reduce", **kw)
        ctx.route(re.compile(r"^(?!http://127\.0\.0\.1:%d/).*" % self.server.port), lambda r: r.abort())
        self.addCleanup(ctx.close)
        if loc:   # G3: a stored restaurant choice, so the gateway dialog does not cover the page
            ctx.add_init_script("try { sessionStorage.setItem('kk-loc', '%s'); } catch (e) {}" % loc)
        return ctx.new_page()

    # ------------------------------------------------------------ item 1: bottom bar panels at 400% / 200% zoom
    def test_bar_panels_every_control_comes_into_view(self):
        for (w, h) in ((320, 256), (640, 400)):
            for path in ("/", "/dallas/"):
                # G3: the bar's chooser panels are now the no-choice fallback (with a restaurant chosen the
                # bar holds direct links; on a first visit the dialog is open). Open the page with a choice,
                # then take the choice off <html>: the no-choice bar (the panels) with site.js running
                pg = self.page(w, h)
                pg.goto(self.base + path, wait_until="load")
                pg.evaluate("document.documentElement.removeAttribute('data-kk-loc')")
                n = pg.locator(".mbar details > summary").count()
                self.assertEqual(n, 3, f"{path} {w}x{h}: bar panels")
                for i in range(n):
                    with self.subTest(size=f"{w}x{h}", page=path, panel=i):
                        summary = pg.locator(".mbar details > summary").nth(i)
                        summary.focus()
                        pg.keyboard.press("Enter")
                        pg.wait_for_timeout(100)
                        panel = pg.locator(".mbar details[open] .chooser__panel")
                        self.assertEqual(panel.count(), 1)
                        seen, bad = 0, []
                        for _ in range(20):
                            pg.keyboard.press("Tab")
                            pg.wait_for_timeout(60)
                            r = pg.evaluate("""() => { const el = document.activeElement, p = el.closest('.mbar .chooser__panel');
                              if (!p) return null; const a = el.getBoundingClientRect(), b = p.getBoundingClientRect();
                              const hdr = document.querySelector('.site-header').getBoundingClientRect();
                              return { label: (el.innerText || '').trim().slice(0, 40), top: a.top, bottom: a.bottom,
                                       ptop: Math.max(b.top, 0), pbot: Math.min(b.bottom, innerHeight), panelTop: b.top, hdr: hdr.height }; }""")
                            if r is None:
                                break
                            seen += 1
                            if r["top"] < r["ptop"] - TOL or r["bottom"] > r["pbot"] + TOL or r["top"] < 0 or r["bottom"] > h:
                                bad.append(f'"{r["label"]}" at {r["top"]:.0f} to {r["bottom"]:.0f} (panel shows {r["ptop"]:.0f} to {r["pbot"]:.0f})')
                            if r["panelTop"] < r["hdr"] - TOL:
                                bad.append(f'panel top {r["panelTop"]:.0f} reaches into the header height {r["hdr"]:.0f}')
                        self.assertGreater(seen, 1, "Tab did not move into the panel")
                        self.assertEqual(bad, [], "controls out of view")
                        pg.keyboard.press("Escape")

    # ------------------------------------------------------------ item 2: Shift+Tab on pages with the rail
    def test_shift_tab_never_hides_focus_under_the_rail(self):
        for path in ("/dallas/", "/grapevine/", "/accessibility/"):
            for w in (390, 768):
                with self.subTest(page=path, width=w):
                    pg = self.page(w, 844)
                    pg.goto(self.base + path, wait_until="load")
                    pg.evaluate(FOCUS_LAST_JS)
                    covered, partly, steps = [], [], 0
                    for _ in range(150):
                        pg.keyboard.press("Shift+Tab")
                        r = pg.evaluate(COVER_JS)
                        if r is None or r.get("skip"):
                            if r and pg.evaluate("!!document.activeElement.closest('.lp-rail')"):
                                break      # reached the rail itself: the whole page body was walked
                            continue
                        steps += 1
                        if r["shown"] <= 0:
                            covered.append(f'{r["label"]} at {r["top"]} (bars end at {r["topCover"]})')
                        elif r["shown"] < r["h"] - TOL:
                            partly.append(f'{r["label"]} at {r["top"]} (bars end at {r["topCover"]})')
                    self.assertGreater(steps, 5, "focus did not move")
                    self.assertEqual(covered, [], f"{path} {w}px: focused control fully covered")
                    self.assertEqual(partly, [], f"{path} {w}px: focused control partly covered")

    # ------------------------------------------------------------ item 3: menu category bar under Shift+Tab
    def test_shift_tab_through_category_bar_keeps_link_visible(self):
        for path in ("/menu/dallas/", "/menu/grapevine/"):
            for w in (390, 768):
                with self.subTest(page=path, width=w):
                    pg = self.page(w, 844)
                    pg.goto(self.base + path, wait_until="load")
                    pg.evaluate(FOCUS_LAST_JS)
                    links, bad, inside = 0, [], False
                    for _ in range(260):
                        pg.keyboard.press("Shift+Tab")
                        pg.wait_for_timeout(40)      # the scroll spy runs on the next frame
                        r = pg.evaluate("""() => { const el = document.activeElement, bar = document.querySelector('[data-catbar]');
                          if (!bar || !bar.contains(el)) return null; const a = el.getBoundingClientRect(), b = bar.getBoundingClientRect();
                          return { label: el.innerText.trim(), left: a.left, right: a.right, top: a.top, bottom: a.bottom,
                                   bl: b.left, br: b.right, sl: bar.scrollLeft }; }""")
                        if r is None:
                            if inside:
                                break      # left the bar upwards: every link was visited
                            continue
                        inside = True
                        links += 1
                        if r["left"] < max(r["bl"], 0) - TOL or r["right"] > min(r["br"], w) + TOL or r["top"] < 0 or r["bottom"] > 844:
                            bad.append(f'"{r["label"]}" at x {r["left"]:.0f} to {r["right"]:.0f} (bar {r["bl"]:.0f} to {r["br"]:.0f}, scrollLeft {r["sl"]:.0f})')
                    self.assertGreater(links, 5, "Shift+Tab did not reach the category bar")
                    self.assertEqual(bad, [], f"{path} {w}px: focused category link not fully visible")

    def test_forward_tab_through_category_bar_keeps_link_visible(self):
        for path in ("/menu/dallas/",):
            for w in (390, 768):
                with self.subTest(page=path, width=w):
                    pg = self.page(w, 844)
                    pg.goto(self.base + path, wait_until="load")
                    first = pg.locator("[data-catbar] a").first
                    first.focus()
                    bad, n = [], pg.locator("[data-catbar] a").count()
                    for _ in range(n - 1):
                        pg.keyboard.press("Tab")
                        pg.wait_for_timeout(40)
                        r = pg.evaluate("""() => { const el = document.activeElement, bar = document.querySelector('[data-catbar]');
                          if (!bar.contains(el)) return null; const a = el.getBoundingClientRect(), b = bar.getBoundingClientRect();
                          return { label: el.innerText.trim(), left: a.left, right: a.right, bl: b.left, br: b.right }; }""")
                        if r and (r["left"] < max(r["bl"], 0) - TOL or r["right"] > min(r["br"], w) + TOL):
                            bad.append(f'"{r["label"]}" at x {r["left"]:.0f} to {r["right"]:.0f}')
                    self.assertEqual(bad, [], f"{path} {w}px")

    # ------------------------------------------------------------ item 9: every stop of the date field has the ring
    def test_date_field_every_stop_has_the_ring(self):
        for path in ("/catering/", "/private-events/"):
            for direction in ("Tab", "Shift+Tab"):
                with self.subTest(page=path, direction=direction):
                    pg = self.page(1440, 900)
                    pg.goto(self.base + path, wait_until="load")
                    pg.focus("#e-email" if direction == "Tab" else "#e-guests")
                    stops, bad = 0, []
                    for _ in range(8):
                        pg.keyboard.press(direction)
                        pg.wait_for_timeout(150)
                        r = pg.evaluate("""() => { const el = document.activeElement; const cs = getComputedStyle(el);
                          return { id: el.id, style: cs.outlineStyle, width: cs.outlineWidth }; }""")
                        if r["id"] != "e-date":
                            if stops:
                                break
                            continue
                        stops += 1
                        if r["style"] == "none" or r["width"] != "3px":
                            bad.append(f"stop {stops}: outline {r['style']} {r['width']}")
                    self.assertGreaterEqual(stops, 2, "the date field has its part stops")
                    self.assertEqual(bad, [], f"{path} {direction}: date field stop without the 3 px ring")

    # ------------------------------------------------------------ item 11: text spacing at 320 px
    SPACING = ("* { line-height: 1.5 !important; letter-spacing: .12em !important; word-spacing: .16em !important; }"
               " p { margin-bottom: 2em !important; }")

    def test_text_spacing_at_320(self):
        for path in ("/", "/contact/", "/dallas/", "/grapevine/", "/accessibility/"):
            with self.subTest(page=path):
                pg = self.page(320, 640, bypass_csp=True)
                pg.goto(self.base + path, wait_until="load")
                pg.add_style_tag(content=self.SPACING)
                pg.wait_for_timeout(300)
                r = pg.evaluate(r"""() => {
                  const cut = [];
                  for (const el of document.querySelectorAll('main *')) {
                    if (el.closest('.vh, [aria-hidden="true"]') || el.classList.contains('vh')) continue;
                    const cs = getComputedStyle(el);
                    if (cs.display === 'none') continue;
                    // a box that hides overflow while its own (not decorative) content is wider than it
                    if (/hidden|clip/.test(cs.overflowX) && el.scrollWidth > el.clientWidth + 1 &&
                        ![...el.children].every(c => c.getAttribute('aria-hidden') === 'true' || c.tagName === 'IMG' ||
                                                    c.scrollWidth <= el.clientWidth + 1))
                      cut.push('clipped: ' + el.tagName.toLowerCase() + '.' + [...el.classList].join('.'));
                    const rr = el.getBoundingClientRect();
                    if (el.children.length === 0 && el.textContent.trim() && rr.width && rr.right > innerWidth + 1 &&
                        !el.closest('[class*="track"], .lp-rail, .catbar, .ticker'))
                      cut.push('past the edge: ' + el.tagName.toLowerCase() + '.' + [...el.classList].join('.') + ' "' + el.textContent.trim().slice(0, 30) + '"');
                  }
                  const place = document.querySelector('.place');
                  return { sw: document.documentElement.scrollWidth, cut: [...new Set(cut)],
                           place: place ? getComputedStyle(place).overflowX : null,
                           h1: document.querySelector('h1').getBoundingClientRect().right };
                }""")
                self.assertLessEqual(r["sw"], 320, f"{path}: sideways scroll ({r['sw']} px wide)")
                self.assertEqual(r["cut"], [], path)
                if r["place"] is not None:
                    self.assertEqual(r["place"], "visible", f"{path}: .place hides its overflow")
                self.assertLessEqual(r["h1"], 320 + TOL, f"{path}: h1 runs past the screen")

    # ------------------------------------------------------------ item 12: forced colours
    def test_forced_colors(self):
        pg = self.page(390, 844, forced_colors="active")
        pg.goto(self.base + "/", wait_until="load")
        lh = pg.evaluate("""() => { const t = document.querySelector('.fire-hero__title'), cs = getComputedStyle(t);
          return parseFloat(cs.lineHeight) / parseFloat(cs.fontSize); }""")
        self.assertGreaterEqual(lh, 1.0, "home heading lines overlap (each line's plate covers the line above)")
        pg.goto(self.base + "/menu/dallas/", wait_until="load")
        r = pg.evaluate("""() => { const on = document.querySelector('.seg a[aria-current="page"]'), off = document.querySelector('.seg a:not([aria-current])');
          const a = getComputedStyle(on), b = getComputedStyle(off);
          return { onBg: a.backgroundColor, offBg: b.backgroundColor, onLine: a.textDecorationLine, offLine: b.textDecorationLine }; }""")
        self.assertNotEqual(r["onBg"], r["offBg"], "Grapevine | Dallas switch: the current link looks the same")
        self.assertIn("underline", r["onLine"])
        self.assertNotIn("underline", r["offLine"])
        pg2 = self.page(390, 844)    # normal colours: nothing changes
        pg2.goto(self.base + "/menu/dallas/", wait_until="load")
        self.assertNotIn("underline", pg2.evaluate("getComputedStyle(document.querySelector('.seg a[aria-current=\"page\"]')).textDecorationLine"))

    # ------------------------------------------------------------ item 13: short screens
    def test_short_screen_bars_not_sticky(self):
        for (w, h, want) in ((320, 256, "static"), (640, 400, "static"), (390, 844, "sticky"), (1440, 900, "sticky")):
            with self.subTest(size=f"{w}x{h}"):
                pg = self.page(w, h)
                pg.goto(self.base + "/dallas/", wait_until="load")
                self.assertEqual(pg.evaluate("getComputedStyle(document.querySelector('.lp-rail')).position"), want, "/dallas/ rail")
                pg.goto(self.base + "/menu/dallas/", wait_until="load")
                self.assertEqual(pg.evaluate("getComputedStyle(document.querySelector('.catbar')).position"), want, "menu bar")
                if want == "static":
                    self.assertEqual(pg.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--catbar-h').trim()"), "0px")


if __name__ == "__main__":
    unittest.main()
