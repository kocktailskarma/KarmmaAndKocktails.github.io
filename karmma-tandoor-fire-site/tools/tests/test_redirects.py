"""Redirect stubs, sitemap, robots.txt, the meta CSP and the visitor counter (W6, SCOPE F7, F8,
checks 43a, 48, 49).

    site/.venv/Scripts/python.exe -m unittest discover -s site/tools/tests -p "test_redirects.py"

Full builds run on a throwaway copy of site/src, never on the real public/.
"""
import base64
import hashlib
import io
import json
import re
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.request
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

TOOLS = Path(__file__).resolve().parent.parent
SITE = TOOLS.parent
sys.path.insert(0, str(TOOLS))

import build  # noqa: E402
from kk import pages, redirects, render, sitemap  # noqa: E402
from kk.data import load_all  # noqa: E402

DATA = SITE / "src" / "data"
CSP_META = re.compile(r'<meta http-equiv="Content-Security-Policy" content="([^"]*)">')
INLINE = re.compile(r"<script>(.*?)</script>", re.S)


def unescape(s):
    return s.replace("&#39;", "'").replace("&#34;", '"').replace("&amp;", "&")


class Copy:
    def __init__(self):
        self.dir = Path(tempfile.mkdtemp(prefix="kk-w6-"))
        self.site = self.dir / "site"
        shutil.copytree(SITE / "src", self.site / "src")
        self.data_dir = self.site / "src" / "data"
        self.public = self.site / "public"

    def edit_json(self, name, fn):
        p = self.data_dir / name
        doc = json.loads(p.read_text(encoding="utf-8"))
        fn(doc)
        p.write_text(json.dumps(doc, indent=2), encoding="utf-8")

    def build(self, *args):
        out = io.StringIO()
        code = build.run(list(args) + ["--register", ""], site=self.site, stream=out)
        return code, out.getvalue()

    def close(self):
        shutil.rmtree(self.dir, ignore_errors=True)


def rows():
    return json.loads((DATA / "redirects.json").read_text(encoding="utf-8"))["redirects"]


class Table(unittest.TestCase):
    def test_seo4_rows(self):
        r = {x["from"]: (x["to"], x["stub"]) for x in rows()}
        self.assertEqual(r["/services/"], ("/order/", True))
        self.assertEqual(r["/assets/menus/grapevine-menu.pdf"], ("/menu/grapevine/", False))
        self.assertEqual(r["/assets/menus/dallas-menu.pdf"], ("/menu/dallas/", False))
        self.assertNotIn("/menu/print/", r)                     # a real page since W2c
        for kept in ("/", "/grapevine/", "/dallas/", "/menu/", "/menu/grapevine/", "/menu/dallas/",
                     "/catering/", "/order/"):
            self.assertNotIn(kept, r, kept)
        self.assertFalse(any("karmaandkocktails" in x["from"] + x["to"] for x in rows()))   # old domain: docs only

    def test_loads(self):
        self.assertEqual(len(redirects.load(DATA)), len(rows()))

    def bad(self, rowlist, words):
        tmp = Path(tempfile.mkdtemp(prefix="kk-w6-r-"))
        try:
            (tmp / "redirects.json").write_text(json.dumps({"redirects": rowlist}), encoding="utf-8")
            with self.assertRaises(ValueError) as cm:
                redirects.load(tmp)
            self.assertIn(words, str(cm.exception))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_bad_tables(self):
        ok = {"from": "/a/", "to": "/order/", "stub": True, "note": ""}
        self.bad([dict(ok, stub="yes")], "true or false")
        self.bad([dict(ok, to="https://example.com/")], "page of this site")
        self.bad([dict(ok, to="/order")], "page of this site")
        self.bad([dict(ok, **{"from": "/a.pdf"})], "folder URL")
        self.bad([dict(ok, **{"from": "/../x/"})], "site path")
        self.bad([dict(ok, **{"from": "/b/"}), dict(ok, **{"from": "/b/"})], "listed twice")
        self.bad([dict(ok, extra=1)], "unknown field")
        self.bad([dict(ok, **{"from": "/order/", "to": "/order/"})], "the same")

    def test_missing_file_is_empty(self):
        tmp = Path(tempfile.mkdtemp(prefix="kk-w6-r-"))
        try:
            self.assertEqual(redirects.load(tmp), [])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class PreviewBuild(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = Copy()
        cls.code, cls.log = cls.c.build("--mode", "preview")
        cls.data = load_all(cls.c.data_dir)
        cls.dom = cls.data["site"]["domain"]

    @classmethod
    def tearDownClass(cls):
        cls.c.close()

    def html(self):
        return {p.relative_to(self.c.public).as_posix(): p.read_text(encoding="utf-8") for p in self.c.public.rglob("*.html")}

    def test_build_passes(self):
        self.assertEqual(self.code, 0, self.log)

    def test_stub_pages(self):                                  # check 49
        for r in rows():
            path = self.c.public / pages.out_path(r["from"])
            if not r["stub"]:
                self.assertFalse(path.exists(), r["from"])       # no page at a .pdf address
                self.assertFalse((self.c.public / "assets" / "menus").exists())
                continue
            h = path.read_text(encoding="utf-8")
            self.assertIn(f'<link rel="canonical" href="{self.dom}{r["to"]}">', h)
            self.assertIn(f'<meta http-equiv="refresh" content="0; url={r["to"]}">', h)
            self.assertIn(f'<a href="{r["to"]}">', h)
            self.assertIn('content="noindex', h)
            self.assertIn("kk-preview-banner", h)
            self.assertNotIn("<script", h)
            self.assertTrue((self.c.public / pages.out_path(r["to"])).is_file(), r["to"])

    def test_stub_served_200_by_plain_static_server(self):
        handler = partial(SimpleHTTPRequestHandler, directory=str(self.c.public))
        handler.log_message = lambda *a, **k: None
        srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            for r in rows():
                if r["stub"]:
                    with urllib.request.urlopen(f"http://127.0.0.1:{srv.server_port}{r['from']}") as resp:
                        self.assertEqual(resp.status, 200)
                        self.assertIn(r["to"], resp.read().decode("utf-8"))
        finally:
            srv.shutdown()
            srv.server_close()

    def test_robots_preview_disallows_all(self):
        robots = (self.c.public / "robots.txt").read_text(encoding="utf-8")
        self.assertIn("User-agent: *\nDisallow: /\n", robots)
        self.assertNotIn("Sitemap:", robots)

    def test_sitemap_exactly_indexable_built_pages(self):     # check 48
        xml = (self.c.public / "sitemap.xml").read_text(encoding="utf-8")
        locs = re.findall(r"<loc>([^<]+)</loc>", xml)
        doc = pages.load_pages(self.c.data_dir / "pages.json")
        built = pages.buildable(doc, self.c.site / "src" / "templates")
        want = [self.dom + p["url"] for p in built if p["indexable"]]
        self.assertEqual(locs, want)
        for u in locs:
            self.assertTrue(u.endswith("/"), u)
            self.assertTrue(u.startswith("https://www.karmmankocktails.com/"), u)
        for never in ("/menu/print/", "/services/", "/404.html", ".html"):
            self.assertFalse(any(u.endswith(never) for u in locs), never)

    def test_csp_on_every_page_with_the_inline_script_hash(self):
        for rel, h in self.html().items():
            m = CSP_META.search(h)
            self.assertIsNotNone(m, rel)
            policy = unescape(m.group(1))
            self.assertNotIn("upgrade-insecure-requests", policy, rel)
            for part in ("default-src 'self'", "style-src 'self'", "img-src 'self' data:", "connect-src 'self'",
                         "form-action 'self' mailto:", "base-uri 'none'", "object-src 'none'"):
                self.assertIn(part, policy, rel)
            self.assertLess(h.index("Content-Security-Policy"), h.index("<script") if "<script" in h else len(h), rel)
            for body in INLINE.findall(h):
                digest = base64.b64encode(hashlib.sha256(body.encode("utf-8")).digest()).decode()
                self.assertIn(f"'sha256-{digest}'", policy, rel)
            self.assertNotIn("cloudflareinsights", h, rel)     # counter off by default
            self.assertNotIn("unsafe-inline", policy, rel)

    def test_no_upgrade_insecure_requests_anywhere(self):    # check 43a, search part
        for root in (self.c.public, SITE / "src"):
            for p in root.rglob("*"):
                if p.is_file() and p.suffix in (".html", ".js", ".css", ".json", ".txt", ".xml"):
                    self.assertNotIn("upgrade-insecure-requests", p.read_text(encoding="utf-8", errors="replace"), p)


class Production(unittest.TestCase):
    def test_robots_and_sitemap_in_production(self):
        data = load_all(DATA)
        text = sitemap.robots_txt(data, "production")
        self.assertIn("Sitemap: https://www.karmmankocktails.com/sitemap.xml", text)
        self.assertNotIn("Disallow: /\n", text)

    def test_stub_rendered_for_production_has_no_banner(self):
        c = Copy()
        try:
            out = c.dir / "out"
            out.mkdir()
            (out / "order").mkdir()
            (out / "order" / "index.html").write_text("x", encoding="utf-8")
            written = redirects.write(out, c.data_dir, "production", data=load_all(c.data_dir))
            self.assertEqual(written, ["services/index.html"])
            h = (out / "services" / "index.html").read_text(encoding="utf-8")
            self.assertNotIn("kk-preview-banner", h)
            self.assertIn('<link rel="canonical" href="https://www.karmmankocktails.com/order/">', h)
        finally:
            c.close()

    def test_stub_to_missing_page_fails_build(self):
        c = Copy()
        try:
            c.edit_json("redirects.json", lambda d: d["redirects"].append(
                {"from": "/old-page/", "to": "/no-such-page/", "stub": True, "note": ""}))
            code, log = c.build("--mode", "preview")
            self.assertEqual(code, 1)
            self.assertIn("not a page of this build", log)
            self.assertFalse(c.public.exists())
        finally:
            c.close()

    def test_stub_over_real_page_fails_build(self):
        c = Copy()
        try:
            c.edit_json("redirects.json", lambda d: d["redirects"].append(
                {"from": "/catering/", "to": "/order/", "stub": True, "note": ""}))
            code, log = c.build("--mode", "preview")
            self.assertEqual(code, 1)
            self.assertIn("real page", log)
        finally:
            c.close()


class Policy(unittest.TestCase):
    def site(self, **kw):
        s = json.loads((DATA / "site.json").read_text(encoding="utf-8"))
        for k, v in kw.items():
            s[k] = v
        return s

    def test_default_policy(self):
        p = render.csp(self.site())
        self.assertIn(f"script-src 'self' '{render.script_hash(render.EARLY_JS)}';", p)
        self.assertIn("connect-src 'self';", p)
        self.assertNotIn("upgrade-insecure-requests", p)

    def test_endpoint_origin_added(self):
        p = render.csp(self.site(enquiry={"endpoint": "https://forms.example.com/api/enquiry"}))
        self.assertIn("connect-src 'self' https://forms.example.com;", p)

    def test_counter_origin_added_only_when_enabled(self):
        on = render.csp(self.site(analytics={"enabled": True, "token": "abc123def456"}))
        self.assertIn(render.ANALYTICS_SCRIPT_ORIGIN, on)
        self.assertIn(render.ANALYTICS_REPORT_ORIGIN, on)
        off = render.csp(self.site(analytics={"enabled": False, "token": "abc123def456"}))
        self.assertNotIn("cloudflareinsights", off)

    def test_counter_token_checked(self):
        self.assertEqual(render.analytics_token(self.site()), "")
        self.assertEqual(render.analytics_token(self.site(analytics={"enabled": True, "token": "abc123def456"})),
                         "abc123def456")
        with self.assertRaises(ValueError):
            render.analytics_token(self.site(analytics={"enabled": True, "token": "x\" onload=\"y"}))

    def test_counter_snippet_in_built_page(self):
        c = Copy()
        try:
            c.edit_json("site.json", lambda d: d.update(analytics={"enabled": True, "token": "abc123def456"}))
            code, log = c.build("--mode", "preview")
            self.assertEqual(code, 0, log)
            h = (c.public / "index.html").read_text(encoding="utf-8")
            self.assertIn(f'<script defer src="{render.ANALYTICS_SCRIPT}"', h)
            self.assertIn("abc123def456", h)
            self.assertIn(render.ANALYTICS_SCRIPT_ORIGIN, unescape(CSP_META.search(h).group(1)))
        finally:
            c.close()


if __name__ == "__main__":
    unittest.main()
