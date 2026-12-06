"""G3 audit rule (card item 8) in a real browser: for each choice (grapevine, dallas), on every one of the 17
pages at 390 and 1440 px, the VISIBLE text (body innerText, so screen-reader-only .vh text counts too) and the
targets of visible links/buttons name nothing of the other restaurant: city, street, ZIP, phone, tel, email
target, Toast URL, reserve, directions, gift card, Instagram, Facebook, and no link to the other's pages.
Exempt: the switcher and the dialog (they name both by design), /privacy/, /accessibility/ and the 404 page.
A restaurant's own pages (/grapevine/, /dallas/, /menu/<key>/) set their own choice, so they are audited
for their own restaurant only (a stored choice of the other is overridden there: also checked).

Needs Playwright and an installed Chrome or Edge (skipped otherwise) and a built site/public/:
    site/.venv/Scripts/python.exe site/tools/build.py --mode preview
    <python with playwright> -m unittest discover -s site/tools/tests -p "test_gate_browser.py"
"""
import json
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
PUBLIC = SITE / "public"
KEYS = ("grapevine", "dallas")
PAGES = ["/", "/grapevine/", "/dallas/", "/menu/", "/menu/grapevine/", "/menu/dallas/", "/menu/print/", "/order/",
         "/happy-hour/", "/catering/", "/private-events/", "/about/", "/contact/", "/reserve/", "/privacy/",
         "/accessibility/", "/404.html"]
EXEMPT = {"/privacy/", "/accessibility/", "/404.html"}
OWN = {"/grapevine/": "grapevine", "/dallas/": "dallas", "/menu/grapevine/": "grapevine", "/menu/dallas/": "dallas"}
WIDTHS = (390, 1440)

INIT = "try { sessionStorage.setItem('kk-loc', %s); } catch (e) {}"

SCAN_JS = r"""
() => {
  const st = document.createElement('style');
  st.textContent = '[data-kk-gate], [data-kk-switch] { display: none !important; }';
  document.head.appendChild(st);
  const text = document.body.innerText;
  const targets = [];
  for (const el of document.querySelectorAll('a[href], [data-email], [data-tel], [data-copy-text]')) {
    if (el.closest('[data-kk-gate], [data-kk-switch]')) continue;
    if (!el.checkVisibility({checkVisibilityCSS: true})) continue;
    for (const a of ['href', 'data-email', 'data-tel', 'data-copy-text']) {
      const v = el.getAttribute(a);
      if (v) targets.push(v);
    }
  }
  st.remove();
  return {loc: document.documentElement.getAttribute('data-kk-loc'),
          ask: document.documentElement.classList.contains('kk-ask'),
          gateShown: !!document.querySelector('[data-kk-gate]')?.checkVisibility(),
          text, targets};
}
"""


def needles(L):
    links = L.get("links", {})
    vals = [L["street"], L["zip"], L["phone"], L["tel"], L["order_url"], L.get("enquiry_email", "")]
    vals += [links.get(k, "") for k in ("reserve", "directions", "instagram", "instagram_handle", "gift_card",
                                         "facebook", "facebook_name")]
    return [v for v in vals if v]


@unittest.skipIf(sync_playwright is None, "Playwright is not installed in this Python")
@unittest.skipUnless((PUBLIC / "index.html").is_file(), "site/public is not built")
class GateAudit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        class Quiet(SimpleHTTPRequestHandler):
            def log_message(self, *a):
                pass
        cls.locs = json.loads((SITE / "src" / "data" / "locations.json").read_text(encoding="utf-8"))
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

    def scan(self, path, stored, width):
        ctx = self.browser.new_context(viewport={"width": width, "height": 900}, service_workers="block")
        try:
            ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(self.base) else r.abort())
            ctx.add_init_script(INIT % json.dumps(stored))
            pg = ctx.new_page()
            pg.goto(self.base + path, wait_until="load")
            if path == "/menu/":   # the chooser forwards to the chosen menu by script (menu.js)
                pg.wait_for_url("**/menu/%s/" % stored, wait_until="load", timeout=5000)
            pg.wait_for_timeout(150)
            return pg.evaluate(SCAN_JS)
        finally:
            ctx.close()

    def problems(self, path, loc, s):
        other = KEYS[1 - KEYS.index(loc)]
        out = []
        if s["loc"] != loc or s["ask"] or s["gateShown"]:
            out.append("state: data-kk-loc=%r ask=%r gate=%r" % (s["loc"], s["ask"], s["gateShown"]))
        text, targets = s["text"], " ".join(s["targets"])
        for v in needles(self.locs[other]):
            if v in text:
                i = text.index(v)
                out.append("text has %r: ...%s..." % (v, text[max(0, i - 60):i + 40].replace("\n", " | ")))
            if v in targets:
                out.append("link target has %r" % v)
        for t in s["targets"]:
            if re.search(r"(^|/)(menu/)?%s/?$" % other, t.split("?")[0].split("#")[0]):
                out.append("link to the other restaurant's page: %r" % t)
        # the other city by name ("E. Dallas Rd." is a Grapevine street)
        m = re.search(r"%s(?! Rd)" % re.escape(self.locs[other]["city"]), text)
        if m:
            out.append("text names %r: ...%s..." % (self.locs[other]["city"],
                                                   text[max(0, m.start() - 60):m.end() + 40].replace("\n", " | ")))
        if self.locs[loc]["short"] not in text:
            out.append("chosen restaurant %r not named" % self.locs[loc]["short"])
        return out

    def test_visible_page_names_only_the_chosen_restaurant(self):
        failures = []
        for path in PAGES:
            if path in EXEMPT:
                continue
            for loc in KEYS:
                if OWN.get(path, loc) != loc:
                    continue
                for w in WIDTHS:
                    s = self.scan(path, loc, w)
                    failures += ["%s %s %d: %s" % (path, loc, w, p) for p in self.problems(path, loc, s)]
        self.assertEqual(failures, [], "\n" + "\n".join(failures))

    def test_own_page_overrides_a_stored_other_choice(self):
        for path, loc in OWN.items():
            other = KEYS[1 - KEYS.index(loc)]
            with self.subTest(page=path):
                s = self.scan(path, other, 390)
                self.assertEqual(self.problems(path, loc, s), [])

    def test_exempt_pages_open_scoped_without_dialog(self):
        for path in sorted(EXEMPT):
            with self.subTest(page=path):
                s = self.scan(path, "grapevine", 1440)
                self.assertEqual((s["loc"], s["ask"], s["gateShown"]), ("grapevine", False, False))


if __name__ == "__main__":
    unittest.main()
