"""Static menus, the one menu-level price mark / guest note, menu search script (W2c).

    site/.venv/Scripts/python.exe -m unittest discover -s site/tools/tests -p "test_menu.py"

Pages are rendered with build.render_pages() into a temporary folder (preview and production),
from the real data or from an in-memory copy changed by the test. A full production build cannot
pass before W6 (hours, emails, story gates), so production is checked at the render step.
"""
import copy
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parent.parent
SITE = TOOLS.parent
sys.path.insert(0, str(TOOLS))

import build  # noqa: E402
from kk import marks as marks_mod, menu as menu_mod, pages, render  # noqa: E402
from kk.data import load_all  # noqa: E402
import asset_names  # noqa: E402

DATA_DIR = SITE / "src" / "data"
MENU_PAGES = {"grapevine": "menu/grapevine/index.html", "dallas": "menu/dallas/index.html"}


def visible_items(data, loc):
    return [it for c in data["menus"][loc]["categories"] for it in c["items"] if not it.get("hidden")]


def first_item(data, loc, pred=lambda it: True):
    for c in data["menus"][loc]["categories"]:
        for it in c["items"]:
            if pred(it):
                return it
    raise AssertionError("no such item")


def unconfirmed_copy(data):
    """Throwaway copy with every item unconfirmed (the pre-D1 state), so the mark/note tests keep
    their proof whatever the real `confirmed` flags say."""
    data = copy.deepcopy(data)
    for m in data["menus"].values():
        for c in m["categories"]:
            for it in c["items"]:
                it["confirmed"] = False
    return data


def render_all(data, mode):
    """{output path: html} of every buildable page, plus the build warnings."""
    tmp = Path(tempfile.mkdtemp(prefix="kk-w2c-"))
    try:
        pages_doc = pages.load_pages(DATA_DIR / "pages.json")
        built, _marks, _table, _hrs, warnings = build.render_pages(SITE, data, pages_doc, mode, tmp)
        out = {p.relative_to(tmp).as_posix(): p.read_text(encoding="utf-8") for p in tmp.rglob("*.html")}
        return out, warnings
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main_of(html):
    return html.split('id="main"', 1)[1].split("</main>", 1)[0]


def items_html(html):
    """The <li class="mi kk-item ..."> blocks of a menu page."""
    return re.findall(r'<li class="mi kk-item[^"]*" data-item-id="[^"]+".*?\n</li>', html, re.S)


# ------------------------------------------------------------------ menu context (Python)
class MenuContext(unittest.TestCase):
    def setUp(self):
        self.data = copy.deepcopy(load_all(DATA_DIR))

    def test_counts_match_data(self):
        for loc in ("grapevine", "dallas"):
            m = menu_mod.menu_context(self.data, loc, render.money)
            vis = visible_items(self.data, loc)
            self.assertEqual(m["count"], len(vis), loc)
            self.assertEqual(sum(len(c["dishes"]) for c in m["categories"]), len(vis), loc)
            self.assertEqual(m["unconfirmed"], sum(1 for it in vis if it["confirmed"] is not True), loc)

    def test_hidden_item_left_out(self):
        it = first_item(self.data, "dallas")
        it["hidden"] = True
        m = menu_mod.menu_context(self.data, "dallas", render.money)
        ids = [d["id"] for c in m["categories"] for d in c["dishes"]]
        self.assertNotIn(it["id"], ids)

    def test_hookah_category_refused(self):
        # bypasses the validator on purpose (defence in depth)
        self.data["menus"]["dallas"]["categories"].append(
            {"id": "shisha", "name": "Hookah Menu", "note": "", "bar": True,
             "items": [dict(first_item(self.data, "dallas"), id="x-1", name="Mint")]})
        self.data["menus"]["dallas"]["categories"].append(
            {"id": "hookah-2", "name": "Lounge", "note": "", "bar": True,
             "items": [dict(first_item(self.data, "dallas"), id="x-2", name="Mint 2")]})
        m = menu_mod.menu_context(self.data, "dallas", render.money)
        self.assertFalse([c for c in m["categories"] if "hookah" in (c["id"] + c["name"]).lower()])
        self.assertNotIn("x-1", [d["id"] for c in m["categories"] for d in c["dishes"]])
        self.assertEqual(len(m["warnings"]), 2)
        self.assertIn("SCOPE A5", m["warnings"][0])

    def test_price_views(self):
        money = render.money
        self.assertEqual(menu_mod.price_view({"price": 10.99, "variants": []}, money),
                         {"kind": "single", "main": "$10.99"})
        v = menu_mod.price_view({"price": None, "variants": [{"label": "Chicken", "price": 19.99},
                                                              {"label": "Lamb", "price": 21.99}]}, money)
        self.assertEqual(v["kind"], "variants")
        self.assertTrue(v["from"])
        self.assertEqual(v["variants"], [{"label": "Chicken", "price": "$19.99"}, {"label": "Lamb", "price": "$21.99"}])
        self.assertEqual(menu_mod.price_view({"price": None, "variants": [], "price_on_request": True}, money),
                         {"kind": "ask", "main": "Ask for price"})

    def test_placeholder_category_preview_only(self):
        # G1 filled the real Grapevine bar placeholder; the proof runs on a throwaway copy with an
        # empty placeholder category placed before the last real one (numbering must stay 01, 02, ...)
        data = copy.deepcopy(self.data)
        cats = data["menus"]["grapevine"]["categories"]
        cats.insert(len(cats) - 1, {"id": "bar", "name": "Cocktails, Wine & Beer", "note": "", "bar": True,
                                    "placeholder": {"placeholder": "Grapevine drinks menu: client to supply",
                                                    "blocks_launch": False}, "items": []})
        pre = menu_mod.menu_context(data, "grapevine", render.money, preview=True)
        prod = menu_mod.menu_context(data, "grapevine", render.money, preview=False)
        self.assertIn("bar", [c["id"] for c in pre["categories"]])
        self.assertNotIn("bar", [c["id"] for c in prod["categories"]])
        self.assertEqual([c["number"] for c in prod["categories"]],
                         [f"{n:02d}" for n in range(1, len(prod["categories"]) + 1)])

    def test_type_targets(self):
        d = menu_mod.menu_context(self.data, "dallas", render.money)
        self.assertEqual(d["types"], {"happy-hour": "happy-hour", "drinks": "cocktails"})
        # G1: Grapevine now has its bar menu, so it targets like Dallas
        g = menu_mod.menu_context(self.data, "grapevine", render.money, preview=False)
        self.assertEqual(g["types"], {"happy-hour": "happy-hour", "drinks": "cocktails"})
        # without any bar section (copy): ?type=drinks falls back to the non-alcoholic drinks section
        data = copy.deepcopy(self.data)
        m = data["menus"]["grapevine"]
        m["categories"] = [c for c in m["categories"] if not c.get("bar")]
        g = menu_mod.menu_context(data, "grapevine", render.money, preview=False)
        self.assertEqual(g["types"], {"drinks": "drinks"})


# ------------------------------------------------------------------ rendered pages
class PreviewPages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = load_all(DATA_DIR)
        cls.html, cls.warnings = render_all(cls.data, "preview")
        cls.html_unconfirmed, _ = render_all(unconfirmed_copy(cls.data), "preview")

    def test_menu_pages_built(self):
        for rel in ("menu/index.html", "menu/print/index.html", *MENU_PAGES.values()):
            self.assertIn(rel, self.html)

    def test_every_visible_item_in_html(self):
        for loc, rel in MENU_PAGES.items():
            h = self.html[rel]
            got = re.findall(r'data-item-id="([^"]+)"', h)
            want = [it["id"] for it in visible_items(self.data, loc)]
            self.assertEqual(got, want, loc)
            self.assertIn(f">{len(want)} dishes and drinks in {self.data['locations'][loc]['short']}.<", h)

    def test_menu_level_mark_follows_real_data(self):
        """Real data: one mark while any visible item is unconfirmed, none once all are confirmed (D1: Dallas)."""
        for loc, rel in MENU_PAGES.items():
            want = 1 if any(it["confirmed"] is not True for it in visible_items(self.data, loc)) else 0
            self.assertEqual(self.html[rel].count("kk-mark--price-menu"), want, loc)
            for li in items_html(self.html[rel]):
                self.assertNotIn("kk-mark", li)

    def test_one_menu_level_mark_and_none_in_items(self):
        for loc, rel in MENU_PAGES.items():
            h = self.html_unconfirmed[rel]
            self.assertEqual(h.count("kk-mark--price-menu"), 1, loc)
            self.assertIn(f'class="kk-mark kk-mark--price-menu ph" data-loc="{loc}">{marks_mod.PRICE_MENU_TEXT}<', h)
            items = items_html(h)
            self.assertEqual(len(items), len(visible_items(self.data, loc)))
            for li in items:
                self.assertNotIn("kk-mark", li)
                self.assertNotIn("[price", li.lower())
                self.assertNotIn("kk-note", li)
        for rel in ("menu/index.html", "menu/print/index.html"):
            self.assertNotIn("kk-mark--price-menu", self.html_unconfirmed[rel])
            self.assertNotIn("kk-mark--price-menu", self.html[rel])

    def test_sections_and_rail(self):
        for loc, rel in MENU_PAGES.items():
            h = self.html[rel]
            m = menu_mod.menu_context(self.data, loc, render.money)
            for c in m["categories"]:
                self.assertIn(f'id="menu-{c["id"]}"', h)
                self.assertIn(f'href="#menu-{c["id"]}"', h)

    def test_no_hookah_on_dallas_menu(self):
        h = self.html[MENU_PAGES["dallas"]]
        line = self.data["site"]["legal"]["hookah"]
        self.assertNotIn("hookah", h.replace(line, "").lower())
        for m in re.finditer(r'(?:id|href|data-[a-z-]+)="([^"]*)"', h):
            self.assertNotIn("hookah", m.group(1).lower())

    def test_no_karma_fusion(self):
        for rel, h in self.html.items():
            self.assertNotIn("Karma Fusion", h, rel)

    def test_variant_prices_rendered(self):
        it = first_item(self.data, "grapevine", lambda i: len(i["variants"]) > 1 and not i["hidden"])
        li = next(x for x in items_html(self.html[MENU_PAGES["grapevine"]]) if f'data-item-id="{it["id"]}"' in x)
        for v in it["variants"]:
            self.assertIn(f"{v['label']} <b>{render.money(v['price'])}</b>", li)
        one = first_item(self.data, "dallas", lambda i: len(i["variants"]) == 1 and not i["hidden"])
        li = next(x for x in items_html(self.html[MENU_PAGES["dallas"]]) if f'data-item-id="{one["id"]}"' in x)
        self.assertIn(f'({one["variants"][0]["label"]})', li)
        self.assertIn(render.money(one["variants"][0]["price"]), li)

    def test_vegetarian_tag(self):
        h = self.html[MENU_PAGES["dallas"]]
        veg = [it["id"] for it in visible_items(self.data, "dallas") if it["vegetarian"]]
        tagged = re.findall(r'data-item-id="([^"]+)" data-veg>', h)
        self.assertEqual(tagged, veg)
        for li in items_html(h):
            self.assertEqual("data-veg" in li.split(">", 1)[0], '<span class="veg">Vegetarian</span>' in li)

    def test_photos_only_through_helper(self):
        table = self.data["photos"]
        keys = {e["key"] for e in table["photos"] if e.get("files") and e.get("approved") is not False}
        for loc, rel in MENU_PAGES.items():
            want = [it for it in visible_items(self.data, loc) if it["photo_rights_ok"] and it["photo"] in keys]
            items = items_html(self.html[rel])
            with_img = [li for li in items if "<img " in li]
            self.assertEqual(len(with_img), len(want), loc)
            for it in want:
                li = next(x for x in items if f'data-item-id="{it["id"]}"' in x)
                self.assertIn(f'alt="{it["photo_alt"]}"', li.replace("&#39;", "'"))
                self.assertIn('src="/assets/photos/', li)
                self.assertIn('loading="lazy"', li)

    def test_canonical_self(self):
        dom = self.data["site"]["domain"]
        for rel, url in (("menu/index.html", "/menu/"), (MENU_PAGES["grapevine"], "/menu/grapevine/"),
                         (MENU_PAGES["dallas"], "/menu/dallas/")):
            self.assertIn(f'<link rel="canonical" href="{dom}{url}">', self.html[rel])

    def test_chooser_and_print(self):
        c = main_of(self.html["menu/index.html"])
        self.assertIn('href="/menu/grapevine/"', c)
        self.assertIn('href="/menu/dallas/"', c)
        p = self.html["menu/print/index.html"]
        self.assertIn('<meta name="robots" content="noindex, nofollow">', p)
        self.assertEqual(re.findall(r'href="(/menu/[a-z]+/)" data-menu-print-loc="([a-z]+)"', p),
                         [("/menu/grapevine/", "grapevine"), ("/menu/dallas/", "dallas")])

    def test_stylesheet_and_script(self):
        for rel in MENU_PAGES.values():
            # W7: one hashed sheet per page (menu.css among its parts) and the hashed menu.js
            self.assertEqual(len(asset_names.sheet_hrefs(self.html[rel])), 1)
            self.assertIn("menu.css", asset_names.sheet_parts(self.html[rel]))
            self.assertEqual(len(asset_names.script_tags(self.html[rel], "menu.js")), 1)
            self.assertNotIn("preload", self.html[rel].split("</head>")[0].replace("modulepreload", ""))
        self.assertNotIn("menu.css", asset_names.sheet_parts(self.html["index.html"]))
        # W7 round 2: the home-only rules moved from style.css to home.css (exact list, still no menu.css)
        self.assertEqual(asset_names.sheet_parts(self.html["index.html"]), ["style.css", "home.css"])


class ProductionPages(unittest.TestCase):
    def test_guest_note_follows_real_data(self):
        """Real data: the guest note shows only on a menu with a visible unconfirmed item (D1: none on Dallas)."""
        data = load_all(DATA_DIR)
        html, _ = render_all(data, "production")
        for loc, rel in MENU_PAGES.items():
            want = 1 if any(it["confirmed"] is not True for it in visible_items(data, loc)) else 0
            self.assertEqual(html[rel].count(marks_mod.PRICE_NOTE_TEXT), want, loc)
            self.assertNotIn("kk-mark", html[rel])

    def test_one_guest_note_per_menu(self):
        data = unconfirmed_copy(load_all(DATA_DIR))
        html, _ = render_all(data, "production")
        for loc, rel in MENU_PAGES.items():
            h = html[rel]
            self.assertEqual(h.count(marks_mod.PRICE_NOTE_TEXT), 1, loc)
            self.assertIn(f'<p class="kk-note" data-loc="{loc}">{marks_mod.PRICE_NOTE_TEXT}</p>', h)
            self.assertNotIn("kk-mark", h)
            for li in items_html(h):
                self.assertNotIn("kk-note", li)
            self.assertNotIn("[", re.sub(r"<[^>]+>", "", main_of(h)))   # no placeholder text either

    def test_note_gone_when_location_confirmed(self):
        data = unconfirmed_copy(load_all(DATA_DIR))
        for c in data["menus"]["grapevine"]["categories"]:
            for it in c["items"]:
                it["confirmed"] = True
        html, _ = render_all(data, "production")
        self.assertNotIn(marks_mod.PRICE_NOTE_TEXT, html[MENU_PAGES["grapevine"]])
        self.assertEqual(html[MENU_PAGES["dallas"]].count(marks_mod.PRICE_NOTE_TEXT), 1)
        pre, _ = render_all(data, "preview")
        self.assertNotIn("kk-mark--price-menu", pre[MENU_PAGES["grapevine"]])
        self.assertEqual(pre[MENU_PAGES["dallas"]].count("kk-mark--price-menu"), 1)

    def test_hidden_unconfirmed_items_do_not_count(self):
        data = copy.deepcopy(load_all(DATA_DIR))
        for c in data["menus"]["grapevine"]["categories"]:
            for it in c["items"]:
                it["confirmed"] = True
        it = first_item(data, "grapevine")
        it["confirmed"], it["hidden"] = False, True
        html, _ = render_all(data, "production")
        self.assertNotIn(marks_mod.PRICE_NOTE_TEXT, html[MENU_PAGES["grapevine"]])
        self.assertNotIn(f'data-item-id="{it["id"]}"', html[MENU_PAGES["grapevine"]])
        self.assertNotIn(f">{it['name']}<", main_of(html[MENU_PAGES["grapevine"]]))


class PlantedCases(unittest.TestCase):
    def test_price_on_request_renders_ask(self):
        data = copy.deepcopy(load_all(DATA_DIR))
        it = first_item(data, "dallas", lambda i: i["price"] is not None and not i["hidden"])
        it.update(price=None, variants=[], price_on_request=True)
        html, _ = render_all(data, "preview")
        li = next(x for x in items_html(html[MENU_PAGES["dallas"]]) if f'data-item-id="{it["id"]}"' in x)
        self.assertIn('<span class="mi__ask">Ask for price</span>', li)

    def test_planted_hookah_category_not_rendered(self):
        data = copy.deepcopy(load_all(DATA_DIR))
        data["menus"]["dallas"]["categories"].append(
            {"id": "hookah", "name": "Hookah", "note": "", "bar": True,
             "items": [dict(first_item(data, "dallas"), id="hk-1", name="Double Apple")]})
        html, warnings = render_all(data, "preview")
        h = html[MENU_PAGES["dallas"]]
        self.assertNotIn("menu-hookah", h)
        self.assertNotIn("Double Apple", h)
        self.assertTrue(any("hookah" in w.lower() for w in warnings))


# ------------------------------------------------------------------ G2 gluten-free tag (Dallas only)
# The 31 Dallas main-menu dishes the client confirmed (CLIENT-ANSWERS.md third message row 4, card G2 list).
GF_DALLAS = {
    "veg-appetizers": ["mustang-potatoes", "crispy-brussels-sprouts"],
    "soup-salad": ["lentil-soup", "tikka-salad", "mix-salad"],
    "himalayan": ["sekuwa-set", "choila-set"],
    "tandoori": ["lamb-chops", "tandoori-shrimp", "chicken-tandoori", "paneer-kebab"],
    "veg-entrees": ["paneer-tikka-masala", "butter-paneer", "palak-paneer", "kadhai-paneer", "matar-paneer",
                    "imperial-korma", "dal-makhani", "dal-tadka", "channa-masala", "aloo-gobi-masala", "okra-masala"],
    "nonveg-entrees": ["butter-chicken-shrimp", "chicken-tikka-masala", "rogan-josh", "karmas-himalayan-curry",
                       "korma", "saag", "vindaloo", "malabari-curry", "egg-masala"],
}
GF_NOT = ["crispy-brussels-sprouts-2", "mustang-spiced-potatoes", "kadhai", "himalayan-thakali-set",
          "kids-tikka-masala"]
GF_TAG = '<span class="mi__tag">Gluten-free</span>'
GF_LEGEND = '<p class="menu-key">Gluten-free: the dishes marked gluten-free on our Dallas menu.</p>'


class GlutenFreeTag(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = load_all(DATA_DIR)
        cls.html, _ = render_all(cls.data, "preview")
        cls.prod, _ = render_all(cls.data, "production")

    def test_exactly_the_31_dishes_in_data(self):
        want = {(c, i) for c, ids in GF_DALLAS.items() for i in ids}
        self.assertEqual(len(want), 31)
        got = {(c["id"], it["id"]) for c in self.data["menus"]["dallas"]["categories"] for it in c["items"]
               if it.get("gluten_free") is True}
        self.assertEqual(got, want)
        for c in self.data["menus"]["grapevine"]["categories"]:
            for it in c["items"]:
                self.assertNotIn("gluten_free", it, it["id"])

    def test_31_tags_on_dallas_menu_on_the_right_dishes(self):
        want = [i for ids in GF_DALLAS.values() for i in ids]
        for html in (self.html, self.prod):
            h = html[MENU_PAGES["dallas"]]
            self.assertEqual(h.count(GF_TAG), 31)
            tagged = [re.search(r'data-item-id="([^"]+)"', li).group(1) for li in items_html(h) if GF_TAG in li]
            self.assertEqual(sorted(tagged), sorted(want))
            for iid in GF_NOT:
                li = next(x for x in items_html(h) if f'data-item-id="{iid}"' in x)
                self.assertNotIn("Gluten", li, iid)

    def test_legend_and_allergy_sentence_once(self):
        allergen = self.data["site"]["legal"]["allergen"]
        for html in (self.html, self.prod):
            h = html[MENU_PAGES["dallas"]]
            self.assertEqual(h.count(GF_LEGEND), 1)
            self.assertEqual(h.count(allergen), 1)
            # the legend sits above the first section, the allergy sentence below the list
            self.assertLess(h.index(GF_LEGEND), h.index('class="menu-cat'))
            self.assertGreater(h.index(allergen), h.rindex('class="menu-cat'))

    def test_word_nowhere_else(self):
        for html in (self.html, self.prod):
            for rel, h in html.items():
                rest = h.replace(GF_TAG, "").replace(GF_LEGEND, "") if rel == MENU_PAGES["dallas"] else h
                self.assertNotIn("gluten", rest.lower(), rel)
                self.assertNotIn("celiac", rest.lower(), rel)
                self.assertIsNone(re.search(r"(?<![A-Za-z0-9])GF(?![A-Za-z0-9])", rest), rel)

    def test_no_diet_markup_in_json_ld(self):
        for rel, h in self.html.items():
            for block in re.findall(r'<script type="application/ld\+json"[^>]*>(.*?)</script>', h, re.S):
                self.assertNotIn("gluten", block.lower(), rel)
                self.assertNotIn("diet", block.lower(), rel)

    def test_planted_flag_on_grapevine_not_rendered(self):
        """Defence in depth: even if the validator let one through, only Dallas shows the tag."""
        data = copy.deepcopy(self.data)
        first_item(data, "grapevine", lambda i: not i["hidden"])["gluten_free"] = True
        html, _ = render_all(data, "preview")
        self.assertNotIn("Gluten", html[MENU_PAGES["grapevine"]])
        m = menu_mod.menu_context(data, "grapevine", render.money)
        self.assertEqual(m["gluten_free"], 0)

    def test_no_legend_without_tagged_dishes(self):
        data = copy.deepcopy(self.data)
        for c in data["menus"]["dallas"]["categories"]:
            for it in c["items"]:
                it.pop("gluten_free", None)
        html, _ = render_all(data, "preview")
        self.assertNotIn("Gluten", html[MENU_PAGES["dallas"]])


# ------------------------------------------------------------------ menu.js rules
class MenuScript(unittest.TestCase):
    JS = (SITE / "src" / "static" / "js" / "menu.js").read_text(encoding="utf-8")

    def test_no_drawing(self):
        for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "KK_MENU", "menu-data"):
            self.assertNotIn(banned, self.JS)

    def test_aliases_and_whole_words(self):
        self.assertIn("momos: 'momo'", self.JS)
        self.assertIn("chilli: 'chili'", self.JS)
        self.assertIn("split(/[^a-z0-9]+/)", self.JS)     # words, so "lassi" never matches "Classic"
        self.assertIn(".mi__n", self.JS)                   # name and description only, never the heading
        self.assertIn(".mi__d", self.JS)
        self.assertNotIn("menu-cat__title", self.JS)


class NoConflicts(unittest.TestCase):
    def test_no_conflict_in_data(self):
        for p in DATA_DIR.glob("*.json"):
            self.assertNotIn("conflict", p.read_text(encoding="utf-8").lower(), p.name)

    def test_no_conflict_in_menu_code(self):
        for p in (TOOLS / "kk" / "menu.py", SITE / "src" / "static" / "js" / "menu.js",
                  SITE / "src" / "templates" / "partials" / "menu-section.html",
                  SITE / "src" / "templates" / "pages" / "menu-location.html"):
            self.assertNotIn("conflict", p.read_text(encoding="utf-8").lower(), p.name)
        self.assertNotIn("conflict", "".join(marks_mod.KINDS))


if __name__ == "__main__":
    unittest.main()
