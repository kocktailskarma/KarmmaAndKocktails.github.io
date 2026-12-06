"""Enquiry form on /catering/ (W5, SCOPE F5, checks 30 to 33): enquiry.js against the shared table
test_enquiry_cases.json, the no-script state (no submit path, no request), the after-mailto panel,
the optional handler (success, error, timeout) and accessibility of every state.

The static part (EnquiryMarkup) needs only a built site/public/. The browser part needs Playwright and
an installed Chrome or Edge (skipped otherwise):
    site/.venv/Scripts/python.exe site/tools/build.py --mode preview
    <python with playwright> -m unittest discover -s site/tools/tests -p "test_enquiry_browser.py"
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
from html.parser import HTMLParser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # the client repo's venv has no Playwright
    sync_playwright = None

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import asset_names  # noqa: E402  (W7 content-hash asset names)
SITE = HERE.parent.parent
PUBLIC = SITE / "public"
PAGE = PUBLIC / "catering" / "index.html"
CASES = json.loads((HERE / "test_enquiry_cases.json").read_text(encoding="utf-8"))
LOCS = json.loads((SITE / "src" / "data" / "locations.json").read_text(encoding="utf-8"))
EMAILS = {L["enquiry_email"] for L in LOCS.values()}
AXE = SITE.parent / "project" / "vendor" / "axe.min.js"
PANEL_SENTENCE = "Your enquiry is sent only when you press Send there"
TEXT_FIELDS = ("#e-name", "#e-phone", "#e-email", "#e-date", "#e-guests")


class FormParser(HTMLParser):
    """Collects the enquiry <form> attributes, its controls and every mailto:/tel: link."""

    def __init__(self):
        super().__init__()
        self.form = None
        self.in_form = False
        self.controls = []
        self.links = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form" and a.get("id") == "inquiry-form":
            self.form, self.in_form = a, True
        elif self.in_form and tag in ("button", "input", "select", "textarea"):
            self.controls.append((tag, a))
        if tag == "a" and a.get("href", "").startswith(("mailto:", "tel:")):
            self.links.append(a["href"])

    def handle_endtag(self, tag):
        if tag == "form":
            self.in_form = False


@unittest.skipUnless(PAGE.is_file(), "site/public is not built")
class EnquiryMarkup(unittest.TestCase):
    """Checks 32 and 32a in the built HTML (no browser needed)."""

    @classmethod
    def setUpClass(cls):
        cls.html = PAGE.read_text(encoding="utf-8")
        cls.p = FormParser()
        cls.p.feed(cls.html)

    def test_form_has_no_action_and_no_live_submit(self):
        self.assertIsNotNone(self.p.form, "no #inquiry-form on /catering/")
        self.assertNotIn("action", self.p.form)
        self.assertNotIn("method", self.p.form)
        submits = [a for t, a in self.p.controls
                   if (t == "button" and a.get("type", "submit") == "submit") or (t == "input" and a.get("type") in ("submit", "image"))]
        self.assertEqual(len(submits), 1, "the form needs exactly one submit control")
        self.assertIn("hidden", submits[0])
        self.assertIn("disabled", submits[0])

    def test_contact_block_from_data(self):
        for key, L in LOCS.items():
            self.assertIn(f"mailto:{L['enquiry_email']}", self.p.links, f"no mailto for {key}")
            self.assertIn(L["tel"], self.p.links, f"no tel link for {key}")
            self.assertIn(f">Email {L['short']}</a>", self.html)
        self.assertIn("Please email or call us using the links below.", self.html)

    def test_only_enquiry_addresses_in_mailto(self):
        for href in self.p.links:
            if href.startswith("mailto:"):
                self.assertIn(unquote(href[7:].split("?")[0]), EMAILS)

    def test_old_script_and_hide_logic_gone(self):
        self.assertNotIn("catering.js", self.html)
        self.assertNotIn("data-email-form", self.html)
        self.assertFalse((PUBLIC / "assets" / "js" / "catering.js").exists())
        self.assertFalse((SITE / "src" / "static" / "js" / "catering.js").exists())
        self.assertEqual(len(asset_names.script_tags(self.html, "enquiry.js")), 1)  # W7 hashed name
        self.assertIn("forms.css", asset_names.sheet_parts(self.html, PUBLIC))

    def test_script_writes_text_only(self):
        js = (SITE / "src" / "static" / "js" / "enquiry.js").read_text(encoding="utf-8")
        for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
            self.assertNotIn(bad, js)
        self.assertNotRegex(js, r"@(?!example\.com)[a-z0-9-]+\.(com|net|org)", "no address may be written in the script")
        self.assertNotIn("thank you for your enquiry", js.lower())

    def test_no_sent_claim_in_page(self):
        text = re.sub(r"<[^>]+>", " ", self.html)
        self.assertIsNone(re.search(r"\bsent\b", text, re.I))
        self.assertNotIn("thank you for your enquiry", text.lower())


@unittest.skipIf(sync_playwright is None, "Playwright is not installed in this Python")
@unittest.skipUnless(PAGE.is_file(), "site/public is not built")
class EnquiryInBrowser(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.log = []
        log = cls.log

        class Logged(SimpleHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def log_request(self, code="-", size="-"):
                log.append(self.requestline)
        handler = partial(Logged, directory=str(PUBLIC))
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
        cls.axe_src = AXE.read_text(encoding="utf-8") if AXE.is_file() else None

    @classmethod
    def tearDownClass(cls):
        if getattr(cls, "browser", None):
            cls.browser.close()
        if getattr(cls, "pw", None):
            cls.pw.stop()
        cls.httpd.shutdown()
        cls.httpd.server_close()

    # ------------------------------------------------------------------ helpers
    def open(self, zone="America/Chicago", when=None, js=True, endpoint=None, stub=None, query="", no_enquiry_js=False, axe=False,
             loc=None):
        """Open /catering/. `endpoint` rewrites data-endpoint; `stub(route)` answers requests to it.
        `no_enquiry_js` serves an empty enquiry.js (the no-script form state, with axe still able to run)."""
        # W7b: `axe=True` (only the three tests that run axe) opens the context with bypass_csp, so the test can
        # inject axe as an inline script; the site's own CSP is unchanged and every other test runs under it
        ctx = self.browser.new_context(timezone_id=zone, service_workers="block", java_script_enabled=js,
                                       viewport={"width": 1280, "height": 900}, bypass_csp=axe)
        self.addCleanup(ctx.close)
        if loc:   # G3: a stored restaurant choice (None: first visit, the gateway dialog is open over the page)
            ctx.add_init_script("try { sessionStorage.setItem('kk-loc', '%s'); } catch (e) {}" % loc)
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append(m.text)
                if m.type == "error" and not (endpoint and m.text.startswith("Failed to load resource")) else None)

        def route(r):
            u = r.request.url
            if endpoint and u.startswith(self.base + "/__enquiry-stub"):
                return stub(r)
            if not u.startswith(self.base):
                return r.abort()
            if no_enquiry_js and asset_names.is_script_path(urlsplit(u).path, "enquiry.js"):
                return r.fulfill(status=200, content_type="application/javascript", body="")
            if endpoint and urlsplit(u).path == "/catering/":
                html = PAGE.read_text(encoding="utf-8").replace('data-endpoint=""', f'data-endpoint="{endpoint}"')
                return r.fulfill(status=200, content_type="text/html; charset=utf-8", body=html)
            return r.continue_()
        page.route("**/*", route)
        if when:
            page.clock.install(time=datetime.fromisoformat(when))
        if js:
            page.add_init_script("window.__went = [];")
        page.goto(self.base + "/catering/" + query, wait_until="load")
        if js and not no_enquiry_js:
            page.evaluate("() => { KKEnquiry.go = (h) => window.__went.push(h); }")
        self.addCleanup(lambda: self.assertEqual(errors, [], "console errors on /catering/"))
        return page

    def fill(self, page, fields, location="dallas"):
        f = dict(fields)
        if f.get("type"):
            page.check(f'input[name="type"][value="{f["type"]}"]')
        if location:
            radio = page.locator(f'input[name="location"][value="{location}"]')
            if radio.is_visible():
                radio.check()
            else:   # G3: a restaurant is chosen: the question is hidden and the form preselects that restaurant
                self.assertTrue(radio.is_checked(), f"{location} not preselected")
        for name in ("name", "phone", "email", "date", "guests", "message"):
            if f.get(name):
                page.fill(f'[name="{name}"]', f[name])

    def axe(self, page, label):
        if not self.axe_src:
            self.skipTest("project/vendor/axe.min.js missing")
        page.add_script_tag(content=self.axe_src)
        res = page.evaluate("async () => (await axe.run(document, {resultTypes: ['violations']})).violations"
                            ".filter(v => v.impact === 'serious' || v.impact === 'critical')"
                            ".map(v => v.id + ': ' + v.nodes.map(n => n.target.join(' ')).join(', '))")
        self.assertEqual(res, [], f"axe serious/critical in state {label}")

    def went(self, page):
        return page.evaluate("() => window.__went")

    def body_text(self, page):
        return page.evaluate("() => document.body.innerText")

    # ------------------------------------------------------------------ table
    def test_today_in_central_time(self):
        for c in CASES["today_cases"]:
            with self.subTest(c["id"]):
                self.assertEqual(datetime.fromisoformat(c["local"]), datetime.fromisoformat(c["central"]))
                page = self.open(zone=c["zone"], when=c["local"])
                self.assertEqual(page.evaluate("() => KKEnquiry.today('America/Chicago')"), c["today"])
                self.assertEqual(page.get_attribute("#e-date", "min"), c["today"])
                page.context.close()

    def test_date_and_field_rules(self):
        base = dict(CASES["valid_fields"], location="dallas")
        for c in CASES["date_cases"]:
            with self.subTest(c["id"]):
                page = self.open(zone=c["zone"], when=c["local"])
                v = dict(base, date=c["date"])
                err = page.evaluate("(v) => KKEnquiry.validate(v, KKEnquiry.today('America/Chicago'))", v)
                self.assertEqual(err.get("date", ""), c["error"])
                page.context.close()
        page = self.open(when="2026-12-01T12:00:00-06:00")
        for c in CASES["field_cases"]:
            with self.subTest(c["id"]):
                v = dict(base, **c["change"])
                err = page.evaluate("(v) => KKEnquiry.validate(v, '2026-12-01')", v)
                if c["field"]:
                    self.assertEqual(err.get(c["field"]), c["error"])
                else:
                    self.assertEqual(err, {})

    def test_mailto_per_location(self):
        """Check 31: mailto to the chosen location's enquiry_email, subject and URL-encoded body."""
        for c in CASES["subject_cases"]:
            with self.subTest(c["subject"]):
                page = self.open(when="2026-12-01T12:00:00-06:00", loc=c["location"])
                f = dict(CASES["valid_fields"], type=c["type"], date=c["date"])
                self.fill(page, f, c["location"])
                page.click("button[type=submit]")
                went = self.went(page)
                self.assertEqual(len(went), 1)
                u = urlsplit(went[0])
                self.assertEqual(u.scheme, "mailto")
                self.assertEqual(u.path, LOCS[c["location"]]["enquiry_email"])
                q = parse_qs(u.query)
                self.assertEqual(q["subject"], [c["subject"]])
                body = q["body"][0]
                for k in ("name", "phone", "guests", "message"):
                    self.assertIn(f[k], body)
                self.assertNotIn(" ", u.query, "subject and body must be URL-encoded")
                page.context.close()

    # ------------------------------------------------------------------ states
    def test_no_script_state(self):
        """Check 32a: no visible or enabled submit; Enter in every field sends nothing and navigates nowhere."""
        page = self.open(js=False)
        url = page.url
        btn = page.locator("#inquiry-form button[type=submit]")
        self.assertEqual(btn.count(), 1)
        self.assertFalse(btn.is_visible())
        self.assertTrue(btn.is_disabled())
        self.assertIsNone(page.get_attribute("#inquiry-form", "action"))
        self.assertTrue(page.locator("[data-enq-nojs]").is_visible())
        self.assertTrue(page.locator(".enq-contact").is_visible())
        for key in LOCS:
            self.assertTrue(page.locator(f'.enq-contact a[href="{LOCS[key]["tel"]}"]').is_visible())
        requests, navs = [], []
        page.on("request", lambda r: requests.append(r.url))
        page.on("framenavigated", lambda fr: navs.append(fr.url))
        before = len(self.log)
        m = CASES["markers"]
        page.check('input[name="type"][value="event"]')
        page.check('input[name="location"][value="grapevine"]')
        for name, value in m.items():
            page.fill(f'[name="{name}"]', value)
        for sel in TEXT_FIELDS:
            page.focus(sel)
            page.keyboard.press("Enter")
        page.wait_for_timeout(600)
        self.assertEqual(requests, [], "a request was made without scripts")
        self.assertEqual(navs, [], "the page navigated without scripts")
        self.assertEqual(page.url, url)
        new_lines = self.log[before:]
        for line in new_lines:
            for word in list(m.values()) + ["name=", "phone=", "email=", "guests=", "message=", "location="]:
                self.assertNotIn(word, line)
        # axe needs scripts: the same form state with enquiry.js left out
        page2 = self.open(no_enquiry_js=True, axe=True)
        self.assertFalse(page2.locator("#inquiry-form button[type=submit]").is_visible())
        self.assertTrue(page2.locator("[data-enq-nojs]").is_visible())
        self.axe(page2, "no script")

    def test_errors_focus_first_and_axe(self):
        page = self.open(when="2026-12-01T12:00:00-06:00", axe=True, loc="dallas")
        self.assertFalse(page.locator("[data-enq-nojs]").is_visible())
        self.assertTrue(page.locator("#inquiry-form button[type=submit]").is_enabled())
        self.axe(page, "form")
        page.fill("#e-name", "A")
        page.click("button[type=submit]")
        self.assertEqual(page.evaluate("() => document.activeElement.name"), "type")
        self.assertEqual(page.get_attribute('input[name="type"][value="catering"]', "aria-invalid"), "true")
        self.assertEqual(page.text_content("#e-name-err"), "Enter your name.")
        self.assertIn("e-name-err", page.get_attribute("#e-name", "aria-describedby"))
        self.assertEqual(self.went(page), [])
        self.assertTrue(page.locator(".enq-contact").is_visible())
        self.axe(page, "errors")

    def test_panel_after_mailto(self):
        """Check 30a: panel text, address, copy button, phone link, focus; no other 'sent'."""
        page = self.open(when="2026-12-01T12:00:00-06:00", axe=True, loc="grapevine")
        self.fill(page, CASES["valid_fields"], "grapevine")
        page.click("button[type=submit]")
        L = LOCS["grapevine"]
        panel = page.locator(".enq-panel")
        self.assertTrue(panel.is_visible())
        text = panel.inner_text()
        self.assertIn(PANEL_SENTENCE, text)
        self.assertIn("Your email app should open.", text)
        self.assertEqual(page.text_content("[data-enq-address]"), L["enquiry_email"])
        self.assertTrue(page.locator(".enq-panel__copy").is_visible())
        self.assertEqual(page.get_attribute(".enq-panel__tel", "href"), L["tel"])
        self.assertEqual(page.evaluate("() => document.activeElement.id"), "enq-panel-title")
        body = self.body_text(page)
        self.assertEqual(len(re.findall(r"\bsent\b", body, re.I)), 1, "'sent' outside the panel sentence")
        self.assertNotIn("thank you for your enquiry", body.lower())
        self.assertTrue(page.locator(".enq-contact").is_visible())
        self.assertTrue(page.locator("#inquiry-form").is_visible())
        self.axe(page, "panel")
        page.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=self.base)
        page.click(".enq-panel__copy")
        page.wait_for_function("() => document.getElementById('enq-copy-note').textContent !== ''")
        self.assertEqual(page.evaluate("() => navigator.clipboard.readText()"), L["enquiry_email"])
        page.wait_for_timeout(1500)
        self.assertTrue(panel.is_visible(), "the panel must stay until closed")
        page.click(".enq-panel__close")
        self.assertEqual(page.locator(".enq-panel").count(), 0)
        self.assertEqual(page.evaluate("() => document.activeElement.type"), "submit")

    def test_keyboard_only(self):
        # G3: Dallas stored (the second restaurant): the location question is hidden and preselected, so Tab
        # goes from the type group straight to the name (without a choice the gateway dialog is open)
        page = self.open(when="2026-12-01T12:00:00-06:00", loc="dallas")
        page.focus('input[name="type"][value="catering"]')
        page.keyboard.press("Space")
        page.keyboard.press("Tab")
        self.assertEqual(page.evaluate("() => document.activeElement.name"), "name")
        page.keyboard.type("Key Board")
        page.keyboard.press("Tab")
        page.keyboard.type("2145550100")
        page.keyboard.press("Tab")
        page.keyboard.press("Tab")                 # empty email, to the date
        page.keyboard.type("12202026")
        for _ in range(4):                         # Tab may first walk the date's own month/day/year parts
            page.keyboard.press("Tab")
            if page.evaluate("() => document.activeElement.id") != "e-date":
                break
        self.assertEqual(page.evaluate("() => document.activeElement.id"), "e-guests")
        page.keyboard.type("12")
        page.keyboard.press("Tab")
        page.keyboard.press("Tab")                 # past the message, to the button
        self.assertEqual(page.evaluate("() => document.activeElement.type"), "submit")
        page.keyboard.press("Enter")
        self.assertEqual(page.evaluate("() => document.activeElement.id"), "enq-panel-title")
        went = self.went(page)
        self.assertEqual(len(went), 1)
        loc = page.evaluate("() => document.querySelector('input[name=location]:checked').value")
        self.assertEqual(loc, "dallas")
        self.assertEqual(urlsplit(went[0]).path, LOCS[loc]["enquiry_email"])
        self.assertIn("2026-12-20", unquote(went[0]))
        page.keyboard.press("Tab")
        page.keyboard.press("Tab")
        page.keyboard.press("Tab")
        self.assertIn("enq-panel__close", page.evaluate("() => document.activeElement.className"))
        page.keyboard.press("Enter")
        self.assertEqual(page.locator(".enq-panel").count(), 0)

    def test_location_from_query(self):
        page = self.open(when="2026-12-01T12:00:00-06:00", query="?loc=grapevine")
        self.assertTrue(page.is_checked('input[name="location"][value="grapevine"]'))

    # ------------------------------------------------------------------ optional handler
    def run_handler(self, stub, wait_ms=0):
        page = self.open(when="2026-12-01T12:00:00-06:00", endpoint="/__enquiry-stub", stub=stub, loc="dallas")
        posted = []
        page.on("request", lambda r: posted.append((r.method, r.post_data)) if "__enquiry-stub" in r.url else None)
        self.fill(page, CASES["valid_fields"], "dallas")
        page.click("button[type=submit]")
        if wait_ms:
            page.wait_for_timeout(300)
            page.clock.run_for(wait_ms)
        page.wait_for_function("() => { const s = document.querySelector('[data-enq-status]'); "
                               "return s && !s.hidden && !/^Sending/.test(s.textContent); }", timeout=15000)
        self.assertEqual(len(posted), 1)
        self.assertEqual(posted[0][0], "POST")
        self.assertEqual(json.loads(posted[0][1])["location"], "dallas")
        return page

    def assert_not_sent(self, page):
        status = page.text_content("[data-enq-status]")
        self.assertIn("We could not send it.", status)
        self.assertNotRegex(status, r"\bSent\b")
        self.assertTrue(page.locator(".enq-panel").is_visible())
        self.assertEqual(urlsplit(self.went(page)[0]).path, LOCS["dallas"]["enquiry_email"])

    def test_handler_success(self):
        page = self.run_handler(lambda r: r.fulfill(status=200, content_type="application/json", body='{"ok":true}'))
        self.assertTrue(page.text_content("[data-enq-status]").startswith("Sent."))
        self.assertEqual(self.went(page), [])
        self.assertEqual(page.locator(".enq-panel").count(), 0)

    def test_handler_500(self):
        self.assert_not_sent(self.run_handler(lambda r: r.fulfill(status=500, body="error")))

    def test_handler_ok_false(self):
        self.assert_not_sent(self.run_handler(lambda r: r.fulfill(status=200, content_type="application/json", body='{"ok":false}')))

    def test_handler_never_answers(self):
        self.assert_not_sent(self.run_handler(lambda r: None, wait_ms=10500))


if __name__ == "__main__":
    unittest.main()
