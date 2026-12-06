"""W7c: rules and tools hardening. Every rule here has a bad case that FAILS and a good case that PASSES.

    cd site/tools && ../.venv/Scripts/python.exe -m unittest discover -s tests -p "test_hardening_w7c.py"

Tests of the private project tools (project/check_site.py, project/manifest.py) are skipped when project/ is not
next to site/ (client repo / CI). Full builds run on throwaway copies, never on the real public/.
"""
import contextlib
import csv
import importlib.util
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TOOLS = Path(__file__).resolve().parent.parent
SITE = TOOLS.parent
PROJECT = SITE.parent / "project"
DATA = SITE / "src" / "data"
PUBLIC = SITE / "public"
sys.path.insert(0, str(TOOLS))

import build  # noqa: E402
import check_static as cs  # noqa: E402
from kk import assets, marks as marks_mod, pages, render  # noqa: E402
from kk.data import DataError, load_all, signature_warnings  # noqa: E402
from test_check_static import ALCOHOL, PAGE, build_site, data_dir, run  # noqa: E402

GF_TAG = cs.GLUTEN_FREE_TAG
GF_LEGEND_P = '<p class="menu-key">Gluten-free: the dishes marked gluten-free on our Dallas menu.</p>'


def load_project_module(name):
    path = PROJECT / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"w7c_{name}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


needs_project = unittest.skipUnless((PROJECT / "check_site.py").is_file(), "project/ not present (client repo / CI)")
needs_public = unittest.skipUnless((PUBLIC / "menu" / "dallas" / "index.html").is_file(), "site/public is not built")


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="kk-w7c-")
        self.root = build_site(self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def edit(self, rel, old, new):
        p = self.root / rel
        text = p.read_text(encoding="utf-8")
        self.assertIn(old, text)
        p.write_text(text.replace(old, new, 1), encoding="utf-8")

    def gf_data(self, n):
        """Fixture data whose Dallas menu marks n visible dishes gluten_free (plus a hidden tagged one)."""
        d = data_dir(self.tmp)
        m = json.loads((d / "menu-dallas.json").read_text())
        for i in range(n):
            m["categories"][0]["items"][i]["gluten_free"] = True
        m["categories"][0]["items"][-1]["gluten_free"] = True        # hidden: no tag expected
        (d / "menu-dallas.json").write_text(json.dumps(m))
        return d

    def plant_tags(self, n, legends=1):
        items = "".join(f'<li class="kk-item"><h3>Dish {i}</h3><p class="mi__desc">{GF_TAG} </p></li>\n'
                        for i in range(n))
        self.edit("menu/dallas/index.html", '<ul class="items">', ("\n".join([GF_LEGEND_P] * legends)) +
                  f'\n<ul class="items">{items}')


# ------------------------------------------------------------------ item 3: gluten rules (check_static)
class Item3GlutenCount(Fixture):
    def test_count_equal_to_data_passes(self):
        self.plant_tags(3)
        code, out = run("--mode", "preview", "--root", self.root, "--data", self.gf_data(3))
        self.assertEqual(code, 0, out)

    def test_one_more_or_one_less_tag_fails(self):
        for planted in (2, 4):
            with self.subTest(planted=planted):
                self.tearDown(); self.setUp()
                self.plant_tags(planted)
                code, out = run("--mode", "preview", "--root", self.root, "--data", self.gf_data(3))
                self.assertEqual(code, 1, out)
                self.assertIn("FAIL  [gluten:count] menu/dallas/index.html", out)
                self.assertIn(f"{planted} gluten-free tags on /menu/dallas/; the data marks 3 dishes", out)

    def test_legend_twice_or_missing_fails(self):
        for legends in (0, 2):
            with self.subTest(legends=legends):
                self.tearDown(); self.setUp()
                self.plant_tags(3, legends=legends)
                code, out = run("--mode", "preview", "--root", self.root, "--data", self.gf_data(3))
                self.assertEqual(code, 1, out)
                self.assertIn("FAIL  [gluten:legend]", out)
                self.assertIn(f"appears {legends} times", out)

    def test_legend_without_tags_fails(self):
        self.edit("menu/dallas/index.html", '<ul class="items">', GF_LEGEND_P + '<ul class="items">')
        for extra in ((), ("--data", self.gf_data(0))):
            with self.subTest(data=bool(extra)):
                code, out = run("--mode", "preview", "--root", self.root, *extra)
                self.assertEqual(code, 1, out)
                self.assertIn("but no dish carries the tag", out)

    def test_no_tag_and_no_legend_passes(self):
        code, out = run("--mode", "preview", "--root", self.root, "--data", self.gf_data(3))
        self.assertNotIn("[gluten:", out)

    def test_tags_in_scripts_do_not_count(self):
        self.plant_tags(3)
        self.edit("menu/dallas/index.html", "</main>", f"<script>var t = '{GF_TAG}';</script></main>")
        code, out = run("--mode", "preview", "--root", self.root, "--data", self.gf_data(3))
        self.assertNotIn("[gluten:count]", out)                       # still 3 outside scripts
        self.assertIn("FAIL  [forbidden:gluten-free]", out)            # the script copy fails the word rule


class Item3DietMarkupAndWords(Fixture):
    def test_diet_markup_refused_anywhere(self):
        for rel, text in (("index.html", '<script type="application/ld+json">{"suitableForDiet": '
                                         '"https://schema.org/VeganDiet"}</script>'),
                          ("dallas/index.html", '<script type="application/ld+json">{"x": "GlutenFreeDiet"}</script>'),
                          ("assets/site.css", "/* HalalDiet */")):
            with self.subTest(rel=rel):
                self.tearDown(); self.setUp()
                p = self.root / rel
                if rel.endswith(".css"):
                    p.write_text(p.read_text() + "\n" + text, encoding="utf-8")
                else:
                    self.edit(rel, "</main>", text + "</main>")
                code, out = run("--mode", "preview", "--root", self.root)
                self.assertEqual(code, 1, out)
                self.assertIn(f"FAIL  [forbidden:diet-markup] {rel}", out)

    def test_word_diet_in_copy_is_not_markup(self):
        self.edit("index.html", "</main>", "<p>Ask us about your diet. Vegetarian dishes.</p></main>")
        code, out = run("--mode", "preview", "--root", self.root)
        self.assertEqual(code, 0, out)

    def test_bare_gluten_and_celiac_refused_in_every_output_file(self):
        for rel, text in (("index.html", "<p>Low gluten naan</p>"), ("dallas/index.html", "<p>Celiac friendly</p>"),
                          ("menu/dallas/index.html", "<p>Coeliac guests: ask us</p>"),
                          ("menu/dallas/index.html", "<p>gluten-friendly</p>"),
                          ("assets/site.css", "/* gluten */"), ("robots.txt", "# celiac")):
            with self.subTest(rel=rel, text=text):
                self.tearDown(); self.setUp()
                p = self.root / rel
                if rel.endswith((".css", ".txt")):
                    p.write_text(p.read_text() + "\n" + text + "\n", encoding="utf-8")
                else:
                    self.edit(rel, "</main>", text + "</main>")
                code, out = run("--mode", "preview", "--root", self.root)
                self.assertEqual(code, 1, out)
                self.assertRegex(out, rf"FAIL  \[forbidden:(gluten|celiac|coeliac)\] {re.escape(rel)}:")

    def test_allowed_tag_and_legend_pass_the_word_rule(self):
        self.plant_tags(2)
        code, out = run("--mode", "preview", "--root", self.root)
        self.assertEqual(code, 0, out)

    def test_data_key_gluten_free_is_not_an_output_word(self):
        code, out = run("--mode", "preview", "--root", self.root, "--data", self.gf_data(0))
        self.assertNotIn("[forbidden:gluten]", out)


@needs_public
class Item3RealSite(unittest.TestCase):
    """The built /menu/dallas/ has the tag 31 times and the legend once; 30 or 32 tags fail the check."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="kk-w7c-real-"))
        shutil.copytree(PUBLIC, self.tmp / "public")
        self.page = self.tmp / "public" / "menu" / "dallas" / "index.html"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def check(self):
        return run("--mode", "preview", "--root", self.tmp / "public", "--data", DATA)

    def test_real_page_has_31_tags_and_one_legend_and_passes(self):
        text = self.page.read_text(encoding="utf-8")
        self.assertEqual(text.count(GF_TAG), 31)
        self.assertEqual(text.count(cs.GLUTEN_FREE_LEGEND), 1)
        code, out = self.check()
        self.assertNotIn("[gluten:", out)
        self.assertNotIn("[forbidden:", out)

    def test_30_or_32_tags_fail(self):
        text = self.page.read_text(encoding="utf-8")
        for new in (text.replace(GF_TAG, "", 1), text.replace(GF_TAG, GF_TAG + " " + GF_TAG, 1)):
            with self.subTest(n=new.count(GF_TAG)):
                self.page.write_text(new, encoding="utf-8")
                code, out = self.check()
                self.assertEqual(code, 1)
                self.assertIn("[gluten:count] menu/dallas/index.html", out)

    def test_second_legend_fails(self):
        text = self.page.read_text(encoding="utf-8")
        self.page.write_text(text.replace("</main>", GF_LEGEND_P + "</main>", 1), encoding="utf-8")
        code, out = self.check()
        self.assertEqual(code, 1)
        self.assertIn("[gluten:legend]", out)


# ------------------------------------------------------------------ item 4: gluten_free categories (kk/data.py)
class Item4GlutenFreeCategories(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="kk-w7c-data-"))
        shutil.copytree(DATA, self.tmp / "data")
        self.menu = self.tmp / "data" / "menu-dallas.json"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def tag_first_item_of(self, cat_id, value=True):
        doc = json.loads(self.menu.read_text(encoding="utf-8"))
        cat = next(c for c in doc["categories"] if c["id"] == cat_id)
        cat["items"][0]["gluten_free"] = value
        self.menu.write_text(json.dumps(doc, indent=2), encoding="utf-8")
        return cat

    def test_real_data_passes_with_31_dishes(self):
        d = load_all(self.tmp / "data")
        n = sum(1 for c in d["menus"]["dallas"]["categories"] for i in c["items"] if i.get("gluten_free") is True)
        self.assertEqual(n, 31)

    def test_refused_in_happy_hour_drinks_kids_and_bar_categories(self):
        for cat_id in ("happy-hour", "drinks", "kids", "cocktails"):
            for value in (True, False):
                with self.subTest(cat=cat_id, value=value):
                    self.tearDown(); self.setUp()
                    cat = self.tag_first_item_of(cat_id, value)
                    with self.assertRaises(DataError) as cm:
                        load_all(self.tmp / "data")
                    self.assertIn("gluten_free is allowed only on main-menu food categories", str(cm.exception))
                    self.assertIn("only for dishes on the main food menu", cm.exception.plain_text())
                    self.assertIn(cat["name"], cm.exception.plain_text())

    def test_allowed_on_a_main_menu_food_category(self):
        self.tag_first_item_of("momo")
        load_all(self.tmp / "data")


# ------------------------------------------------------------------ item 5: happy hour grid ids (kk/pages.py, build.py)
class Item5GridIds(unittest.TestCase):
    def setUp(self):
        self.data = load_all(DATA)
        self.pages_doc = pages.load_pages(DATA / "pages.json")

    def test_real_grid_has_no_problem(self):
        self.assertEqual(pages.grid_problems(self.data, self.pages_doc), [])

    def test_unknown_id_and_unknown_variant_reported(self):
        doc = json.loads(json.dumps({k: v for k, v in self.pages_doc.items() if k != "_templates_dir"}))
        doc["happy_hour_grid"]["dallas"][0]["items"].append("no-such-dish")
        doc["happy_hour_grid"]["dallas"][-1]["variant"] = "Craft"
        probs = pages.grid_problems(self.data, doc)
        self.assertEqual(len(probs), 2, probs)
        self.assertIn("'no-such-dish'", probs[0])
        self.assertIn("left out of the happy hour prices", probs[0])
        self.assertIn("no price option 'Craft'", probs[1])


class Item5GridBuild(unittest.TestCase):
    """Preview prints a WARNING and builds; production is refused with the same plain message."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="kk-w7c-build-"))
        self.site = self.dir / "site"
        shutil.copytree(SITE / "src", self.site / "src")
        if (PROJECT / "placeholders.json").is_file():
            (self.dir / "project").mkdir()
            shutil.copyfile(PROJECT / "placeholders.json", self.dir / "project" / "placeholders.json")
        p = self.site / "src" / "data" / "pages.json"
        doc = json.loads(p.read_text(encoding="utf-8"))
        doc["happy_hour_grid"]["grapevine"][0]["items"].append("old-martini")
        p.write_text(json.dumps(doc, indent=2), encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def build(self, mode):
        out = io.StringIO()
        code = build.run(["--mode", mode], site=self.site, stream=out)
        return code, out.getvalue()

    def test_production_refused(self):
        code, out = self.build("production")
        self.assertEqual(code, 1)
        self.assertIn("Production build refused", out)
        self.assertIn("'old-martini'", out)

    @unittest.skipUnless((PROJECT / "placeholders.json").is_file(), "register not present")
    def test_preview_warns_and_builds(self):
        code, out = self.build("preview")
        self.assertEqual(code, 0, out)
        self.assertIn("WARNING: Happy hour grid (Grapevine, \"Martinis\"): no dish or drink with id 'old-martini'", out)


# ------------------------------------------------------------------ item 8: noindex exemption needs a stub row
STUB = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Moved</title>
<meta http-equiv="refresh" content="0; url=/dallas/">
<meta name="robots" content="noindex, follow">
</head><body><main><p><a href="/dallas/">Go to the Dallas page</a></p></main></body></html>
"""


class Item8NoindexStubRow(Fixture):
    def setUp(self):
        super().setUp()
        for rel in ("index.html", "dallas/index.html", "menu/dallas/index.html"):
            self.edit(rel, '<meta name="robots" content="noindex, nofollow">', "")
        (self.root / "services").mkdir()
        (self.root / "services" / "index.html").write_text(STUB, encoding="utf-8")
        (self.root / "robots.txt").write_text("User-agent: *\nAllow: /\n", encoding="utf-8")

    def data(self, rows):
        shutil.rmtree(Path(self.tmp) / "src", ignore_errors=True)
        d = data_dir(self.tmp)
        (d / "pages.json").write_text(json.dumps({"pages": [{"url": "/", "indexable": True}]}), encoding="utf-8")
        if rows is not None:
            (d / "redirects.json").write_text(json.dumps({"redirects": rows}), encoding="utf-8")
        return d

    def noindex_fail(self, rows):
        code, out = run("--mode", "production", "--root", self.root, "--data", self.data(rows))
        return "FAIL  [production:noindex] services/index.html" in out, out

    def test_stub_row_allows_noindex(self):
        bad, out = self.noindex_fail([{"from": "/services/", "to": "/dallas/", "stub": True, "note": ""}])
        self.assertFalse(bad, out)

    def test_refresh_page_without_a_stub_row_fails(self):
        for rows in (None, [], [{"from": "/services/", "to": "/dallas/", "stub": False, "note": ""}],
                     [{"from": "/other/", "to": "/dallas/", "stub": True, "note": ""}]):
            with self.subTest(rows=rows):
                bad, out = self.noindex_fail(rows)
                self.assertTrue(bad, out)


# ------------------------------------------------------------------ item 9: alcohol rule
class Item9Alcohol(Fixture):
    def data(self, dallas=False, grapevine=False):
        d = data_dir(self.tmp)
        (d / "locations.json").write_text(json.dumps({
            "grapevine": {"short": "Grapevine", "alcohol_to_go_confirmed": grapevine},
            "dallas": {"short": "Dallas", "alcohol_to_go_confirmed": dallas}}), encoding="utf-8")
        return d

    def test_any_case_extra_spaces_and_to_go_hyphen_are_caught(self):
        for text in ("ALCOHOL TO GO for everyone.", "Alcohol  to   go: ask us.", "Alcohol to-go with food.",
                     "alcohol to go here."):
            with self.subTest(text=text):
                self.tearDown(); self.setUp()
                self.edit("dallas/index.html", f'<p class="legal">{ALCOHOL}</p>', f"<p>{text}</p>")
                code, out = run("--mode", "preview", "--root", self.root, "--data", self.data())
                self.assertEqual(code, 1, out)
                self.assertIn("FAIL  [alcohol:exact] dallas/index.html", out)
                self.assertIn("FAIL  [alcohol:unmarked] dallas/index.html", out)

    def test_marked_line_message_is_plain(self):
        self.edit("dallas/index.html", f'<p class="legal">{ALCOHOL}</p>',
                  f'<div class="kk-mark kk-mark--placeholder" data-loc="dallas"><p>{ALCOHOL}</p></div>')
        code, out = run("--mode", "preview", "--root", self.root, "--data", self.data())
        self.assertIn("alcohol_to_go_confirmed is false: remove it. A preview mark does not allow it either.", out)
        self.assertNotIn("no page shows it", out)

    def test_page_of_no_location_fails_while_no_location_confirmed(self):
        self.edit("dallas/index.html", f'<p class="legal">{ALCOHOL}</p>', "")
        self.edit("index.html", "</main>", f"<p>{ALCOHOL}</p></main>")
        code, out = run("--mode", "preview", "--root", self.root, "--data", self.data())
        self.assertEqual(code, 1, out)
        self.assertIn("FAIL  [alcohol:location] index.html", out)
        code, out = run("--mode", "preview", "--root", self.root, "--data", self.data_again(dallas=True))
        self.assertNotIn("[alcohol:location] index.html", out)

    def data_again(self, **kw):
        shutil.rmtree(Path(self.tmp) / "src", ignore_errors=True)
        return self.data(**kw)


# ------------------------------------------------------------------ item 10: kk-mark--block
class Item10MarkBlock(Fixture):
    def test_block_written_by_marks_passes_the_kind_rule(self):
        html = str(marks_mod.Marks("preview").block("placeholder", "[Grapevine happy hour times]"))
        self.assertIn("kk-mark--block", html)
        self.edit("index.html", "</main>", html + "</main>")
        code, out = run("--mode", "preview", "--root", self.root)
        self.assertNotIn("[marks:unknown-kind]", out)
        self.assertEqual(code, 0, out)

    def test_block_alone_is_not_a_kind(self):
        self.edit("index.html", "</main>", '<div class="kk-mark kk-mark--block">x</div></main>')
        code, out = run("--mode", "preview", "--root", self.root)
        self.assertEqual(code, 1, out)
        self.assertIn("FAIL  [marks:no-kind] index.html", out)

    def test_unknown_kind_still_fails(self):
        self.edit("index.html", "</main>", '<span class="kk-mark kk-mark--bogus kk-mark--block">x</span></main>')
        code, out = run("--mode", "preview", "--root", self.root)
        self.assertIn("FAIL  [marks:unknown-kind] index.html", out)

    def test_modifiers_agree_with_marks_py(self):
        written = set(re.findall(r"kk-mark--([a-z-]+)", str(marks_mod.Marks("preview").block("email", "x"))))
        self.assertEqual(written - set(marks_mod.KINDS), set(cs.MARK_MODIFIERS))


# ------------------------------------------------------------------ item 12: BOM, asset map, order.js
class Item12Bom(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="kk-w7c-bom-"))
        shutil.copytree(DATA, self.tmp / "data")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def add_bom(self, name):
        p = self.tmp / "data" / name
        p.write_bytes(b"\xef\xbb\xbf" + p.read_bytes())

    def test_data_files_with_bom_load_like_without(self):
        plain = load_all(self.tmp / "data")
        for name in ("site.json", "hours.json", "menu-dallas.json", "photos.json", "catering.json", "locations.json"):
            self.add_bom(name)
        self.assertEqual(load_all(self.tmp / "data"), plain)

    def test_pages_and_redirects_with_bom(self):
        for name in ("pages.json", "redirects.json"):
            self.add_bom(name)
        (self.tmp / "static" / "css").mkdir(parents=True)
        for css in (SITE / "src" / "static" / "css").glob("*.css"):
            shutil.copyfile(css, self.tmp / "static" / "css" / css.name)
        self.assertTrue(pages.load_pages(self.tmp / "data" / "pages.json")["pages"])
        from kk import redirects
        self.assertTrue(redirects.load(self.tmp / "data"))

    def test_check_static_reads_bom_data(self):
        self.add_bom("menu-dallas.json")
        c = cs.Checker("preview", self.tmp, self.tmp / "data", None)
        c.load()
        self.assertNotIn("data:json", [f[0] for f in c.r.failures])
        self.assertIsInstance(c.data_doc("menu-dallas.json"), dict)


class Item12AssetMap(unittest.TestCase):
    def test_make_env_uses_the_map_it_is_given(self):
        static = SITE / "src" / "static"
        stale = assets.asset_map(static)                       # a shared map, e.g. from an earlier build
        fresh = assets.AssetMap(static)
        env = render.make_env(SITE / "src" / "templates", amap=fresh)
        self.assertIs(env.globals["css_href"].__self__, fresh)
        self.assertIsNot(env.globals["css_href"].__self__, stale)

    def test_build_uses_one_fresh_map_for_pages_and_stubs(self):
        """A stale shared map with a stray file must not leak into a build's output."""
        tmp = Path(tempfile.mkdtemp(prefix="kk-w7c-amap-"))
        try:
            shutil.copytree(SITE / "src", tmp / "site" / "src")
            static = tmp / "site" / "src" / "static"
            assets.asset_map(static).files["css/kk-stale000000.css"] = b"/* stale */"
            out = io.StringIO()
            code = build.run(["--mode", "preview", "--register", ""], site=tmp / "site", stream=out)
            self.assertEqual(code, 0, out.getvalue())
            self.assertFalse((tmp / "site" / "public" / "assets" / "css" / "kk-stale000000.css").exists())
            stub = tmp / "site" / "public" / "services" / "index.html"
            if stub.is_file():                                 # the stub's bundle is in this build's output
                href = re.search(r'href="(/assets/css/[^"]+)"', stub.read_text(encoding="utf-8")).group(1)
                self.assertTrue((tmp / "site" / "public" / href.lstrip("/")).is_file())
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class Item12OrderJs(unittest.TestCase):
    def test_fallback_store_get_uses_its_key(self):
        js = (SITE / "src" / "static" / "js" / "order.js").read_text(encoding="utf-8")
        self.assertRegex(js, r"get:\s*function\s*\(k\)\s*\{\s*return read\(k\);")
        self.assertRegex(js, r"function read\(k\)\s*\{[^}]*getItem\(k \|\| KEY\)")
        self.assertNotRegex(js, r"return read\(\);")


# ------------------------------------------------------------------ item 13: build / convert / pages / story
class Item13Tools(unittest.TestCase):
    def test_convert_force_help_says_edits_are_lost(self):
        out = subprocess.run([sys.executable, str(TOOLS / "convert_design.py"), "--help"], capture_output=True,
                             text=True, encoding="utf-8", errors="replace", cwd=str(TOOLS))
        self.assertIn("later edit", " ".join(out.stdout.split()))
        self.assertIn("is lost", " ".join(out.stdout.split()))
        self.assertNotIn("changes nothing if ids match", out.stdout)

    def test_locked_build_folder_after_early_error_is_reported(self):
        out = io.StringIO()
        made = []
        real_mkdtemp = tempfile.mkdtemp

        def mkdtemp(*a, **k):
            made.append(real_mkdtemp(*a, **k))
            return made[-1]
        try:
            with mock.patch.object(build.tempfile, "mkdtemp", mkdtemp), \
                    mock.patch.object(build, "render_pages", side_effect=build.BuildError("early error")), \
                    mock.patch.object(build, "_remove_tree", return_value=False):
                code = build.run(["--mode", "preview", "--register", ""], stream=out)
            self.assertEqual(code, 1)
            self.assertIn("BUILD FAILED: early error", out.getvalue())
            self.assertIn(f"WARNING: the temporary build folder {Path(made[0]).name}", out.getvalue())
            self.assertIn("could not be deleted yet", out.getvalue())
        finally:
            for d in made:
                shutil.rmtree(d, ignore_errors=True)

    def test_no_short_price_warning_wording(self):
        menus = {"grapevine": {"categories": [{"id": "c", "items": [{"id": "momo", "name": "Momo G", "hidden": True}]}]},
                 "dallas": {"categories": [{"id": "c", "items": [{"id": "momo", "name": "Momo D", "hidden": False}]}]}}
        locs = {"grapevine": {"short": "Grapevine"}, "dallas": {"short": "Dallas"}}
        w = signature_warnings(["grapevine:momo", "dallas:momo"], menus, locs)
        self.assertEqual(w, ["Momo G is shown on the home page. It is now hidden, so its plate stays on the home "
                             "page with no Grapevine price."])

    def test_menu_context_has_no_canonical_value(self):
        data = load_all(DATA)
        doc = pages.load_pages(DATA / "pages.json")
        for pg in doc["pages"]:
            if pg["template"] in (pages.MENU_LOCATION, pages.MENU_CHOOSER, pages.MENU_PRINT):
                ctx = pages.page_context(data, doc, "preview", pg, render.money, lambda t: t)
                self.assertNotIn("canonical", ctx, pg["url"])

    def test_pages_py_has_lf_line_endings(self):
        self.assertNotIn(b"\r\n", (TOOLS / "kk" / "pages.py").read_bytes())


class Item13PageCss(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="kk-w7c-css-"))
        shutil.copytree(SITE / "src", self.tmp / "src")
        self.p = self.tmp / "src" / "data" / "pages.json"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def set_css(self, value):
        doc = json.loads(self.p.read_text(encoding="utf-8"))
        doc["pages"][0]["css"] = value
        self.p.write_text(json.dumps(doc), encoding="utf-8")

    def test_real_css_lists_pass(self):
        pages.load_pages(self.p)

    def test_unknown_or_bad_css_entry_is_an_error(self):
        for value, words in ((["home.css", "nope.css"], "is not a file in src/static/css"),
                             (["../x.css"], "lower-case file name"), (["Home.CSS"], "lower-case file name"),
                             ("home.css", "must be a list"), ([3], "lower-case file name")):
            with self.subTest(value=value):
                self.set_css(value)
                with self.assertRaises(pages.PagesError) as cm:
                    pages.load_pages(self.p)
                self.assertIn(words, str(cm.exception))


class Item13Story(unittest.TestCase):
    def story(self, text):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d, "story.html")
            p.write_text(text, encoding="utf-8")
            return pages.load_story(p)

    def bad(self, text, words):
        with self.assertRaises(pages.PagesError) as cm:
            self.story(text)
        self.assertIn(words, str(cm.exception))

    def test_real_story_loads(self):
        self.assertTrue(pages.load_story(SITE / "src" / "content" / "story.html")["paras"])

    def test_italics_do_not_run_into_the_next_block(self):
        self.bad("<h2>Our story</h2>\n<p>One <em>two</p>\n<p>three</p>", "<em> is not closed before </p>")

    def test_empty_heading_or_paragraph_refused(self):
        self.bad("<h2> </h2>\n<p>Text</p>", "empty <h2>")
        self.bad("<h2>Story</h2>\n<p></p>\n<p>Text</p>", "empty <p>")
        self.bad("<h2>Story</h2>\n<p><em> </em></p>", "empty <p>")

    def test_stray_closing_tags_reported(self):
        self.bad("<h2>Story</h2>\n<p>Text</p></p>", "</p> without an open <p>")
        self.bad("<h2>Story</h2>\n<p>Text</em></p>", "</em> without an open <em>")
        self.bad("<h2>Story</h2>\n<p>Text</p></div>", "</div> is not allowed")

    def test_good_story_with_italics_passes(self):
        s = self.story("<h2>Our <em>story</em></h2>\n<p>One <em>two</em> three.</p>\n<p>Four.</p>")
        self.assertEqual(str(s["paras"][0]), "One <em>two</em> three.")


# ------------------------------------------------------------------ items 1, 2, 6, 7: project/check_site.py
@needs_project
class Items1267CheckSite(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cs = load_project_module("check_site")

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="kk-w7c-cs-"))
        shutil.copytree(DATA, self.tmp / "data")
        self.saved = (self.cs.PHOTO_INDEX, self.cs.PHOTO_REGISTER)

    def tearDown(self):
        self.cs.PHOTO_INDEX, self.cs.PHOTO_REGISTER = self.saved
        shutil.rmtree(self.tmp, ignore_errors=True)

    def register(self):
        return self.cs.check_photo_register(self.tmp / "data")

    def set_item_photo(self, loc, item_id, key):
        p = self.tmp / "data" / f"menu-{loc}.json"
        doc = json.loads(p.read_text(encoding="utf-8"))
        for c in doc["categories"]:
            for it in c["items"]:
                if it["id"] == item_id:
                    it.update(photo=key, photo_alt="x", photo_rights_ok=True)
        p.write_text(json.dumps(doc, indent=2), encoding="utf-8")

    # item 1
    def test_real_data_passes_the_grade_rule(self):
        fails, notes = self.register()
        self.assertEqual(fails, [])

    def test_c_grade_photo_on_a_menu_item_fails(self):
        rows = list(csv.DictReader(open(self.cs.PHOTO_INDEX, encoding="utf-8-sig", newline="")))
        for r in rows:
            if r["Photo ID"].strip() == "MP-011":          # fried-momo, grade A today, lifted by the allow-list
                r["How sure"] = "C - guess from the file name"
        idx = self.tmp / "photo_index.csv"
        with open(idx, "w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        self.cs.PHOTO_INDEX = idx
        fails, _ = self.register()
        self.assertTrue(any('"fried-momo": MP-011 has How sure C' in f and "needs grade A or B" in f for f in fails),
                        fails)

    def test_d_grade_photo_on_a_menu_item_fails(self):
        self.set_item_photo("dallas", "steam-momo", "storefront")       # WY-005, a D row
        fails, _ = self.register()
        self.assertTrue(any('"storefront": WY-005 has How sure D' in f and "dallas:steam-momo" in f for f in fails),
                        fails)

    # item 2
    def test_five_b_is_one_shared_map(self):
        intake = load_project_module("photo_intake")
        self.assertEqual(self.cs.FIVE_B, {k: tuple(v) for k, v in intake.FIVE_B.items()})
        self.assertEqual(self.cs.FIVE_B["GA-008"], ("grapevine:steam-momo", "dallas:steam-momo"))

    def test_five_b_photo_on_another_dish_fails(self):
        self.set_item_photo("dallas", "fried-momo", "momo")              # GA-008 named for steam momo only
        fails, _ = self.register()
        self.assertTrue(any('"momo": GA-008 is a 5B picture' in f and "dallas:fried-momo" in f for f in fails), fails)

    def test_missing_intake_file_fails_plainly(self):
        with mock.patch.object(self.cs, "FIVE_B", None):
            fails, _ = self.register()
        self.assertTrue(any("FIVE_B" in f for f in fails), fails)

    # item 6
    def test_missing_register_or_index_keeps_earlier_messages(self):
        root = self.tmp / "out"
        root.mkdir()
        (root / "stray.webp").write_bytes(b"RIFF0000WEBPxxxx")
        for attr in ("PHOTO_REGISTER", "PHOTO_INDEX"):
            with self.subTest(missing=attr):
                self.cs.PHOTO_INDEX, self.cs.PHOTO_REGISTER = self.saved
                setattr(self.cs, attr, self.tmp / "no-such-file.csv")
                fails, _ = self.cs.check_photo_register(self.tmp / "data", root)
                self.assertTrue(any("stray.webp: image file has no SHA-256" in f for f in fails), fails)
                self.assertTrue(any(("photos-register.csv does not exist" if attr == "PHOTO_REGISTER"
                                     else "photo_index.csv not found") in f for f in fails), fails)

    # item 7
    def test_prices_compared_per_page(self):
        facts = self.cs.load_data(DATA)
        by = facts["prices_by"]
        self.assertEqual(set(by), {"menu:dallas", "menu:grapevine", "catering"})
        menus = by["menu:dallas"] | by["menu:grapevine"]
        tray = sorted(by["catering"] - menus)[0]                         # a tray price that is on no menu
        body = f"Butter Chicken\n${tray:.2f}"
        # old rule: one pooled set, so the wrong menu price passed
        self.assertEqual(self.cs.unknown_prices(body, facts["prices"]), [])
        for page in ("menu/dallas/", "menu/grapevine/", "", "dallas/", "happy-hour/"):
            with self.subTest(page=page):
                self.assertEqual(self.cs.unknown_prices(body, self.cs.page_prices(facts, page)), [f"${tray:.2f}"])
        self.assertEqual(self.cs.unknown_prices(body, self.cs.page_prices(facts, "catering/")), [])
        only_dallas = sorted(by["menu:dallas"] - by["menu:grapevine"] - by["catering"])[0]
        self.assertEqual(self.cs.unknown_prices(f"${only_dallas:.2f}", self.cs.page_prices(facts, "menu/grapevine/")),
                         [f"${only_dallas:.2f}"])
        self.assertIn("catering.json", self.cs.page_price_source(facts, "catering/"))
        self.assertIn("menu-dallas.json", self.cs.page_price_source(facts, "menu/dallas/"))


# ------------------------------------------------------------------ item 11: project/manifest.py
@needs_project
class Item11Manifest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = load_project_module("manifest")

    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="kk-w7c-man-"))
        for rel in ("site/src/data/a.json", "site/src/data/pages.json", "site/src/static/js/old.js",
                    "site/src/static/js/keep.js", "site/tools/x.py", "project/placeholders.json"):
            p = self.base / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("1", encoding="utf-8")
        self.tasks = self.base / "project" / "tasks"
        self.tasks.mkdir(parents=True)
        self.before = self.base / "before.txt"
        self.m.write(self.base, self.before)

    def tearDown(self):
        shutil.rmtree(self.base, ignore_errors=True)

    def card(self, may, extra=""):
        (self.tasks / "T1.md").write_text(f"# T1\n\n{extra}\n**May change:** {may}\n", encoding="utf-8")

    def compare(self):
        return self.m.compare(self.base, self.before, "T1", self.tasks)[-1]

    def test_not_clause_paths_are_not_allowed(self):
        self.card("`site/src/data/a.json` (one field). Not `site/src/data/pages.json` (W3a wrote it), "
                  "never `site/tools/x.py`.")
        rules = self.m.card_rules(self.base, "T1", self.tasks)
        self.assertEqual(rules["allowed"], ["site/src/data/a.json"])
        (self.base / "site/src/data/pages.json").write_text("2", encoding="utf-8")
        self.assertIn("CHANGED  site/src/data/pages.json   <-- NOT in T1", self.compare())

    def test_not_inside_a_clause(self):
        self.card("`site/src/data/a.json`, but not `site/src/data/pages.json`, `site/tools/x.py` (except "
                  "`site/src/static/js/keep.js`)")
        self.assertEqual(self.m.card_rules(self.base, "T1", self.tasks)["allowed"],
                         ["site/src/data/a.json", "site/tools/x.py"])

    def test_delete_clause_permits_the_removal_only(self):
        self.card("`site/src/static/js/new.js` (replaces `old.js`; delete `src/static/js/old.js`, which W2b made)")
        rules = self.m.card_rules(self.base, "T1", self.tasks)
        self.assertEqual(rules["deletable"], ["site/src/static/js/old.js"])
        self.assertNotIn("site/src/static/js/old.js", rules["allowed"])
        (self.base / "site/src/static/js/old.js").unlink()
        out = self.compare()
        self.assertIn("REMOVED  site/src/static/js/old.js   (removal permitted by the card)", out)
        self.assertNotIn("NOT in", out)
        (self.base / "site/src/static/js/old.js").write_text("changed", encoding="utf-8")
        self.assertIn("CHANGED  site/src/static/js/old.js   <-- NOT in T1", self.compare())

    def test_negated_delete_is_not_a_permitted_removal(self):
        # round 2: "do not delete `x`" / "Never remove `x`" must give neither allowed nor deletable
        self.assertEqual(self.m.card_paths(" `site/a.js`; do not delete `site/b.js`."), (["site/a.js"], []))
        self.assertEqual(self.m.card_paths(" `site/a.js`. Never remove `project/x.csv`."), (["site/a.js"], []))
        self.assertEqual(self.m.card_paths(" `site/a.js`, never delete `site/b.js`"), (["site/a.js"], []))
        self.card("`site/src/data/a.json`; do not delete `src/static/js/old.js`. "
                  "Never remove `site/src/static/js/keep.js`.")
        rules = self.m.card_rules(self.base, "T1", self.tasks)
        self.assertEqual(rules["deletable"], [])
        self.assertEqual(rules["allowed"], ["site/src/data/a.json"])
        (self.base / "site/src/static/js/old.js").unlink()
        (self.base / "site/src/static/js/keep.js").unlink()
        out = self.compare()
        self.assertNotIn("removal permitted", out)
        self.assertIn("REMOVED  site/src/static/js/old.js   <-- NOT in T1", out)
        self.assertIn("REMOVED  site/src/static/js/keep.js   <-- NOT in T1", out)

    def test_manager_note_allowed_paths(self):
        self.card("`site/src/data/a.json`",
                  extra="**Manager note (12-03):** `site/tools/x.py` is allowed for item 3.\n"
                        "**Manager note 2:** `site/src/data/pages.json` was looked at (no permission word).")
        rules = self.m.card_rules(self.base, "T1", self.tasks)
        self.assertEqual(rules["allowed"], ["site/src/data/a.json", "site/tools/x.py"])
        (self.base / "site/tools/x.py").write_text("2", encoding="utf-8")
        (self.base / "site/src/data/pages.json").write_text("2", encoding="utf-8")
        out = self.compare()
        self.assertIn("CHANGED  site/tools/x.py\n", out + "\n")
        self.assertIn("CHANGED  site/src/data/pages.json   <-- NOT in T1", out)

    def test_negation_after_the_path(self):
        # round 3: a "not" written AFTER the path, in the same clause, must also refuse it
        cp = self.m.card_paths
        self.assertEqual(cp(" `site/x.py` is not allowed."), ([], []))
        self.assertEqual(cp(" `site/a.js` is allowed; `site/b.js` is not."), (["site/a.js"], []))
        self.assertEqual(cp(" `site/a.js` no changes allowed to `site/b.js`"), ([], []))
        self.assertEqual(cp(" `site/a.js` and `site/b.js` are not to be touched."), ([], []))
        self.assertEqual(cp(" `site/a.js` isn't on the list, `site/b.js` is"), (["site/b.js"], []))
        self.assertEqual(cp(" delete `site/a.js` is forbidden"), ([], []))
        # a path that only LOOKS like a negation word is still read
        self.assertEqual(cp(" `site/src/static/css/no-js.css` (item 14)"), (["site/src/static/css/no-js.css"], []))

    def test_manager_note_negated_allowed_grants_nothing(self):
        cases = {
            "**Manager note:** `site/tools/x.py` is not allowed.": [],
            "**Manager note:** `site/tools/x.py` is allowed; `site/src/data/pages.json` is not.": ["site/tools/x.py"],
            "**Manager note:** `site/tools/x.py` no changes allowed to `site/src/data/pages.json`.": [],
            "**Manager note:** `site/tools/x.py` is fine, `site/src/data/pages.json` is not allowed.": [],
            "**Manager note:** nothing else is allowed, `site/tools/x.py` included.": [],
            "**Manager note:** Allowed: `site/tools/x.py`, `site/src/data/pages.json`.":
                ["site/tools/x.py", "site/src/data/pages.json"],
        }
        for line, want in cases.items():
            with self.subTest(line=line):
                self.card("`site/src/data/a.json`", extra=line + "\n")
                rules = self.m.card_rules(self.base, "T1", self.tasks)
                self.assertEqual(rules["allowed"], ["site/src/data/a.json"] + want)
                self.assertEqual(rules["deletable"], [])
        # end to end: the probe line from the round-3 finding keeps the change flagged
        self.card("`site/src/data/a.json`", extra="**Manager note:** `site/tools/x.py` is not allowed.\n")
        (self.base / "site/tools/x.py").write_text("2", encoding="utf-8")
        self.assertIn("CHANGED  site/tools/x.py   <-- NOT in T1", self.compare())

    def test_manager_note_grants_only_inside_an_allowed_clause(self):
        # round 4: the forbidding word is not on any list; only the clause saying "allowed" grants
        cp = lambda l: self.m.card_paths(l, grant_only=True)
        y = (["site/y.css"], [])
        self.assertEqual(cp("**Manager note:** Editing `site/x.css` is prohibited, `site/y.css` is allowed."), y)
        self.assertEqual(cp("**Manager note:** `site/x.css` is off-limits, `site/y.css` is allowed."), y)
        self.assertEqual(cp("**Manager note:** `site/x.css` must stay untouched; `site/y.css` is allowed."), y)
        self.assertEqual(cp("**Manager note:** `site/a.js` is allowed; `site/b.js` is not."), (["site/a.js"], []))
        # still refused
        for line in ("`site/x.css` is not allowed.", "`site/y.css` is allowed, but `site/x.css` is not.",
                     "`site/x.css` is never allowed.", "Do not edit `site/x.css`, it is not allowed.",
                     "`site/x.css` must not be changed, no edits allowed.",
                     "No file other than `site/x.css` is allowed."):
            with self.subTest(line=line):
                self.assertNotIn("site/x.css", cp("**Manager note:** " + line)[0])
        # list items and "a, but not b, c"
        self.assertEqual(cp("**Manager note:** Allowed: `site/a.js`, `site/b.js` and `site/c.js`."),
                         (["site/a.js", "site/b.js", "site/c.js"], []))
        self.assertEqual(cp("**Manager note:** `site/a.js` is allowed, but not `site/b.js`, `site/c.js`."),
                         (["site/a.js"], []))
        self.assertEqual(cp("**Manager note:** `site/a.js`, but not `site/b.js`, `site/c.js`."), ([], []))
        # end to end: the prohibited file stays flagged
        self.card("`site/src/data/a.json`", extra="**Manager note:** Editing `site/tools/x.py` is prohibited, "
                                                  "`site/src/data/pages.json` is allowed.\n")
        rules = self.m.card_rules(self.base, "T1", self.tasks)
        self.assertEqual(rules["allowed"], ["site/src/data/a.json", "site/src/data/pages.json"])
        (self.base / "site/tools/x.py").write_text("2", encoding="utf-8")
        self.assertIn("CHANGED  site/tools/x.py   <-- NOT in T1", self.compare())

    def test_delete_list_paths_are_all_deletable(self):
        # round 4 (minor): "delete `a` or `b`" permits both removals
        self.assertEqual(self.m.card_paths(" delete `site/a.js` or `site/b.js`"), ([], ["site/a.js", "site/b.js"]))
        self.assertEqual(self.m.card_paths(" delete `site/a.js`, `site/b.js` and `site/c.js`; keep `site/d.js`"),
                         (["site/d.js"], ["site/a.js", "site/b.js", "site/c.js"]))
        self.assertEqual(self.m.card_paths(" do not delete `site/a.js` or `site/b.js`"), ([], []))

    def test_real_cards_manager_notes_grant_nothing_new(self):
        # no real card has a Manager-note "allowed" line today: the notes must add no path
        tasks = SITE.parent / "project" / "tasks"
        for card in sorted(tasks.glob("*.md")):
            text = card.read_text(encoding="utf-8")
            for line in re.findall(r"^\*\*Manager note.*$", text, re.M):
                with self.subTest(card=card.stem):
                    self.assertEqual(self.m.card_paths(line, grant_only=True), ([], []))

    def test_real_w7c_card_parses(self):
        rules = self.m.card_rules(SITE.parent, "W7c")
        self.assertIn("site/tools/kk/**", rules["allowed"])
        self.assertIn("project/qa/W7c/**", rules["allowed"])
        self.assertIn("site/tools/check_static.py", rules["allowed"])


if __name__ == "__main__":
    unittest.main()
