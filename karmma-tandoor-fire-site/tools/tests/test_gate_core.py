"""G3 restaurant gateway, core and shell (builder A): the early script contract, the hiding rule, the dialog
markup, the switcher, the single-restaurant header / bottom bar / footer and the page-location meta tag.
DOM level (rendered HTML), no browser. The early script's logic runs in node when node is installed."""
import copy
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parent.parent
SITE = TOOLS.parent
sys.path.insert(0, str(TOOLS))

import build  # noqa: E402
from kk import pages, render  # noqa: E402
from kk.data import load_all  # noqa: E402

DATA_DIR = SITE / "src" / "data"
LOCS = ("grapevine", "dallas")
LOC_PAGES = {"grapevine/index.html": "grapevine", "dallas/index.html": "dallas",
             "menu/grapevine/index.html": "grapevine", "menu/dallas/index.html": "dallas"}


def render_all(data, mode):
    tmp = Path(tempfile.mkdtemp(prefix="kk-g3a-"))
    try:
        pages_doc = pages.load_pages(DATA_DIR / "pages.json")
        build.render_pages(SITE, data, pages_doc, mode, tmp)
        return {p.relative_to(tmp).as_posix(): p.read_text(encoding="utf-8") for p in tmp.rglob("*.html")}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def part(h, start, end):
    return h.split(start, 1)[1].split(end, 1)[0]


class Core(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = copy.deepcopy(load_all(DATA_DIR))
        cls.html = render_all(cls.data, "preview")
        cls.prod = render_all(cls.data, "production")

    def test_hiding_rule_in_core_css(self):
        css = (SITE / "src" / "static" / "css" / "style.css").read_text(encoding="utf-8")
        self.assertIn('html[data-kk-loc="dallas"] [data-for="grapevine"], html[data-kk-loc="grapevine"] '
                      '[data-for="dallas"] { display: none !important; }', css)
        self.assertNotIn("content-visibility", css)

    def test_one_inline_script_hashed_by_csp(self):
        for name, h in {**self.html, **self.prod}.items():
            inline = [m.group(2) for m in re.finditer(r"<script(\s[^>]*)?>(.*?)</script>", h, re.S)
                      if not re.search(r"\ssrc=|application/ld\+json", m.group(1) or "")]
            self.assertEqual(inline, [render.EARLY_JS], name)
            self.assertIn(f"&#39;{render.script_hash(render.EARLY_JS)}&#39;", h, name)
            self.assertNotIn("unsafe-inline", h, name)

    def test_early_script_contract_text(self):
        js = render.EARLY_JS
        for s in ("c.add('js')", "'kk-loc'", "data-kk-loc", "kk-ask", 'meta[name="kk-page-loc"]', "loc=(grapevine|dallas)"):
            self.assertIn(s, js)
        self.assertNotIn("</", js)

    def test_page_location_meta_before_early_script(self):
        for name, h in self.html.items():
            head = part(h, "<head>", "</head>")
            want = LOC_PAGES.get(name)
            metas = re.findall(r'<meta name="kk-page-loc" content="([a-z]+)">', head)
            self.assertEqual(metas, [want] if want else [], name)
            if want:
                self.assertLess(head.index('name="kk-page-loc"'), head.index("<script>"), name)

    def test_data_for_values(self):
        for name, h in self.html.items():
            for m in re.finditer(r"<[a-z][^>]*\sdata-for=\"([^\"]*)\"", h):
                self.assertIn(m.group(1), LOCS, (name, m.group(0)[:120]))
            for m in re.finditer(r"<[a-z][^>]*>", h):
                self.assertLessEqual(m.group(0).count(" data-for="), 1, (name, m.group(0)[:120]))

    def test_gateway_dialog(self):
        for name, h in self.html.items():
            self.assertEqual(h.count("data-kk-gate"), 1, name)
            gate = part(h, 'id="kk-gate"', '<script src=')
            self.assertIn('role="dialog" aria-modal="true" aria-labelledby="kk-gate-title"', gate)
            self.assertRegex(gate, r'<h2 class="gate__title" id="kk-gate-title">Choose your restaurant</h2>')
            for key in LOCS:
                L = self.data["locations"][key]
                btn = part(gate, f'data-kk-choose="{key}">', "</button>")
                self.assertIn(f"Karmma &amp; Kocktails {L['short']}", btn, name)
                self.assertIn(L["street"], btn, name)
            self.assertIn("Trinity Groves", part(gate, 'data-kk-choose="dallas">', "</button>"))
            self.assertRegex(h, r'<script src="/assets/js/gate\.[0-9a-f]+\.js" defer></script>')

    def test_switcher(self):
        for name, h in self.html.items():
            header = part(h, "<header", "</header>")
            sw = re.findall(r'<button class="loc-switch[^"]*" type="button" data-kk-switch>(.*?)</button>', header)
            self.assertEqual(len(sw), 2, name)     # header and the mobile menu
            for s in sw:
                self.assertIn('<span data-for="grapevine">Grapevine</span><span data-for="dallas">Dallas</span><span>, change', s)
            self.assertEqual(len(re.findall(r'class="[^"]*\bkk-if-loc\b[^"]*"><button class="loc-switch', header)), 2, name)

    def test_header_and_bar_single_restaurant(self):
        locs = self.data["locations"]
        for name, h in self.html.items():
            for where, block in (("header", part(h, "<header", "</header>")), ("mbar", part(h, '<nav class="mbar"', "</nav>"))):
                self.assertIn('class="chooser chooser--order kk-no-loc"', block, (name, where))
                for key in LOCS:
                    L = locs[key]
                    direct = re.findall(r'<a class="btn btn--primary btn--order kk-if-loc[^"]*" href="([^"]+)" data-loc="%s" data-for="%s"' % (key, key), block)
                    self.assertEqual(direct, [L["order_url"]], (name, where, key))
                    if L["links"].get("reserve"):
                        self.assertEqual(len(re.findall(r'kk-if-loc" data-loc="%s" data-for="%s" href="%s"' % (key, key, re.escape(L["links"]["reserve"])), block)), 1, (name, where, key))
                self.assertIn('chooser--reserve kk-no-loc', block, (name, where))
            mbar = part(h, '<nav class="mbar"', "</nav>")
            self.assertIn("chooser--call kk-no-loc", mbar, name)
            for key in LOCS:
                self.assertRegex(mbar, r'kk-if-loc" data-loc="%s" data-for="%s" href="tel:' % (key, key))
            header = part(h, "<header", "</header>")
            self.assertIn('<li class="kk-no-loc"><a href="/#locations">Locations</a></li>', header, name)
            for key in LOCS:
                self.assertIn(f'<li class="kk-if-loc" data-for="{key}"><a href="/{key}/">Locations</a></li>', header, name)

    def test_footer_single_restaurant(self):
        for name, h in self.html.items():
            foot = part(h, '<footer class="site-footer"', "</footer>")
            for key in LOCS:
                L = self.data["locations"][key]
                self.assertIn(f'<div class="stack" data-loc="{key}" data-for="{key}">', foot, name)
                self.assertIn(f'<li data-for="{key}"><a href="/{key}/">', foot, name)
                if L.get("enquiry_email"):
                    self.assertIn(f'<span class="btn-row__item" data-for="{key}"><a class="btn btn--secondary btn--sm" href="mailto:{L["enquiry_email"]}', foot, name)
                ig = L["links"].get("instagram")
                if ig:
                    self.assertRegex(foot, r'<li (class="kk-if-loc" )?data-for="%s"><a href="%s">Instagram' % (key, re.escape(ig)))
            self.assertIn('<span class="kk-no-loc">Grapevine and Dallas</span>', foot, name)

    def test_status_tagged(self):
        for name, h in self.html.items():
            for m in re.finditer(r'<p class="status"[^>]*data-status data-loc="([a-z]+)"([^>]*)>', h):
                self.assertIn(f'data-for="{m.group(1)}"', m.group(2), name)

    def test_toast_links_exact(self):
        allowed = {L["order_url"] for L in self.data["locations"].values()}
        for name, h in self.html.items():
            for url in re.findall(r'https://[a-z.]*toasttab\.com/online/[^"\s<]*', h):
                self.assertIn(url, allowed, name)


NODE = shutil.which("node")


@unittest.skipUnless(NODE, "node not installed")
class EarlyScriptLogic(unittest.TestCase):
    """Runs EARLY_JS against a tiny fake document / location / sessionStorage / navigation entry in node."""

    def run_js(self, search="", meta=None, stored=None, blocked=False, nav="navigate"):
        harness = """
const cls = new Set(), attrs = {};
const store = %(stored)s; const blocked = %(blocked)s;
global.performance = { getEntriesByType: t => [{ type: %(nav)s }] };
global.sessionStorage = { getItem(k) { if (blocked) throw new Error('blocked'); return k in store ? store[k] : null; },
  setItem(k, v) { if (blocked) throw new Error('blocked'); store[k] = String(v); },
  removeItem(k) { if (blocked) throw new Error('blocked'); delete store[k]; } };
global.location = { search: %(search)s };
const meta = %(meta)s;
const document = { documentElement: { classList: { add: c => cls.add(c) }, setAttribute: (k, v) => { attrs[k] = v; } },
  querySelector: s => (meta && s === 'meta[name="kk-page-loc"]') ? { content: meta } : null };
%(js)s;
console.log(JSON.stringify({ cls: [...cls].sort(), loc: attrs['data-kk-loc'] || null, stored: store['kk-loc'] || null }));
""".replace("(document)", "(document)") % {
            "stored": json.dumps({"kk-loc": stored} if stored else {}), "blocked": "true" if blocked else "false",
            "search": json.dumps(search), "nav": json.dumps(nav), "meta": json.dumps(meta), "js": render.EARLY_JS}
        out = subprocess.run([NODE, "-e", harness], capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_no_choice_asks(self):
        self.assertEqual(self.run_js(), {"cls": ["js", "kk-ask"], "loc": None, "stored": None})

    def test_stored_choice(self):
        self.assertEqual(self.run_js(stored="dallas"), {"cls": ["js"], "loc": "dallas", "stored": "dallas"})

    def test_reload_asks_again(self):
        self.assertEqual(self.run_js(stored="dallas", nav="reload"), {"cls": ["js", "kk-ask"], "loc": None, "stored": None})
        self.assertEqual(self.run_js(stored="dallas", nav="back_forward")["loc"], "dallas")

    def test_reload_on_a_restaurant_page_asks_too(self):
        self.assertEqual(self.run_js(meta="grapevine", stored="dallas", nav="reload"),
                         {"cls": ["js", "kk-ask"], "loc": None, "stored": None})
        self.assertEqual(self.run_js(meta="grapevine", nav="navigate")["loc"], "grapevine")

    def test_bad_stored_value_asks(self):
        self.assertEqual(self.run_js(stored="paris")["cls"], ["js", "kk-ask"])

    def test_query_sets_and_stores(self):
        self.assertEqual(self.run_js(search="?loc=grapevine", stored="dallas"),
                         {"cls": ["js"], "loc": "grapevine", "stored": "grapevine"})
        self.assertEqual(self.run_js(search="?a=1&loc=dallas")["loc"], "dallas")
        self.assertEqual(self.run_js(search="?loc=dallasx")["cls"], ["js", "kk-ask"])

    def test_page_location_wins(self):
        self.assertEqual(self.run_js(search="?loc=grapevine", meta="dallas", stored="grapevine"),
                         {"cls": ["js"], "loc": "dallas", "stored": "dallas"})

    def test_storage_blocked(self):
        self.assertEqual(self.run_js(blocked=True), {"cls": ["js", "kk-ask"], "loc": None, "stored": None})
        self.assertEqual(self.run_js(blocked=True, search="?loc=dallas")["loc"], "dallas")


if __name__ == "__main__":
    unittest.main()
