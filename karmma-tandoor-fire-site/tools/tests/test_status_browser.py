"""Open-now status in a headless browser (W1a, SCOPE 23-26): status.js against the shared table
test_status_cases.json, the real-data neutral line, the timer rules and focus/accessibility stability.

Needs Playwright and an installed Chrome or Edge (skipped otherwise) and a built site/public/:
    site/.venv/Scripts/python.exe site/tools/build.py --mode preview
    <python with playwright> -m unittest discover -s site/tools/tests -p "test_status_browser.py"
(In this project: studio/.venv/Scripts/python.exe.) A local static server on a free port is started and
stopped by the test; every non-local request is blocked.
"""
import json
import sys
import re
import threading
import unittest
from datetime import datetime
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # the client repo's venv has no Playwright
    sync_playwright = None

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import asset_names  # noqa: E402  (W7 content-hash asset names)
SITE = HERE.parent.parent
PUBLIC = SITE / "public"
CASES = json.loads((HERE / "test_status_cases.json").read_text(encoding="utf-8"))
REAL_LOCS = json.loads((SITE / "src" / "data" / "locations.json").read_text(encoding="utf-8"))
AXE = SITE.parent / "project" / "vendor" / "axe.min.js"
CLAIM_RE = re.compile(r"\b(Open now|Closed|Closing soon)\b")
DAYS = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"]

# records every setInterval call with the calling script, so "no timer" can be proven
INIT_JS = r"""
(() => {
  window.__iv = []; window.__to = [];
  const orig = window.setInterval, origT = window.setTimeout;
  window.setInterval = function (fn, ms) {
    window.__iv.push({ ms: ms, stack: String(new Error().stack || '') });
    return orig.apply(this, arguments);
  };
  // W7b: status.js first waits (setTimeout) for the start of the next minute
  window.setTimeout = function (fn, ms) {
    window.__to.push({ ms: ms, stack: String(new Error().stack || '') });
    return origT.apply(this, arguments);
  };
})();
"""


def minutes(hhmm):
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def kk_data(confirmed):
    """A kk-data.js from the table's fixture, shaped like tools/kk/assets.py js_data()."""
    fx = CASES["fixture"]
    out = {"timeZone": CASES["time_zone"], "locations": {}}
    for loc, L in fx["locations"].items():
        H = fx["hours"][loc]
        rows = {r["day"]: r for r in H["week"]}
        week = []
        for d in DAYS:
            r = rows[d]
            if r.get("closed"):
                week.append(None)
            else:
                c = minutes(r["close"]) + (1440 if r.get("closes_next_day") else 0)
                week.append({"open": minutes(r["open"]), "close": c})
        out["locations"][loc] = {"short": L["short"], "confirmed": bool(confirmed.get(loc)), "phone": L["phone"],
                                 "tel": L["tel"], "week": week, "specialDays": H["special_days"], "happyHour": None}
    return "window.KK_DATA = " + json.dumps(out) + ";\n"


def tree(page):
    """The accessibility tree as text (what a screen reader is given)."""
    return json.dumps(page.accessibility.snapshot(), ensure_ascii=False, sort_keys=True)


def neutral(loc):
    return f"Hours being confirmed. Call {REAL_LOCS[loc]['phone']}."


STATUS_JS = r"""
(loc) => [...document.querySelectorAll('[data-status][data-loc="' + loc + '"]')].map(el => {
  const a = el.querySelector('[data-status-neutral] a[href]');
  const live = el.querySelector('[data-status-live]');
  return { text: el.innerText.replace(/\s+/g, ' ').trim(), role: el.getAttribute('role'),
           tel: a ? a.getAttribute('href') : null, liveHidden: live ? live.hidden : null,
           focusable: el.tabIndex >= 0 || el.hasAttribute('tabindex') };
})
"""


@unittest.skipIf(sync_playwright is None, "Playwright is not installed in this Python")
@unittest.skipUnless((PUBLIC / "index.html").is_file(), "site/public is not built")
class StatusInBrowser(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        class Quiet(SimpleHTTPRequestHandler):
            def log_message(self, *a):
                pass
        handler = partial(Quiet, directory=str(PUBLIC))
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        cls.base = f"http://localhost:{cls.httpd.server_address[1]}"
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.pw = sync_playwright().start()
        cls.browser = None
        errors = []
        for kw in ({"channel": "chrome"}, {"channel": "msedge"}, {}):
            try:
                cls.browser = cls.pw.chromium.launch(headless=True, **kw)
                break
            except Exception as exc:
                errors.append(str(exc).splitlines()[0])
        if cls.browser is None:
            cls.tearDownClass()
            raise unittest.SkipTest("No headless Chrome/Edge: " + " | ".join(errors))

    @classmethod
    def tearDownClass(cls):
        if getattr(cls, "browser", None):
            cls.browser.close()
        if getattr(cls, "pw", None):
            cls.pw.stop()
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def open(self, path, zone, when, data_js=None, loc=None):
        ctx = self.browser.new_context(timezone_id=zone, service_workers="block")
        self.addCleanup(ctx.close)
        if loc:   # G3: a stored restaurant choice (None: first visit, the gateway dialog is open)
            ctx.add_init_script("try { sessionStorage.setItem('kk-loc', '%s'); } catch (e) {}" % loc)
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)

        def route(r):
            u = r.request.url
            if not u.startswith(self.base):
                return r.abort()
            if data_js is not None and asset_names.is_script_path(urlsplit(u).path, "kk-data.js"):
                return r.fulfill(status=200, content_type="application/javascript", body=data_js)
            return r.continue_()
        page.route("**/*", route)
        page.clock.install(time=datetime.fromisoformat(when))
        page.add_init_script(INIT_JS)   # after the fake clock, so it wraps the clock's setInterval
        page.goto(self.base + path, wait_until="load")
        self.addCleanup(lambda: self.assertEqual(errors, [], f"console errors on {path}"))
        return page

    def status_intervals(self, page):
        # W7: the script is served as status.<hash>.js
        return [c for c in page.evaluate("() => window.__iv") if asset_names.script_in_text(c["stack"], "status.js")]

    def status_timeouts(self, page):
        return [c for c in page.evaluate("() => window.__to") if asset_names.script_in_text(c["stack"], "status.js")]

    def test_public_build_has_status_js(self):
        asset_names.built_script(PUBLIC, "status.js")   # W7 hashed name; fails when missing
        site_js = asset_names.built_script(PUBLIC, "site.js").read_text(encoding="utf-8")
        for word in ("setInterval", "Intl.DateTimeFormat", "data-status", "week"):
            self.assertNotIn(word, site_js)

    def test_shared_cases(self):
        """SCOPE 23-26c: every table row, browser clock at `local` in the row's zone."""
        for r in CASES["cases"]:
            with self.subTest(r["id"]):
                page = self.open(f"/{r['loc']}/", r["zone"], r["local"], kk_data({r["loc"]: r["confirmed"]}))
                self.assertEqual(page.evaluate("(l) => KKStatus.at(l).text", r["loc"]), r["expected"])
                lines = page.evaluate(STATUS_JS, r["loc"])
                self.assertTrue(lines, "no status line on the page")
                for ln in lines:
                    self.assertEqual(ln["role"], "status")
                    self.assertFalse(ln["focusable"])
                    if r["confirmed"]:
                        self.assertEqual(ln["text"], r["expected"])
                        self.assertFalse(ln["liveHidden"])
                    else:
                        self.assertEqual(ln["text"], r["expected"])
                        self.assertEqual(ln["tel"], r["tel"])
                        self.assertTrue(ln["liveHidden"])
                self.assertEqual(page.evaluate("() => KKStatus.running()"), bool(r["confirmed"]))
                if not r["confirmed"]:
                    self.assertEqual(self.status_intervals(page), [])
                    self.assertEqual(self.status_timeouts(page), [])
                page.context.close()

    def real_data_js(self, confirmed):
        """The built kk-data.js (real hours) with every location's `confirmed` flag set as given."""
        text = asset_names.built_script(PUBLIC, "kk-data.js").read_text(encoding="utf-8")
        doc = json.loads(text.split("window.KK_DATA = ", 1)[1].rsplit(";", 1)[0])
        for L in doc["locations"].values():
            L["confirmed"] = confirmed
        return "window.KK_DATA = " + json.dumps(doc) + ";\n"

    def test_real_data_is_neutral(self):
        """SCOPE 26a: the real hours with both flags set back to unconfirmed (throwaway kk-data.js; D1 confirmed
        the real data), Saturday 01:30 and Tuesday 09:00 Central, from India."""
        data_js = self.real_data_js(False)
        for when in ("2026-12-05T13:00+05:30", "2026-12-08T20:30+05:30"):
            for path in ("/", "/grapevine/", "/dallas/"):
                with self.subTest(when=when, path=path):
                    page = self.open(path, "Asia/Kolkata", when, data_js)
                    seen = 0
                    for loc in REAL_LOCS:
                        for ln in page.evaluate(STATUS_JS, loc):
                            seen += 1
                            self.assertEqual(ln["text"], neutral(loc))
                            self.assertEqual(ln["tel"], REAL_LOCS[loc]["tel"])
                    self.assertGreater(seen, 0)
                    body = page.evaluate("() => document.body.innerText")
                    self.assertIsNone(CLAIM_RE.search(body), CLAIM_RE.search(body) and CLAIM_RE.search(body).group(0))
                    self.assertIsNone(CLAIM_RE.search(tree(page)))
                    self.assertEqual(self.status_intervals(page), [], "a status timer started for unconfirmed hours")
                    self.assertEqual(self.status_timeouts(page), [], "a status timer started for unconfirmed hours")
                    self.assertFalse(page.evaluate("() => KKStatus.running()"))
                    page.clock.run_for(180000)
                    self.assertIsNone(CLAIM_RE.search(page.evaluate("() => document.body.innerText")))

    def test_real_data_confirmed_status(self):
        """D1: the real (confirmed) data computes a status for both restaurants on home, /grapevine/ and
        /dallas/, Saturday 01:30 and Tuesday 09:00 Central, from India and from Central Time."""
        want = {"sat": "Closing soon · closes at 2:00 AM", "tue": "Closed now · opens today at 11:00 AM"}
        for zone, times in (("Asia/Kolkata", {"sat": "2026-12-05T13:00+05:30", "tue": "2026-12-08T20:30+05:30"}),
                            ("America/Chicago", {"sat": "2026-12-05T01:30-06:00", "tue": "2026-12-08T09:00-06:00"})):
            for day, when in times.items():
                for path in ("/", "/grapevine/", "/dallas/"):
                    with self.subTest(zone=zone, day=day, path=path):
                        page = self.open(path, zone, when)
                        # W7b: a status line per location (home shows both; each location page shows its own)
                        expect = list(REAL_LOCS) if path == "/" else [path.strip("/")]
                        for loc in REAL_LOCS:
                            lines = page.evaluate(STATUS_JS, loc)
                            if loc in expect:
                                self.assertGreater(len(lines), 0, f"no status line for {loc} on {path}")
                            for ln in lines:
                                self.assertEqual(ln["text"], want[day], loc)
                        self.assertTrue(page.evaluate("() => KKStatus.running()"))
                        self.assertNotIn("Hours being confirmed", page.evaluate("() => document.body.innerText"))

    def test_timer_aligned_and_bad_special_day(self):
        """W7b: at 00:59:20 CT the first tick waits 40 s (to 01:00:00), then one 60 s interval; a special day
        with unreadable times never shows "NaN" (the status is left as it is)."""
        page = self.open("/", "Asia/Kolkata", "2026-12-05T12:29:20+05:30", kk_data({"dallas": True}))
        # the fake clock keeps running during page load, so the wait is up to a second or two under 40 s
        waits = [c["ms"] for c in self.status_timeouts(page)]
        self.assertEqual(len(waits), 1)
        self.assertTrue(37000 < waits[0] <= 40000, waits)
        page.clock.run_for(40000)
        self.assertEqual([c["ms"] for c in self.status_intervals(page)], [60000])
        for ln in page.evaluate(STATUS_JS, "dallas"):
            self.assertEqual(ln["text"], "Closing soon · closes at 2:00 AM")   # turned over at 01:00:00 exactly
        page.context.close()
        doc = json.loads(kk_data({"dallas": True}).split("window.KK_DATA = ", 1)[1].rsplit(";", 1)[0])
        # Monday 12-07 closed (special day), Tuesday 12-08 with unreadable times: before W7b the line read
        # "Closed now · opens tomorrow at NaN:NaN AM" on Monday 10:00 CT
        doc["locations"]["dallas"]["specialDays"] += [
            {"date": "2026-12-07", "closed": True},
            {"date": "2026-12-08", "closed": False, "open": "noon", "close": "1x:00", "closes_next_day": False}]
        js = "window.KK_DATA = " + json.dumps(doc) + ";\n"
        for loc_page in ("/", "/dallas/"):
            page = self.open(loc_page, "Asia/Kolkata", "2026-12-07T21:30+05:30", js)
            self.assertIsNone(page.evaluate("() => KKStatus.at('dallas')"))
            body = page.evaluate("() => document.body.innerText")
            self.assertNotIn("NaN", body)
            page.clock.run_for(120000)
            self.assertNotIn("NaN", page.evaluate("() => document.body.innerText"))
            page.context.close()

    def test_mixed_one_confirmed(self):
        """SCOPE 26b/26d (browser part) and the screen reader check: Dallas confirmed, Grapevine not;
        3 timer ticks change only the status text, keep focus and every node.
        G3: run once per stored restaurant choice (with no choice the gateway dialog is open and the page is
        inert); the chosen restaurant's line is the only one shown, the other line is hidden."""
        for loc in ("dallas", "grapevine"):
            with self.subTest(loc=loc):
                self.mixed_one_confirmed(loc)

    def mixed_one_confirmed(self, loc):
        other = "grapevine" if loc == "dallas" else "dallas"
        page = self.open("/", "Asia/Kolkata", "2026-12-05T12:29+05:30", kk_data({"dallas": True}), loc=loc)  # Sat 00:59 CT
        lines = page.evaluate(STATUS_JS, loc)
        self.assertTrue(lines)
        for ln in lines:
            if loc == "dallas":
                self.assertEqual(ln["text"], "Open now · until 2:00 AM")
            else:
                self.assertEqual(ln["text"], neutral("grapevine"))
                self.assertEqual(ln["tel"], REAL_LOCS["grapevine"]["tel"])
        self.assertFalse(page.evaluate("""(l) => [...document.querySelectorAll('[data-status][data-loc="' + l + '"]')]
            .some(el => el.checkVisibility())""", other), f"{other} status shown with {loc} chosen")
        # W7b: first one wait to the start of the next minute (clock at 12:29:00 IST: a full minute), no interval yet
        waits = [c["ms"] for c in self.status_timeouts(page)]   # clock runs during load: just under 60 s
        self.assertEqual(len(waits), 1, "one wait to the next minute")
        self.assertTrue(57000 < waits[0] <= 60000, waits)
        self.assertEqual(self.status_intervals(page), [])
        self.assertTrue(page.evaluate("() => KKStatus.running()"))
        page.evaluate("""(loc) => {
            window.__nodes = [...document.querySelectorAll('[data-status], [data-status] *')];
            const a = document.querySelector('[data-status][data-loc="grapevine"] a[href]');
            const f = loc === 'grapevine' ? a : [...document.querySelectorAll('main a[href]')].find(e => e.checkVisibility());
            f.focus(); window.__focus = f; }""", loc)
        before = tree(page)
        page.clock.run_for(180000)   # 3 ticks: 01:02 CT, 58 minutes before closing
        ivs = self.status_intervals(page)
        self.assertEqual([c["ms"] for c in ivs], [60000], "exactly one status timer, once a minute")
        self.assertEqual(len(self.status_timeouts(page)), 1, "the minute wait runs once")
        after = tree(page)
        if loc == "dallas":
            self.assertIn("Closing soon · closes at 2:00 AM", after)
        self.assertEqual(before.replace("Open now · until 2:00 AM", "Closing soon · closes at 2:00 AM"), after,
                         "only the status text may change in the accessibility tree")
        same = page.evaluate("""() => ({
            nodes: window.__nodes.every(n => document.contains(n)) &&
                   [...document.querySelectorAll('[data-status], [data-status] *')].length === window.__nodes.length,
            focus: document.activeElement === window.__focus })""")
        self.assertTrue(same["nodes"], "a status element was re-created")
        self.assertTrue(same["focus"], "focus moved")
        if loc == "grapevine":
            for ln in page.evaluate(STATUS_JS, "grapevine"):
                self.assertEqual(ln["text"], neutral("grapevine"))
        # paused while the tab is hidden, back when visible
        page.evaluate("""() => { Object.defineProperty(document, 'hidden', { configurable: true, get: () => true });
                                 document.dispatchEvent(new Event('visibilitychange')); }""")
        self.assertFalse(page.evaluate("() => KKStatus.running()"))
        page.evaluate("""() => { Object.defineProperty(document, 'hidden', { configurable: true, get: () => false });
                                 document.dispatchEvent(new Event('visibilitychange')); }""")
        self.assertTrue(page.evaluate("() => KKStatus.running()"))
        if AXE.is_file():
            page.evaluate(AXE.read_text(encoding="utf-8"))
            bad = page.evaluate("""async () => (await axe.run(document, { resultTypes: ['violations'] })).violations
                .filter(v => v.impact === 'serious' || v.impact === 'critical').map(v => v.id)""")
            self.assertEqual(bad, [])
        page.context.close()

if __name__ == "__main__":
    unittest.main()
