"""Tests for tools/check_static.py (W0). Standard library only.

Run from the site folder's parent:
    python -m unittest site/tools/tests/test_check_static.py
"""
import ast
import hashlib
import io
import json
import re
import shutil
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

TOOLS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOLS))
import check_static as cs  # noqa: E402

RULES = json.loads((TOOLS / "forbidden.json").read_text(encoding="utf-8"))
TOAST_D = RULES["toast_urls"]["dallas"]
TOAST_G = RULES["toast_urls"]["grapevine"]
ALCOHOL = RULES["alcohol_to_go_line"]
HOOKAH = RULES["hookah_line"]


# --------------------------------------------------------------------------- tiny image builders

def webp(extra_chunks=b"", vp8x_flags=None):
    body = b"WEBP"
    if vp8x_flags is not None:
        body += b"VP8X" + struct.pack("<I", 10) + bytes([vp8x_flags]) + b"\x00" * 9
    payload = b"\x2f\x00\x00\x00\x00"  # not a real image: the checker reads only the container
    body += b"VP8L" + struct.pack("<I", len(payload)) + payload + b"\x00"
    body += extra_chunks
    return b"RIFF" + struct.pack("<I", len(body)) + body


def chunk_riff(fourcc, data):
    pad = b"\x00" if len(data) % 2 else b""
    return fourcc + struct.pack("<I", len(data)) + data + pad


def png(extra=b""):
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"\x00\x00\x00\x00")
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + extra + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def png_chunk(t, d):
    return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)


def jpeg_with_gps():
    exif = b"Exif\x00\x00" + b"MM\x00\x2a\x00\x00\x00\x08" + b"GPS-test"
    app1 = b"\xff\xe1" + struct.pack(">H", len(exif) + 2) + exif
    return b"\xff\xd8" + app1 + b"\xff\xda\x00\x02" + b"\x00" * 4 + b"\xff\xd9"


# --------------------------------------------------------------------------- site builder

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>{title}</title>
<meta name="robots" content="noindex, nofollow">
<link rel="stylesheet" href="/assets/site.css"><link rel="icon" href="/favicon.png">
</head><body>
<div class="kk-preview-banner">PREVIEW ONLY</div>
<main>
{body}
</main></body></html>
"""

HOME_BODY = f"""<h1>Karmma &amp; Kocktails</h1>
<p><a href="/dallas/">Dallas</a> <a href="/menu/dallas/">Dallas menu</a> <a href="tel:+14697221100">Call</a> <a href="mailto:hi@example.com">Mail</a></p>
<p><a class="btn" href="{TOAST_G}">Order Grapevine pickup on Toast</a></p>
<img src="/assets/photos/a.webp" alt="A plate of momo" width="10" height="10">
<span class="kk-mark kk-mark--hours" data-loc="grapevine">[hours to confirm]</span>
<p><span class="kk-mark kk-mark--placeholder">[Grapevine happy hour times]</span></p>
"""

DALLAS_BODY = f"""<h1>Dallas</h1>
<p><a class="btn" href="{TOAST_D}">Order Dallas pickup or delivery on Toast</a></p>
<p class="legal">{ALCOHOL}</p>
<p class="legal">{HOOKAH}</p>
<span class="kk-mark kk-mark--hours" data-loc="dallas">[hours to confirm]</span>
"""

MENU_BODY = """<section data-loc="dallas"><p class="kk-mark kk-mark--price-menu">[Prices to confirm with the client]</p>
<ul class="items"><li class="kk-item"><h3>Momo</h3><p class="price">$14.99</p></li></ul></section>
<section data-loc="grapevine"><p class="kk-mark kk-mark--price-menu">[Prices to confirm with the client]</p>
<ul class="items"><li class="kk-item"><h3>Samosa</h3><p class="price">$10.99</p></li></ul></section>
"""


def build_site(tmp):
    root = Path(tmp) / "public"
    (root / "dallas").mkdir(parents=True)
    (root / "menu" / "dallas").mkdir(parents=True)
    (root / "assets" / "photos").mkdir(parents=True)
    (root / "index.html").write_text(PAGE.format(title="Home", body=HOME_BODY), encoding="utf-8")
    (root / "dallas" / "index.html").write_text(PAGE.format(title="Dallas", body=DALLAS_BODY), encoding="utf-8")
    (root / "menu" / "dallas" / "index.html").write_text(PAGE.format(title="Menu", body=MENU_BODY), encoding="utf-8")
    (root / "assets" / "site.css").write_text("body{background:#000}", encoding="utf-8")
    (root / "assets" / "photos" / "a.webp").write_bytes(webp())
    (root / "favicon.png").write_bytes(png())
    (root / "robots.txt").write_text("User-agent: *\nDisallow: /\n", encoding="utf-8")
    return root


def register(tmp, g_items=100, d_items=122, known=None):
    reg = {
        "price_marks": {"grapevine": {"menu_level": 1 if g_items else 0, "unconfirmed_items": g_items},
                        "dallas": {"menu_level": 1 if d_items else 0, "unconfirmed_items": d_items}},
        "hours_marks": [{"location": "grapevine", "pages": ["index.html"]},
                        {"location": "dallas", "pages": ["dallas/index.html"]}],
        "placeholders": [{"text": "[Grapevine happy hour times]", "pages": ["index.html"], "blocks_launch": False}],
        "known_issues": known or [],
    }
    path = Path(tmp) / "placeholders.json"
    path.write_text(json.dumps(reg), encoding="utf-8")
    return path


def data_dir(tmp, g_items=100, d_items=122, g_confirmed=0, d_confirmed=0, hours_confirmed=False):
    d = Path(tmp) / "src" / "data"
    d.mkdir(parents=True)

    def menu(n, confirmed):
        items = [{"id": f"dish-{i}", "name": f"Dish {i}", "price": 9.99, "variants": [],
                  "hidden": False, "confirmed": i < confirmed} for i in range(n)]
        items.append({"id": "hidden-one", "name": "Hidden", "price": 35, "variants": [], "hidden": True, "confirmed": False})
        return {"categories": [{"id": "all", "title": "All", "items": items}]}

    (d / "menu-grapevine.json").write_text(json.dumps(menu(g_items, g_confirmed)), encoding="utf-8")
    (d / "menu-dallas.json").write_text(json.dumps(menu(d_items, d_confirmed)), encoding="utf-8")
    (d / "hours.json").write_text(json.dumps({"grapevine": {"confirmed": hours_confirmed, "week": []},
                                              "dallas": {"confirmed": hours_confirmed, "week": []}}), encoding="utf-8")
    return d


def run(*argv):
    out = io.StringIO()
    code = cs.run([str(a) for a in argv], out=out)
    return code, out.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="kkcheck-")
        self.root = build_site(self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def edit(self, rel, old, new):
        p = self.root / rel
        text = p.read_text(encoding="utf-8")
        self.assertIn(old, text, f"test setup: {old!r} not in {rel}")
        p.write_text(text.replace(old, new, 1), encoding="utf-8")

    def preview(self, *extra):
        return run("--mode", "preview", "--root", self.root, *extra)

    def assertFails(self, rule, *extra, where=None):
        code, out = self.preview(*extra)
        self.assertEqual(code, 1, out)
        self.assertIn(f"FAIL  [{rule}", out)
        if where:
            self.assertIn(where, out)
        return out


# --------------------------------------------------------------------------- tests

class CleanSite(Base):
    def test_clean_preview_passes(self):
        code, out = self.preview()
        self.assertEqual(code, 0, out)
        self.assertIn("RESULT: PASS", out)

    def test_clean_preview_passes_with_register_and_data(self):
        code, out = self.preview("--register", register(self.tmp), "--data", data_dir(self.tmp))
        self.assertEqual(code, 0, out)

    def test_production_fails_with_reasons(self):
        code, out = run("--mode", "production", "--root", self.root)
        self.assertEqual(code, 1)
        for rule in ("production:noindex", "production:banner", "production:mark", "production:robots"):
            self.assertIn(f"[{rule}]", out)

    def test_two_runs_same_result(self):
        self.edit("index.html", "</main>", "<p>clover</p></main>")
        self.assertEqual(self.preview(), self.preview())


class Rule1Forbidden(Base):
    def test_each_term(self):
        for text, rule in [("Order on Clover", "forbidden:clover"), ("Halal chicken", "forbidden:halal"),
                           ("Gluten-free naan", "forbidden:gluten-free"), ("gluten free", "forbidden:gluten-free"),
                           ('<span class="tag">GF</span>', "forbidden:gf"), ("bottomless mimosas", "forbidden:bottomless"),
                           ("our hookah lounge", "forbidden:hookah-lounge"), ("Indoor hookah", "forbidden:indoor-hookah"),
                           ("Karma Fusion", "forbidden:karma-fusion"), ("cloveronline", "forbidden:cloveronline")]:
            with self.subTest(text=text):
                self.tearDown(); self.setUp()
                self.edit("index.html", "</main>", f"<p>{text}</p></main>")
                self.assertFails(rule, where="index.html:")

    def test_gf_whole_word_only(self):
        self.edit("index.html", "</main>", "<p>A gift for GFX fans</p></main>")
        code, out = self.preview()
        self.assertEqual(code, 0, out)

    def test_forbidden_in_data_and_karma_fusion_allowed_in_data(self):
        d = data_dir(self.tmp)
        m = json.loads((d / "menu-dallas.json").read_text())
        m["categories"][0]["items"][-1]["name"] = "Karma Fusion"
        (d / "menu-dallas.json").write_text(json.dumps(m))
        code, out = self.preview("--data", d)
        self.assertEqual(code, 0, out)
        m["categories"][0]["items"][0]["description"] = "Halal lamb"
        (d / "menu-dallas.json").write_text(json.dumps(m))
        self.assertFails("forbidden:halal", "--data", d, where="data/menu-dallas.json")

    def test_old_ban_still_holds_on_dallas_menu_page(self):
        """G2 opens only the exact tag and legend: free text on /menu/dallas/ still fails."""
        for text, rule in [("Gluten-free naan", "forbidden:gluten-free"), ("gluten free", "forbidden:gluten-free"),
                           ('<span class="tag">GF</span>', "forbidden:gf")]:
            with self.subTest(text=text):
                self.tearDown(); self.setUp()
                self.edit("menu/dallas/index.html", "</main>", f"<p>{text}</p></main>")
                self.assertFails(rule, where="menu/dallas/index.html:")

    def test_upgrade_insecure_requests(self):
        self.edit("index.html", "<title>", '<meta http-equiv="Content-Security-Policy" content="upgrade-insecure-requests"><title>')
        self.assertFails("forbidden:upgrade-insecure-requests", where="index.html:")

    def test_upgrade_insecure_requests_allowed_in_headers(self):
        (self.root / "_headers").write_text("/*\n  Content-Security-Policy: upgrade-insecure-requests\n")
        code, out = self.preview()
        self.assertEqual(code, 0, out)


# G2: the client-confirmed tag and legend, exact text, /menu/dallas/ only
GF_TAG = '<span class="mi__tag">Gluten-free</span>'
GF_LEGEND = '<p class="menu-key">Gluten-free: the dishes marked gluten-free on our Dallas menu.</p>'
GF_ITEM = f'<li class="kk-item"><h3>Dal Tadka</h3><p class="mi__desc">{GF_TAG} </p></li>'


class Rule1GlutenFreeTag(Base):
    def plant(self, rel="menu/dallas/index.html", item=GF_ITEM, legend=GF_LEGEND):
        self.edit(rel, '<ul class="items">', f'{legend}\n<ul class="items">{item}' if legend else f'<ul class="items">{item}')

    def add_grapevine_menu(self):
        d = self.root / "menu" / "grapevine"
        d.mkdir(parents=True)
        (d / "index.html").write_text(PAGE.format(title="Menu", body=MENU_BODY), encoding="utf-8")

    def test_tag_and_legend_pass_on_dallas_menu(self):
        self.plant()
        self.edit("menu/dallas/index.html", "</ul></section>", f"{GF_ITEM}\n{GF_ITEM}</ul></section>")
        code, out = self.preview()
        self.assertEqual(code, 0, out)

    def test_tag_and_legend_fail_on_every_other_page(self):
        self.add_grapevine_menu()
        for rel in ("index.html", "dallas/index.html", "menu/grapevine/index.html"):
            for legend, item in ((GF_LEGEND, ""), ("", GF_ITEM)):
                with self.subTest(page=rel, legend=bool(legend)):
                    self.tearDown(); self.setUp(); self.add_grapevine_menu()
                    if rel in ("index.html", "dallas/index.html"):
                        self.edit(rel, "</main>", f"{legend}<ul class=\"items\">{item}</ul></main>")
                    else:
                        self.plant(rel, item=item, legend=legend)
                    self.assertFails("forbidden:gluten-free", where=f"{rel}:")

    def test_flat_or_other_menu_urls_get_no_allowance(self):
        for rel in ("menu/dallas/print/index.html", "menu/index.html", "dallas.html"):
            with self.subTest(page=rel):
                self.tearDown(); self.setUp()
                p = self.root / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(PAGE.format(title="Menu", body=f"{GF_LEGEND}<ul class=\"items\">{GF_ITEM}</ul>"),
                             encoding="utf-8")
                self.assertFails("forbidden:gluten-free", where=f"{rel}:")

    def test_other_wordings_fail_on_dallas_menu(self):
        cases = [
            ('<span class="mi__tag">Gluten-Free</span>', None, "forbidden:gluten-free"),
            ('<span class="mi__tag">gluten-free</span>', None, "forbidden:gluten-free"),
            ('<span class="mi__tag">GLUTEN-FREE</span>', None, "forbidden:gluten-free"),
            ('<span class="mi__tag">Gluten free</span>', None, "forbidden:gluten-free"),
            ('<span class="mi__tag">GF</span>', None, "forbidden:gf"),
            ('<span class="tag">Gluten-free</span>', None, "forbidden:gluten-free"),
            ('<span class="veg">Gluten-free</span>', None, "forbidden:gluten-free"),
            (f'{GF_TAG} naan, Gluten-free', None, "forbidden:gluten-free"),
            ('', '<p class="menu-key">Gluten-free: the dishes marked gluten-free on our menu.</p>', "forbidden:gluten-free"),
            ('', '<p class="menu-key">Gluten-free: the dishes marked gluten-free on our Dallas menu. Safe for all.</p>',
             "forbidden:gluten-free"),
            ('', '<p class="menu-key">gluten-free: the dishes marked gluten-free on our Dallas menu.</p>', "forbidden:gluten-free"),
            ('', f'{GF_LEGEND}\n{GF_LEGEND}', "forbidden:gluten-free"),   # the legend only once
            # W7b: the G2 wording with the letters "GF" is no longer the allowed legend
            ('', '<p class="menu-key">Gluten-free: the dishes marked GF on our Dallas menu.</p>', "forbidden:gluten-free"),
            ('', '<p>All dishes marked GF.</p>', "forbidden:gf"),
        ]
        for tag, legend, rule in cases:
            with self.subTest(tag=tag, legend=legend):
                self.tearDown(); self.setUp()
                item = f'<li class="kk-item"><h3>Dal Tadka</h3><p class="mi__desc">{tag}</p></li>'
                self.plant(item=item, legend=legend if legend is not None else GF_LEGEND)
                self.assertFails(rule, where="menu/dallas/index.html:")

    def test_tag_and_legend_fail_in_json_ld_and_scripts_on_dallas_menu(self):
        for script in ('<script type="application/ld+json">{"name": "Dal Tadka", "x": "' + GF_TAG.replace('"', '\\"')
                       + '"}</script>',
                       '<script type="application/ld+json">\n{"suitableForDiet": "Gluten-free"}\n</script>',
                       '<script type="application/ld+json">{"d": ">Gluten-free: the dishes marked gluten-free on our Dallas menu.<"}</script>',
                       f"<script>var t = '{GF_TAG}';</script>"):
            with self.subTest(script=script):
                self.tearDown(); self.setUp()
                self.plant()
                self.edit("menu/dallas/index.html", "</main>", f"{script}\n</main>")
                self.assertFails("forbidden:gluten-free", where="menu/dallas/index.html:")

    def test_tag_on_same_line_as_script_gets_no_allowance(self):
        self.plant(item=f'<li class="kk-item"><h3>Dal Tadka</h3><p class="mi__desc">{GF_TAG}</p></li><script>1</script>')
        self.assertFails("forbidden:gluten-free", where="menu/dallas/index.html:")

    def test_tag_fails_in_css_js_and_text_files(self):
        for rel in ("assets/site.css", "assets/menu.js", "robots.txt", "menu/dallas/data.json"):
            with self.subTest(file=rel):
                self.tearDown(); self.setUp()
                p = self.root / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                with p.open("a", encoding="utf-8") as f:
                    f.write(f"\n/* {GF_TAG} */\n")
                self.assertFails("forbidden:gluten-free", where=f"{rel}:")

    def test_data_text_still_fails_and_flag_key_passes(self):
        d = data_dir(self.tmp)
        m = json.loads((d / "menu-dallas.json").read_text())
        m["categories"][0]["items"][0]["gluten_free"] = True
        (d / "menu-dallas.json").write_text(json.dumps(m))
        code, out = self.preview("--data", d)
        self.assertEqual(code, 0, out)
        for text in ("Gluten-free", GF_TAG, "Gluten-free: the dishes marked gluten-free on our Dallas menu."):
            with self.subTest(text=text):
                m["categories"][0]["items"][0]["description"] = text
                (d / "menu-dallas.json").write_text(json.dumps(m))
                self.assertFails("forbidden:gluten-free", "--data", d, where="data/menu-dallas.json")


class Rule2Hookah(Base):
    def test_hookah_heading_with_id_on_dallas_page(self):
        self.edit("dallas/index.html", "</main>", '<h2 id="menu-hookah">Hookah</h2></main>')
        out = self.assertFails("hookah:attr", where="dallas/index.html")
        self.assertIn("[hookah:text]", out)

    def test_exact_line_only_on_dallas_pages(self):
        self.edit("index.html", "</main>", f"<p>{HOOKAH}</p></main>")
        self.assertFails("hookah:page", where="index.html")

    def test_data_attribute(self):
        self.edit("dallas/index.html", "<h1>", '<h1 data-cat="hookah-menu">')
        self.assertFails("hookah:attr")


class Rule3Alcohol(Base):
    def test_delivery_wording(self):
        self.edit("dallas/index.html", ALCOHOL, ALCOHOL[:-1] + ", at pickup and delivery.")
        out = self.assertFails("alcohol:exact", where="dallas/index.html")
        self.assertIn("[alcohol:deliver]", out)

    def test_variant_count(self):
        self.edit("index.html", "</main>", "<p>Alcohol to go: 21 and older.</p></main>")
        out = self.assertFails("alcohol:variants")
        self.assertIn("2 different", out)

    def test_alcohol_delivery_sentence(self):
        self.edit("index.html", "</main>", "<p>We deliver alcohol to your door.</p></main>")
        self.assertFails("alcohol:deliver")

    def test_zero_variants_pass(self):
        """At most 1 variant: no alcohol to-go line at all is fine (W3a, SCOPE check 11)."""
        self.edit("dallas/index.html", f'<p class="legal">{ALCOHOL}</p>', "")
        code, out = self.preview()
        self.assertEqual(code, 0, out)
        self.assertNotIn("[alcohol", out)


MARKED_ALCOHOL = ('<div class="kk-mark kk-mark--placeholder" data-loc="dallas">'
                  '<p class="kk-mark__label">[Preview only, Dallas: client to confirm, question 4b]</p>'
                  f'<p class="kk-mark__content">{ALCOHOL}</p></div>')


class Rule3AlcoholPerLocation(Base):
    """W3a / SCOPE F4, check 11: alcohol to go per location from locations.json
    <loc>.alcohol_to_go_confirmed (needs --data)."""

    def data(self, dallas=False, grapevine=False):
        d = data_dir(self.tmp)
        (d / "locations.json").write_text(json.dumps({
            "grapevine": {"short": "Grapevine", "order_url": TOAST_G, "alcohol_to_go_confirmed": grapevine},
            "dallas": {"short": "Dallas", "order_url": TOAST_D, "alcohol_to_go_confirmed": dallas}}), encoding="utf-8")
        return d

    def production(self, *extra):
        return run("--mode", "production", "--root", self.root, *extra)

    def test_preview_plain_line_on_unconfirmed_location_fails(self):
        out = self.assertFails("alcohol:unmarked", "--data", self.data(), where="dallas/index.html")
        self.assertNotIn("[alcohol:location]", out)

    def test_preview_marked_line_fails(self):
        """W3d: the preview placeholder is gone, so a marked line on an unconfirmed location fails."""
        self.edit("dallas/index.html", f'<p class="legal">{ALCOHOL}</p>', MARKED_ALCOHOL)
        out = self.assertFails("alcohol:location", "--data", self.data(), where="dallas/index.html")
        self.assertNotIn("[alcohol:unmarked]", out)

    def test_preview_old_inline_mark_shape_fails(self):
        """The shape legal-notes.html wrote before W3d (label and line each in its own <p>, each
        inside a kk-mark--placeholder span) now fails in preview too."""
        self.edit("dallas/index.html", f'<p class="legal">{ALCOHOL}</p>',
                  '<div class="lp-legal__ph" data-loc="dallas">'
                  '<p><span class="kk-mark kk-mark--placeholder ph">[Preview only, Dallas: client to confirm, question 4b]</span></p>'
                  f'<p><span class="kk-mark kk-mark--placeholder ph">{ALCOHOL}</span></p></div>')
        out = self.assertFails("alcohol:location", "--data", self.data(), where="dallas/index.html")
        self.assertNotIn("[alcohol:unmarked]", out)

    def test_preview_no_line_passes_rule(self):
        """W3d: what legal-notes.html writes now (nothing) passes in preview."""
        self.edit("dallas/index.html", f'<p class="legal">{ALCOHOL}</p>', "")
        code, out = self.preview("--data", self.data())
        self.assertNotIn("[alcohol:", out)

    def test_preview_line_next_to_mark_is_plain(self):
        self.edit("dallas/index.html", f'<p class="legal">{ALCOHOL}</p>',
                  f'<p><span class="kk-mark kk-mark--placeholder ph">[Preview only]</span> {ALCOHOL}</p>')
        self.assertFails("alcohol:unmarked", "--data", self.data())

    def test_preview_mark_of_another_kind_does_not_count(self):
        self.edit("dallas/index.html", f'<p class="legal">{ALCOHOL}</p>',
                  MARKED_ALCOHOL.replace("kk-mark--placeholder", "kk-mark--email"))
        self.assertFails("alcohol:unmarked", "--data", self.data())

    def test_preview_menu_page_counts_as_location_page(self):
        # W3d: the location page carries no line now (a marked one would fail there too)
        self.edit("dallas/index.html", f'<p class="legal">{ALCOHOL}</p>', "")
        self.edit("menu/dallas/index.html", "<ul class=\"items\">", f"<p>{ALCOHOL}</p><ul class=\"items\">")
        out = self.assertFails("alcohol:unmarked", "--data", self.data(), where="menu/dallas/index.html")
        self.assertIn("FAIL  [alcohol:unmarked] menu/dallas/index.html", out)
        self.assertNotIn("FAIL  [alcohol:unmarked] dallas/", out)

    def test_preview_data_loc_attributes_text_on_shared_page(self):
        self.edit("index.html", "</main>", f'<div data-loc="grapevine"><p>{ALCOHOL}</p></div></main>')
        out = self.assertFails("alcohol:unmarked", "--data", self.data(dallas=True))
        self.assertIn("FAIL  [alcohol:unmarked] index.html", out)
        self.assertNotIn("FAIL  [alcohol:unmarked] dallas/", out)

    def test_preview_confirmed_location_plain_line_passes(self):
        code, out = self.preview("--data", self.data(dallas=True))
        self.assertEqual(code, 0, out)

    def test_production_line_on_unconfirmed_location_fails_even_marked(self):
        code, out = self.production("--data", self.data())
        self.assertEqual(code, 1)
        self.assertIn("FAIL  [alcohol:location] dallas/index.html", out)
        self.edit("dallas/index.html", f'<p class="legal">{ALCOHOL}</p>', MARKED_ALCOHOL)
        code, out = self.production("--data", self.data_again())
        self.assertIn("FAIL  [alcohol:location] dallas/index.html", out)

    def data_again(self, **kw):
        shutil.rmtree(Path(self.tmp) / "src", ignore_errors=True)
        return self.data(**kw)

    def test_production_confirmed_location_passes_rule(self):
        code, out = self.production("--data", self.data(dallas=True))
        self.assertNotIn("[alcohol:", out)

    def test_production_no_line_passes_rule(self):
        self.edit("dallas/index.html", f'<p class="legal">{ALCOHOL}</p>', "")
        code, out = self.production("--data", self.data())
        self.assertNotIn("[alcohol:", out)

    def test_without_data_rule_does_not_run(self):
        code, out = self.preview()
        self.assertEqual(code, 0, out)


class Rule4And6Links(Base):
    def test_schemes(self):
        for href in ("http://example.com/", "javascript:alert(1)", "//cdn.example.com/x.js", "data:text/html,hi"):
            with self.subTest(href=href):
                self.tearDown(); self.setUp()
                self.edit("index.html", "</main>", f'<a href="{href}">x</a></main>')
                self.assertFails("links:scheme", where="index.html:")

    def test_missing_internal_link_and_asset(self):
        self.edit("index.html", "</main>", '<a href="/catering/">Catering</a></main>')
        self.assertFails("links:missing", where="/catering/")
        self.tearDown(); self.setUp()
        self.edit("index.html", "a.webp", "missing.webp")
        self.assertFails("links:missing", where="missing.webp")


class Rule5Toast(Base):
    def test_dining_option_parameter(self):
        self.edit("index.html", f'href="{TOAST_G}"', f'href="{TOAST_G}?diningOption=takeout"')
        self.assertFails("toast:query", where="diningOption=takeout")

    def test_unknown_url(self):
        self.edit("index.html", "</main>", '<a href="https://order.toasttab.com/online/other-place">x</a></main>')
        self.assertFails("toast:unknown")

    def test_count(self):
        self.edit("dallas/index.html", f'href="{TOAST_D}"', 'href="/"')
        self.assertFails("toast:count", where="1 distinct")

    def test_allowed_urls_from_locations_json(self):
        d = data_dir(self.tmp)
        (d / "locations.json").write_text(json.dumps({"grapevine": {"order_url": TOAST_G},
                                                      "dallas": {"order_url": "https://order.toasttab.com/online/new-dallas"}}))
        self.assertFails("toast:unknown", "--data", d, where=TOAST_D)

    # D1 (item 8a): each location's own links.gift_card on /egiftcards/ is the only other Toast link allowed
    GIFT_G = "https://order.toasttab.com/egiftcards/grapevine-test"
    GIFT_D = "https://order.toasttab.com/egiftcards/dallas-test"

    def gift_data(self, g=GIFT_G, d=GIFT_D, d_order=TOAST_D):
        data = data_dir(self.tmp)
        (data / "locations.json").write_text(json.dumps({
            "grapevine": {"order_url": TOAST_G, "alcohol_to_go_confirmed": True,
                          "links": {"gift_card": g, "loyalty": ""}},
            "dallas": {"order_url": d_order, "alcohol_to_go_confirmed": True,
                       "links": {"gift_card": d, "loyalty": ""}}}), encoding="utf-8")
        return data

    def add_gift_links(self, *urls):
        self.edit("index.html", "</main>", "".join(f'<a href="{u}">Gift cards</a>' for u in urls) + "</main>")

    def test_gift_card_links_from_data_pass(self):
        self.add_gift_links(self.GIFT_G, self.GIFT_D)
        code, out = self.preview("--data", self.gift_data())
        self.assertEqual(code, 0, out)

    def test_gift_card_link_not_in_data_fails(self):
        self.add_gift_links(self.GIFT_G, self.GIFT_D, "https://order.toasttab.com/egiftcards/other-place")
        self.assertFails("toast:unknown", "--data", self.gift_data(), where="egiftcards/other-place")

    def test_gift_card_link_without_data_fails(self):
        self.add_gift_links(self.GIFT_G)
        self.assertFails("toast:unknown", where=self.GIFT_G)

    def test_gift_card_link_with_query_fails(self):
        self.add_gift_links(self.GIFT_G, self.GIFT_D + "?utm=x")
        self.assertFails("toast:query", "--data", self.gift_data(), where="utm=x")
        # a data value with '?' is never allowed either
        self.tearDown(); self.setUp()
        self.add_gift_links(self.GIFT_G, self.GIFT_D + "?utm=x")
        self.assertFails("toast:query", "--data", self.gift_data(d=self.GIFT_D + "?utm=x"))

    def test_gift_card_value_off_egiftcards_is_not_allowed(self):
        other = "https://order.toasttab.com/online/other-place"
        self.add_gift_links(self.GIFT_G, other)
        self.assertFails("toast:unknown", "--data", self.gift_data(d=other), where=other)

    def test_gift_card_set_but_missing_from_output_fails_count(self):
        self.add_gift_links(self.GIFT_G)
        self.assertFails("toast:count", "--data", self.gift_data(), where="expected exactly 4")

    def test_empty_gift_card_keeps_count_two(self):
        code, out = self.preview("--data", self.gift_data(g="", d=""))
        self.assertEqual(code, 0, out)

    def test_order_link_differs_from_data_still_fails_with_gift_cards(self):
        self.add_gift_links(self.GIFT_G, self.GIFT_D)
        self.assertFails("toast:unknown", "--data",
                         self.gift_data(d_order="https://order.toasttab.com/online/new-dallas"), where=TOAST_D)

    def test_other_toast_link_still_fails_with_gift_cards(self):
        self.add_gift_links(self.GIFT_G, self.GIFT_D, "https://www.toasttab.com/karma")
        self.assertFails("toast:unknown", "--data", self.gift_data(), where="www.toasttab.com/karma")


class Rule7Alt(Base):
    def test_img_without_alt(self):
        self.edit("index.html", ' alt="A plate of momo"', "")
        self.assertFails("img:alt", where="index.html:")


class Rule8Marks(Base):
    def test_price_conflict_mark_on_dish(self):
        self.edit("menu/dallas/index.html", '<p class="price">$14.99</p>',
                  '<p class="price">$14.99 <span class="kk-mark kk-mark--price-conflict">[price conflict]</span></p>')
        out = self.assertFails("marks:unknown-kind")
        self.assertIn("[marks:item-price]", out)

    def test_bracket_price_text_in_item(self):
        self.edit("menu/dallas/index.html", '<p class="price">$14.99</p>', "<p>[price to confirm: $8.99 or $4.99]</p>")
        self.assertFails("marks:item-price", where="menu/dallas/index.html")

    def test_data_conflict_key(self):
        d = data_dir(self.tmp)
        m = json.loads((d / "menu-dallas.json").read_text())
        m["categories"][0]["items"][0]["conflict"] = {"toast": 4.99}
        (d / "menu-dallas.json").write_text(json.dumps(m, indent=1))
        self.assertFails("data:conflict", "--data", d, where="data/menu-dallas.json")

    def test_register_by_kind_222_items(self):
        reg = register(self.tmp, 100, 122)
        data = json.loads(reg.read_text())
        self.assertEqual(len(data["price_marks"]), 2)
        self.assertTrue(all(set(v) == {"menu_level", "unconfirmed_items"} for v in data["price_marks"].values()))
        code, out = self.preview("--register", reg, "--data", data_dir(self.tmp, 100, 122))
        self.assertEqual(code, 0, out)

    def test_one_item_confirmed_without_register_update(self):
        reg = register(self.tmp, 100, 122)
        d = data_dir(self.tmp, 100, 122, d_confirmed=1)
        self.assertFails("marks:register-data", "--register", reg, "--data", d, where="121")

    def test_all_items_of_location_confirmed_expects_zero_marks(self):
        reg = register(self.tmp, 100, 0)
        d = data_dir(self.tmp, 100, 122, d_confirmed=122)
        out = self.assertFails("marks:price-menu", "--register", reg, "--data", d, where="dallas: 1 menu-level")
        self.assertIn("expects 0", out)
        self.edit("menu/dallas/index.html", '<p class="kk-mark kk-mark--price-menu">[Prices to confirm with the client]</p>\n<ul', "<ul")
        code, out = self.preview("--register", reg, "--data", d)
        self.assertEqual(code, 0, out)

    def test_data_counts_without_register(self):
        d = data_dir(self.tmp, 100, 122, d_confirmed=122)
        self.assertFails("marks:price-menu", "--data", d, where="dallas")

    def test_register_with_per_item_entries_rejected(self):
        reg = register(self.tmp)
        data = json.loads(reg.read_text())
        data["price_marks"]["dallas"]["items"] = ["momo"]
        reg.write_text(json.dumps(data))
        self.assertFails("register:shape", "--register", reg)

    def test_unregistered_placeholder(self):
        self.edit("index.html", "</main>", "<p>[Parking: client to confirm]</p></main>")
        self.assertFails("placeholder:unregistered", "--register", register(self.tmp), where="[Parking")

    def test_hours_mark_count(self):
        self.edit("dallas/index.html", '<span class="kk-mark kk-mark--hours" data-loc="dallas">[hours to confirm]</span>', "")
        self.assertFails("marks:hours", "--register", register(self.tmp), where="dallas")


class Rule9Mode(Base):
    def test_preview_needs_noindex_banner_robots(self):
        self.edit("index.html", '<meta name="robots" content="noindex, nofollow">', "")
        self.edit("index.html", '<div class="kk-preview-banner">PREVIEW ONLY</div>', "")
        (self.root / "robots.txt").write_text("User-agent: *\nAllow: /\n")
        out = self.assertFails("preview:noindex")
        self.assertIn("[preview:banner]", out)
        self.assertIn("[preview:robots]", out)

    def test_banner_in_comment_does_not_count(self):
        self.edit("index.html", '<div class="kk-preview-banner">PREVIEW ONLY</div>', "<!-- PREVIEW ONLY -->")
        self.assertFails("preview:banner", where="index.html")

    def test_production_domain_and_blocks_launch(self):
        self.edit("index.html", "</main>", '<a href="https://[domain]/">x</a><p>[owner story]</p></main>')
        reg = register(self.tmp)
        data = json.loads(reg.read_text())
        data["placeholders"].append({"text": "[owner story]", "pages": ["index.html"], "blocks_launch": True})
        reg.write_text(json.dumps(data))
        code, out = run("--mode", "production", "--root", self.root, "--register", reg)
        self.assertEqual(code, 1)
        for rule in ("production:domain", "production:blocks-launch", "production:placeholder"):
            self.assertIn(f"[{rule}]", out)


STUB = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Moved</title>
<link rel="canonical" href="https://www.example.com/dallas/">
<meta http-equiv="refresh" content="0; url=/dallas/">
<meta name="robots" content="noindex, follow">
</head><body><main><p><a href="/dallas/">Go to the Dallas page</a></p></main></body></html>
"""


class Rule9ProductionNoindex(Base):
    """W6 round 4: in production, noindex fails only on pages pages.json marks indexable (with --data);
    a page marked indexable: false may carry it; a page not in pages.json may carry it only when it is
    a redirect stub (meta refresh). Without pages.json every noindex fails, as before."""

    def setUp(self):
        super().setUp()
        (self.root / "menu" / "print").mkdir(parents=True)
        (self.root / "menu" / "print" / "index.html").write_text(
            PAGE.format(title="Print menu", body="<h1>Print</h1>"), encoding="utf-8")
        (self.root / "services").mkdir()
        (self.root / "services" / "index.html").write_text(STUB, encoding="utf-8")

    def pages_json(self, entries=None, write=True):
        d = data_dir(self.tmp)
        if entries is None:
            entries = [{"url": "/", "indexable": True}, {"url": "/dallas/", "indexable": True},
                       {"url": "/menu/dallas/", "indexable": True}, {"url": "/menu/print/", "indexable": False},
                       {"url": "/404.html", "indexable": False}]
        if write:
            (d / "pages.json").write_text(json.dumps({"pages": entries}), encoding="utf-8")
            # W7c: the stub page is a stub row of redirects.json (the stricter exemption needs both)
            (d / "redirects.json").write_text(json.dumps({"redirects": [
                {"from": "/services/", "to": "/dallas/", "stub": True, "note": "test"}]}), encoding="utf-8")
        return d

    def noindex_fails(self, *extra):
        code, out = run("--mode", "production", "--root", self.root, *extra)
        tag = "FAIL  [production:noindex]"
        return {line.split(tag, 1)[1].split()[0].rsplit(":", 1)[0] for line in out.splitlines() if tag in line}, out

    def test_indexable_true_page_with_noindex_fails(self):
        fails, out = self.noindex_fails("--data", self.pages_json())
        self.assertEqual(fails, {"index.html", "dallas/index.html", "menu/dallas/index.html"}, out)

    def test_indexable_false_page_may_carry_noindex(self):
        fails, out = self.noindex_fails("--data", self.pages_json())
        self.assertNotIn("menu/print/index.html", fails, out)

    def test_404_page_maps_to_its_pages_json_url(self):
        (self.root / "404.html").write_text(PAGE.format(title="Not found", body="<h1>404</h1>"), encoding="utf-8")
        fails, out = self.noindex_fails("--data", self.pages_json())
        self.assertNotIn("404.html", fails, out)

    def test_redirect_stub_not_in_pages_json_may_carry_noindex(self):
        fails, out = self.noindex_fails("--data", self.pages_json())
        self.assertNotIn("services/index.html", fails, out)

    def test_unlisted_page_without_refresh_fails(self):
        no_refresh = STUB.replace('<meta http-equiv="refresh" content="0; url=/dallas/">\n', "")
        self.assertNotIn("refresh", no_refresh)
        (self.root / "services" / "index.html").write_text(no_refresh, encoding="utf-8")
        fails, out = self.noindex_fails("--data", self.pages_json())
        self.assertIn("services/index.html", fails, out)

    def test_refresh_does_not_excuse_an_indexable_listed_page(self):
        self.edit("dallas/index.html", "<title>", '<meta http-equiv="refresh" content="0; url=/">\n<title>')
        fails, out = self.noindex_fails("--data", self.pages_json())
        self.assertIn("dallas/index.html", fails, out)

    def test_listed_page_without_indexable_key_counts_as_indexable(self):
        fails, out = self.noindex_fails("--data", self.pages_json([{"url": "/menu/print/"}]))
        self.assertIn("menu/print/index.html", fails, out)

    def test_pages_without_noindex_pass_and_none_is_required(self):
        for rel in ("index.html", "dallas/index.html", "menu/dallas/index.html", "menu/print/index.html"):
            self.edit(rel, '<meta name="robots" content="noindex, nofollow">', "")
        fails, out = self.noindex_fails("--data", self.pages_json())
        self.assertEqual(fails, set(), out)

    def test_without_data_every_noindex_fails_as_before(self):
        fails, out = self.noindex_fails()
        self.assertEqual(fails, {"index.html", "dallas/index.html", "menu/dallas/index.html",
                                 "menu/print/index.html", "services/index.html"}, out)

    def test_data_without_pages_json_every_noindex_fails(self):
        fails, out = self.noindex_fails("--data", self.pages_json(write=False))
        self.assertIn("menu/print/index.html", fails, out)
        self.assertIn("services/index.html", fails, out)

    def test_preview_rule_unchanged(self):
        self.edit("menu/print/index.html", '<meta name="robots" content="noindex, nofollow">', "")
        out = self.assertFails("preview:noindex", "--data", self.pages_json(), where="menu/print/index.html")
        self.assertNotIn("[production:noindex]", out)


class Rule10To12Images(Base):
    def test_jpg_in_output_plain_message(self):
        (self.root / "assets" / "photos" / "gps.jpg").write_bytes(jpeg_with_gps())
        out = self.assertFails("files:photo", where=cs.INTAKE_MSG)
        self.assertIn("APP1", out)

    def test_other_photo_types_and_png(self):
        for name in ("x.png", "x.heic", "x.gif", "x.mov", "x.mp4", "x.jpeg"):
            with self.subTest(name=name):
                self.tearDown(); self.setUp()
                (self.root / "assets" / name).write_bytes(b"0")
                self.assertFails("files:photo", where=cs.INTAKE_MSG)

    def test_unknown_type(self):
        (self.root / "notes.md").write_text("x")
        self.assertFails("files:type", where="notes.md")

    def test_photo_in_src_static(self):
        d = data_dir(self.tmp)
        photos = d.parent / "static" / "photos"
        photos.mkdir(parents=True)
        (photos / "new.jpg").write_bytes(jpeg_with_gps())
        self.assertFails("files:photo", "--data", d, where="src/static/photos/new.jpg")

    def test_webp_exif_chunk(self):
        (self.root / "assets" / "photos" / "a.webp").write_bytes(webp(chunk_riff(b"EXIF", b"MM\x00\x2aGPS")))
        self.assertFails("image-meta", where="EXIF chunk")

    def test_webp_xmp_chunk_and_flags(self):
        (self.root / "assets" / "photos" / "a.webp").write_bytes(webp(chunk_riff(b"XMP ", b"<x/>"), vp8x_flags=0x0C))
        out = self.assertFails("image-meta", where="XMP chunk")
        self.assertIn("EXIF flag", out)

    def test_clean_webp_passes_meta(self):
        self.assertEqual(cs.image_metadata_problems(webp(), ".webp"), [])
        self.assertEqual(cs.image_metadata_problems(png(), ".png"), [])

    def test_png_icon_exif_and_xmp(self):
        (self.root / "favicon.png").write_bytes(png(png_chunk(b"eXIf", b"MM\x00\x2a")))
        self.assertFails("image-meta", where="eXIf")
        (self.root / "favicon.png").write_bytes(png(png_chunk(b"iTXt", b"XML:com.adobe.xmp\x00\x00\x00\x00\x00<x/>")))
        self.assertFails("image-meta", where="XMP iTXt")

    def _photos_json(self, d, register_id="RP-001", sha=None):
        sha = sha or hashlib.sha256((self.root / "assets" / "photos" / "a.webp").read_bytes()).hexdigest()
        (d / "photos.json").write_text(json.dumps({"photos": [{"key": "a", "register_id": register_id, "alt": "x",
                                                               "files": [{"path": "photos/a.webp", "sha256": sha}]}]}))

    def test_photo_table_hash(self):
        d = data_dir(self.tmp)
        self._photos_json(d)
        code, out = self.preview("--data", d)
        self.assertEqual(code, 0, out)
        self._photos_json(d, sha="0" * 64)
        self.assertFails("photo-table:hash", "--data", d, where="assets/photos/a.webp")

    def test_photo_table_skipped_before_photos_json(self):
        code, out = self.preview("--data", data_dir(self.tmp))
        self.assertEqual(code, 0, out)
        self.assertIn("Photo table rule skipped", out)

    def test_register_id_null_fails_in_production_only(self):
        d = data_dir(self.tmp)
        self._photos_json(d, register_id=None)
        code, out = self.preview("--data", d)
        self.assertEqual(code, 0, out)
        code, out = run("--mode", "production", "--root", self.root, "--data", d)
        self.assertIn("[photo-table:register]", out)


class KnownIssues(Base):
    def test_known_issue_waived_in_preview_not_production(self):
        self.edit("index.html", "</main>", "<p>Clover</p></main>")
        reg = register(self.tmp, known=[{"rule": "forbidden:clover", "page": "index.html", "owner_card": "W2b"}])
        code, out = self.preview("--register", reg)
        self.assertEqual(code, 0, out)
        self.assertIn("KNOWN [forbidden:clover]", out)
        self.assertIn("owner W2b", out)
        code, out = run("--mode", "production", "--root", self.root, "--register", reg)
        self.assertIn("FAIL  [forbidden:clover]", out)

    def test_known_issue_only_for_its_page(self):
        self.edit("dallas/index.html", "</main>", "<p>Clover</p></main>")
        reg = register(self.tmp, known=[{"rule": "forbidden:clover", "page": "index.html", "owner_card": "W2b"}])
        self.assertFails("forbidden:clover", "--register", reg, where="dallas/index.html")

    def test_known_issue_match_text(self):
        self.edit("index.html", f'href="{TOAST_G}"', f'href="{TOAST_G}?diningOption=takeout"')
        known = [{"rule": "toast:query", "page": "*", "match": "?diningOption=takeout", "owner_card": "W2b"}]
        code, out = self.preview("--register", register(self.tmp, known=known))
        self.assertEqual(code, 0, out)
        self.edit("dallas/index.html", f'href="{TOAST_D}"', f'href="{TOAST_D}?diningOption=delivery"')
        self.assertFails("toast:query", "--register", register(self.tmp, known=known), where="diningOption=delivery")

    def _fail_lines(self, rule, rel):
        """Line numbers of the FAIL entries for `rule` on page `rel` (run without a register)."""
        code, out = self.preview()
        return [int(m) for m in re.findall(r"FAIL  \[" + re.escape(rule) + r"\] " + re.escape(rel) + r":(\d+)", out)]

    def test_known_issue_lines_waive_only_todays_lines(self):
        """Card plant: a new Grapevine ?diningOption=takeout link fails in preview mode even
        though takeout links are a known issue, because the waiver lists today's lines only."""
        self.edit("index.html", f'href="{TOAST_G}"', f'href="{TOAST_G}?diningOption=takeout"')
        lines = self._fail_lines("toast:query", "index.html")
        self.assertEqual(len(lines), 1)
        known = [{"rule": "toast:query", "page": "*", "match": "?diningOption=takeout",
                  "lines": {"index.html": lines}, "owner_card": "W2b"}]
        code, out = self.preview("--register", register(self.tmp, known=known))
        self.assertEqual(code, 0, out)
        # new takeout link on a new line of another page
        self.edit("dallas/index.html", "</main>",
                  f'\n<a href="{TOAST_G}?diningOption=takeout">Order</a>\n</main>')
        self.assertFails("toast:query", "--register", register(self.tmp, known=known), where="dallas/index.html:")

    def test_known_issue_lines_second_copy_on_same_line_fails(self):
        self.edit("index.html", f'href="{TOAST_G}"', f'href="{TOAST_G}?diningOption=takeout"')
        lines = self._fail_lines("toast:query", "index.html")
        known = [{"rule": "toast:query", "page": "*", "match": "?diningOption=takeout",
                  "lines": {"index.html": lines}, "owner_card": "W2b"}]
        self.edit("index.html", f'href="{TOAST_G}?diningOption=takeout">',
                  f'href="{TOAST_G}?diningOption=takeout"><a href="{TOAST_G}?diningOption=takeout">again</a>')
        out = self.assertFails("toast:query", "--register", register(self.tmp, known=known), where=f"index.html:{lines[0]}")
        self.assertEqual(out.count("FAIL  [toast:query]"), 1, out)
        self.assertEqual(out.count("KNOWN [toast:query]"), 1, out)

    def test_hookah_every_occurrence_on_a_waived_line(self):
        """A waiver for today's hookah text on a long minified line must not hide a new
        hookah phrase planted on that same line."""
        self.edit("dallas/index.html", "</main>", "<p><span>Do you have hookah?</span> Ask us.</p></main>")
        lines = self._fail_lines("hookah:text", "dallas/index.html")
        self.assertEqual(len(lines), 1)
        known = [{"rule": "hookah:text", "page": "dallas/index.html", "match": "Do you have hookah?",
                  "lines": {"dallas/index.html": lines}, "owner_card": "W3a"}]
        code, out = self.preview("--register", register(self.tmp, known=known))
        self.assertEqual(code, 0, out)
        self.edit("dallas/index.html", "Do you have hookah?</span>",
                  "Do you have hookah?</span><b>Grapevine hookah nights every Friday</b>")
        out = self.assertFails("hookah:text", "--register", register(self.tmp, known=known),
                               where=f"dallas/index.html:{lines[0]}")
        self.assertIn("KNOWN [hookah:text]", out)
        self.assertIn("hookah nights", out.split("FAIL  [hookah:text]")[1].splitlines()[0])

    def test_hookah_each_occurrence_reported_without_register(self):
        self.edit("dallas/index.html", "</main>", "<p>hookah one, hookah two</p></main>")
        code, out = self.preview()
        self.assertEqual(out.count("FAIL  [hookah:text]"), 2, out)

    def test_known_issue_max(self):
        self.edit("index.html", "</main>", "<p>Clover</p>\n<p>Clover</p>\n</main>")
        known = [{"rule": "forbidden:clover", "page": "index.html", "max": 1, "owner_card": "W2b"}]
        out = self.assertFails("forbidden:clover", "--register", register(self.tmp, known=known))
        self.assertEqual(out.count("FAIL  [forbidden:clover]"), 1, out)

    def test_unused_known_issue_reported(self):
        reg = register(self.tmp, known=[{"rule": "toast:query", "page": "*", "owner_card": "W2b"}])
        code, out = self.preview("--register", reg)
        self.assertEqual(code, 0, out)
        self.assertIn("did not occur", out)


class StdlibOnly(unittest.TestCase):
    def test_imports_are_standard_library(self):
        tree = ast.parse((TOOLS / "check_static.py").read_text(encoding="utf-8"))
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                names.add(node.module.split(".")[0])
        names.discard("__future__")
        self.assertTrue(names <= set(sys.stdlib_module_names), names - set(sys.stdlib_module_names))


if __name__ == "__main__":
    unittest.main()
