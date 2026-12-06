"""Build engine, templates, order partial and marks (W2b).

    site/.venv/Scripts/python.exe -m unittest discover -s site/tools/tests -p "test_render.py"

Full builds run on a throwaway copy of site/src (and of project/placeholders.json when it exists),
never on the real public/.
"""
import copy
import io
import json
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parent.parent
SITE = TOOLS.parent
REGISTER = SITE.parent / "project" / "placeholders.json"
TEMPLATES = SITE / "src" / "templates"
sys.path.insert(0, str(TOOLS))

import build  # noqa: E402
from kk import hours, marks as marks_mod, pages, render  # noqa: E402
from kk.data import load_all  # noqa: E402
from kk.photos import PhotoTable  # noqa: E402
import asset_names  # noqa: E402


def templates_text():
    return {p.relative_to(TEMPLATES).as_posix(): p.read_text(encoding="utf-8") for p in TEMPLATES.rglob("*.html")}


class Throwaway:
    """tmp/site/src (copy) + tmp/project/placeholders.json (copy, when present)."""

    def __init__(self):
        self.dir = Path(tempfile.mkdtemp(prefix="kk-w2b-"))
        self.site = self.dir / "site"
        shutil.copytree(SITE / "src", self.site / "src")
        if REGISTER.is_file():
            (self.dir / "project").mkdir()
            shutil.copyfile(REGISTER, self.dir / "project" / "placeholders.json")

    def data_file(self, name):
        return self.site / "src" / "data" / name

    def edit_json(self, name, fn):
        p = self.data_file(name)
        doc = json.loads(p.read_text(encoding="utf-8"))
        fn(doc)
        p.write_text(json.dumps(doc, indent=2), encoding="utf-8")

    def build(self, *args):
        out = io.StringIO()
        code = build.run(list(args), site=self.site, stream=out)
        return code, out.getvalue()

    def page(self, rel):
        return (self.site / "public" / rel).read_text(encoding="utf-8")

    def stubs(self):
        """Output paths of the W6 redirect stub pages (redirects.json rows with stub true)."""
        p = self.data_file("redirects.json")
        if not p.is_file():
            return set()
        rows = json.loads(p.read_text(encoding="utf-8")).get("redirects") or []
        return {pages.out_path(r["from"]) for r in rows if r.get("stub")}

    def pages(self):
        """Every built page from pages.json (the W6 redirect stubs are tested in test_redirects.py)."""
        stubs = self.stubs()
        return {rel: p.read_text(encoding="utf-8") for p in (self.site / "public").rglob("*.html")
                if (rel := p.relative_to(self.site / "public").as_posix()) not in stubs}

    def close(self):
        shutil.rmtree(self.dir, ignore_errors=True)


def needs_register(test):
    return unittest.skipUnless(REGISTER.is_file(), "project/placeholders.json not present (client repo / CI)")(test)


# ------------------------------------------------------------------ template rules
class TemplateRules(unittest.TestCase):
    def test_no_safe_filter_or_markup(self):
        self.assertEqual(render.banned_problems(TEMPLATES), [])
        for name, text in templates_text().items():
            self.assertIsNone(re.search(r"\|\s*safe\b", text), name)
            self.assertNotIn("Markup(", text, name)

    def test_safe_filter_refused(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "x.html").write_text("{{ name|safe }}", encoding="utf-8")
            with self.assertRaises(render.RenderError):
                render.make_env(d)
            Path(d, "x.html").write_text("{{ Markup(name) }}", encoding="utf-8")
            with self.assertRaises(render.RenderError):
                render.make_env(d)

    def test_no_facts_in_templates(self):
        for name, text in templates_text().items():
            self.assertNotIn("toasttab.com", text, name)
            self.assertNotIn("@gmail.com", text, name)
            self.assertIsNone(re.search(r"\(?\d{3}\)?[ .-]\d{3}-\d{4}", text), name)
            self.assertIsNone(re.search(r"\$\d", text), name)
            self.assertNotIn("clover", text.lower(), name)
            self.assertIsNone(re.search(r'href="[^"]*\.html', text), name)
            self.assertNotIn("?loc=", text, name)

    def test_only_order_partial_writes_order_links(self):
        for name, text in templates_text().items():
            if name == "partials/order-buttons.html":
                self.assertIn("order_link(", text)
                continue
            self.assertNotIn("order_link(", text, name)
            self.assertNotIn("toasttab", text, name)
            self.assertNotIn('data-href="order', text, name)
            self.assertNotIn("Toast", text, name)

    def test_marks_refuse_other_kinds(self):
        m = marks_mod.Marks("preview")
        for kind in ("price-menu", "hours", "placeholder", "email"):
            self.assertIn("kk-mark--" + kind, str(m.mark(kind, "[x]")))
        for kind in ("price", "price-item", "conflict", "note", ""):
            with self.assertRaises(ValueError):
                m.mark(kind, "[x]")
            with self.assertRaises(ValueError):
                m.block(kind, "x")

    def test_marks_production(self):
        m = marks_mod.Marks("production")
        self.assertEqual(str(m.mark("hours", "[hours to confirm]")), "")
        self.assertEqual(str(m.placeholder("Gift card link: client to supply")), "")
        self.assertIn('class="kk-note"', str(m.price_menu("dallas", 3)))
        self.assertEqual(str(m.price_menu("dallas", 0)), "")
        self.assertNotIn("kk-mark", str(m.prices_note()))
        m.placeholder("owner story: client to supply", blocks_launch=True, gate="story")
        self.assertEqual(m.blocking(), [("[owner story: client to supply]", "story")])

    def test_mark_block_form(self):
        out = str(marks_mod.Marks("preview").block("placeholder", "[Label]", "Content <b>", loc="dallas"))
        self.assertTrue(out.startswith('<div class="kk-mark kk-mark--placeholder kk-mark--block" data-loc="dallas">'))
        self.assertIn('<p class="kk-mark__label">[Label]</p>', out)
        self.assertIn("Content &lt;b&gt;", out)

    def test_price_menu_preview(self):
        out = str(marks_mod.Marks("preview").price_menu("grapevine", 95))
        self.assertIn("kk-mark kk-mark--price-menu", out)
        self.assertIn("[Prices to confirm with the client]", out)


# ------------------------------------------------------------------ escaping and StrictUndefined
class Escaping(unittest.TestCase):
    def env(self):
        return render.make_env(TEMPLATES)

    def test_name_renders_as_text(self):
        env = self.env()
        tpl = env.from_string('{% from "partials/order-buttons.html" import button %}{{ button("x", L, "row", true) }}')
        L = {"short": "<b>x</b>", "order_url": "https://order.toasttab.com/online/x", "delivery_on_toast": False}
        out = tpl.render(L=L)
        self.assertIn("&lt;b&gt;x&lt;/b&gt;", out)
        self.assertNotIn("<b>x</b>", out)

    def test_unsafe_link_refused(self):
        env = self.env()
        tpl = env.from_string('{% from "partials/order-buttons.html" import button %}{{ button("x", L) }}')
        for url in ("javascript:alert(1)", "http://order.toasttab.com/online/x", "https://order.toasttab.com/online/x?diningOption=takeout"):
            with self.assertRaises(ValueError):
                tpl.render(L={"short": "X", "order_url": url, "delivery_on_toast": False})

    def test_missing_developer_field_fails(self):
        from jinja2 import UndefinedError
        env = self.env()
        tpl = env.from_string('{% from "partials/order-buttons.html" import button %}{{ button("x", L) }}')
        with self.assertRaises(UndefinedError):
            tpl.render(L={"order_url": "https://order.toasttab.com/online/x", "delivery_on_toast": False})


# ------------------------------------------------------------------ home signature resolution
class Signature(unittest.TestCase):
    def setUp(self):
        self.data = load_all(SITE / "src" / "data")

    def test_all_resolve(self):
        plates, cocktails, warnings, unconfirmed = pages.resolve_signature(self.data, render.money)
        self.assertEqual(warnings, [])
        self.assertEqual(len(plates), 6)
        self.assertEqual(len(cocktails), 8)           # 12-03: four Dallas and four Grapevine cocktails
        self.assertEqual(set(plates[0]["prices"]), {"grapevine", "dallas"})

    def test_missing_and_hidden_skipped_with_warning(self):
        d = copy.deepcopy(self.data)
        cats = d["menus"]["dallas"]["categories"]
        for c in cats:
            c["items"] = [i for i in c["items"] if i["id"] != "karma-sutra"]          # deleted
            for i in c["items"]:
                if i["id"] == "karma-colada":
                    i["hidden"] = True                                                # hidden
        plates, cocktails, warnings, _ = pages.resolve_signature(d, render.money)
        self.assertEqual(len(cocktails), 6)
        self.assertEqual(warnings, [
            "dallas:karma-sutra is shown on the home page. It is now deleted, so the home page shows one dish fewer.",
            "Karma Colada is shown on the home page. It is now hidden, so the home page shows one dish fewer."])

    # --- exact wording per case (owner decision 12-01: a shared plate stays, the warning says so)
    STAYS = ("{n} is shown on the home page. It is now hidden, so its plate stays on the home page "
             "and shows \"Not on the {s} menu\".")
    UNSURE = ("{n} is shown on the home page. It is now deleted, so the home page shows one dish fewer, or, "
              "if it shared a plate with the other restaurant, that plate stays and shows \"Not on the {s} menu\".")
    FEWER = "{n} is shown on the home page. It is now {st}, so the home page shows one dish fewer."

    def change(self, hide=(), delete=(), extra_ids=()):
        d = copy.deepcopy(self.data)
        d["site"]["home"]["signature_ids"] = list(d["site"]["home"]["signature_ids"]) + list(extra_ids)
        for loc, m in d["menus"].items():
            for c in m["categories"]:
                c["items"] = [i for i in c["items"] if f"{loc}:{i['id']}" not in delete]
                for i in c["items"]:
                    if f"{loc}:{i['id']}" in hide:
                        i["hidden"] = True
        html, warnings = self.render_home(d)
        _p, _c, direct, _u = pages.resolve_signature(d, render.money)
        self.assertEqual(warnings, direct)
        return html, warnings

    def test_shared_plate_hidden_at_one(self):
        html, w = self.change(hide={"grapevine:chicken-65"})
        self.assertEqual(w, [self.STAYS.format(n="Chicken 65", s="Grapevine")])
        self.assertEqual(html.count('<li class="plate-card'), 6)
        self.assertIn('data-not-for="grapevine"', html)   # 12-03: no price line any more; the card is hidden for Grapevine

    def test_shared_plate_deleted_at_one(self):
        html, w = self.change(delete={"dallas:chicken-65"})
        self.assertEqual(w, [self.UNSURE.format(n="dallas:chicken-65", s="Dallas")])
        self.assertEqual(html.count('<li class="plate-card'), 6)
        self.assertIn('data-not-for="dallas"', html)   # 12-03: no price line any more; the card is hidden for Dallas

    def test_pair_with_different_ids_hidden(self):
        html, w = self.change(hide={"dallas:butter-chicken-shrimp"})
        self.assertEqual(w, [self.STAYS.format(n="Butter Chicken / Shrimp", s="Dallas")])
        self.assertEqual(html.count('<li class="plate-card'), 6)
        self.assertIn('data-not-for="dallas"', html)   # 12-03: no price line any more; the card is hidden for Dallas
        html, w = self.change(hide={"grapevine:butter-chicken"})
        self.assertEqual(w, [self.STAYS.format(n="Butter Chicken", s="Grapevine")])
        self.assertIn('data-not-for="grapevine"', html)   # 12-03: no price line any more; the card is hidden for Grapevine

    def test_pair_with_different_ids_deleted(self):
        html, w = self.change(delete={"grapevine:butter-chicken"})
        self.assertEqual(w, [self.UNSURE.format(n="grapevine:butter-chicken", s="Grapevine")])
        self.assertEqual(html.count('<li class="plate-card'), 6)
        self.assertIn('data-not-for="grapevine"', html)   # 12-03: no price line any more; the card is hidden for Grapevine

    def test_shared_plate_hidden_at_both(self):
        html, w = self.change(hide={"grapevine:chicken-65", "dallas:chicken-65"})
        self.assertEqual(w, [self.FEWER.format(n="Chicken 65", st="hidden")] * 1)   # same text once
        self.assertEqual(html.count('<li class="plate-card'), 5)
        self.assertNotIn("data-not-for", html)

    def test_shared_plate_deleted_at_both(self):
        html, w = self.change(delete={"grapevine:chicken-65", "dallas:chicken-65"})
        self.assertEqual(w, [self.FEWER.format(n="grapevine:chicken-65", st="deleted"),
                             self.FEWER.format(n="dallas:chicken-65", st="deleted")])
        self.assertEqual(html.count('<li class="plate-card'), 5)
        self.assertNotIn("data-not-for", html)

    def test_hidden_at_one_deleted_at_other(self):
        html, w = self.change(hide={"grapevine:butter-chicken"}, delete={"dallas:butter-chicken-shrimp"})
        self.assertEqual(w, [self.FEWER.format(n="Butter Chicken", st="hidden"),
                             self.FEWER.format(n="dallas:butter-chicken-shrimp", st="deleted")])
        self.assertEqual(html.count('<li class="plate-card'), 5)

    def test_unshared_dish_and_cocktail(self):
        html, w = self.change(hide={"dallas:vegetable-pakora", "dallas:karma-colada"},
                              extra_ids=["dallas:vegetable-pakora"])
        self.assertEqual(w, [self.FEWER.format(n="Karma Colada", st="hidden"),
                             self.FEWER.format(n="Vegetable Pakora", st="hidden")])
        html, w = self.change(delete={"dallas:vegetable-pakora", "dallas:karma-colada"},
                              extra_ids=["dallas:vegetable-pakora"])
        self.assertEqual(w, [self.FEWER.format(n="dallas:karma-colada", st="deleted"),
                             self.FEWER.format(n="dallas:vegetable-pakora", st="deleted")])
        self.assertEqual(html.count('<li class="plate-card'), 6)

    def test_pairing_does_not_depend_on_photo_key(self):
        """W2p note 2: removing or changing a photo never changes how many plates the home page shows."""
        for photos in ({"grapevine:butter-chicken": "", "dallas:butter-chicken-shrimp": ""},
                       {"grapevine:butter-chicken": "a", "dallas:butter-chicken-shrimp": "b"},
                       {"grapevine:chicken-65": "x", "dallas:chicken-65": ""}):
            d = copy.deepcopy(self.data)
            for loc, m in d["menus"].items():
                for c in m["categories"]:
                    for i in c["items"]:
                        if f"{loc}:{i['id']}" in photos:
                            i["photo"] = photos[f"{loc}:{i['id']}"]
            plates, _c, warnings, _u = pages.resolve_signature(d, render.money)
            self.assertEqual(len(plates), 6, photos)
            self.assertEqual(warnings, [])
            bc = [p for p in plates if p["name"] == "Butter Chicken"]
            self.assertEqual(len(bc), 1)
            self.assertEqual(set(bc[0]["prices"]), {"grapevine", "dallas"})

    def test_data_and_pages_print_the_same_text_once(self):
        """kk/data.py reports the same warnings as kk/pages.py; build.py joins them without repeats."""
        from kk.data import signature_warnings
        d = copy.deepcopy(self.data)
        for c in d["menus"]["grapevine"]["categories"]:
            for i in c["items"]:
                if i["id"] == "chicken-65":
                    i["hidden"] = True
        from_data = signature_warnings(d["site"]["home"]["signature_ids"], d["menus"], d["locations"])
        _p, _c, from_pages, _u = pages.resolve_signature(d, render.money)
        self.assertEqual(from_data, from_pages)
        self.assertEqual(list(dict.fromkeys(from_data + from_pages)), [self.STAYS.format(n="Chicken 65", s="Grapevine")])

    def render_home(self, data):
        with tempfile.TemporaryDirectory() as d:
            pages_doc = pages.load_pages(SITE / "src" / "data" / "pages.json")
            pages_doc = dict(pages_doc, pages=[p for p in pages_doc["pages"] if p["url"] == "/"])
            built, *_rest, warnings = build.render_pages(SITE, data, pages_doc, "preview", d)
            return Path(d, "index.html").read_text(encoding="utf-8"), warnings

    def test_one_plate_fewer(self):
        d = copy.deepcopy(self.data)
        d["site"]["home"]["signature_ids"] = [s for s in d["site"]["home"]["signature_ids"]] + ["dallas:no-such-dish"]
        for c in d["menus"]["grapevine"]["categories"] + d["menus"]["dallas"]["categories"]:
            c["items"] = [i for i in c["items"] if i["id"] != "chicken-65"]
        html, warnings = self.render_home(d)
        self.assertEqual(html.count('<li class="plate-card'), 5)
        self.assertIn("Five plates", html)
        self.assertEqual(len(warnings), 3)

    def test_section_absent_when_none_left(self):
        d = copy.deepcopy(self.data)
        d["site"]["home"]["signature_ids"] = ["dallas:gone-1", "grapevine:gone-2"]
        html, warnings = self.render_home(d)
        self.assertNotIn('id="signature"', html)
        self.assertNotIn("Signature plates", html)
        self.assertNotIn("plate-card", html)
        self.assertNotIn("kbar__list", html)
        self.assertEqual(len(warnings), 2)


class HappyHourValues(unittest.TestCase):
    """W7b: `days` holds the days only; `menu_line` adds the note without its end punctuation (. ! ?)."""

    def hh(self, days, note=None):
        hh = {"from": "16:00", "to": "19:00", "days": days}
        if note is not None:
            hh["note"] = note
        data = {"hours": {"x": {"happy_hour": hh}}, "menus": {"x": {"categories": []}}}
        return pages.happy_hour(data, "x", {}, str, lambda t: t)

    def test_days_only_and_menu_line(self):
        every = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"]
        for note, line in (("In December: Friday and Saturday only", "every day. In December: Friday and Saturday only"),
                           ("Closed on holidays.", "every day. Closed on holidays"),
                           ("Ask about specials!", "every day. Ask about specials"),
                           ("Open late?", "every day. Open late"),
                           ("Really?!.", "every day. Really"),
                           ("", "every day"), (None, "every day")):
            with self.subTest(note=note):
                r = self.hh(every, note)
                self.assertEqual(r["days"], "every day")
                self.assertEqual(r["days_cap"], "Every day")
                self.assertEqual(r["menu_line"], line)
                self.assertNotIn("!.", r["menu_line"] + ".")
                self.assertNotIn("?.", r["menu_line"] + ".")
        r = self.hh(["fri", "sat"], "Bar only")
        self.assertEqual((r["days"], r["menu_line"]), ("Friday, Saturday", "Friday, Saturday. Bar only"))
        r = self.hh([], "Bar only")
        self.assertEqual((r["days"], r["menu_line"]), ("", ""))   # no days: the template shows the placeholder


# ------------------------------------------------------------------ full builds on a throwaway copy
@needs_register
class FullBuild(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.t = Throwaway()
        cls.code, cls.log = cls.t.build("--mode", "preview")
        cls.html = cls.t.pages() if cls.code == 0 else {}
        cls.data = load_all(cls.t.site / "src" / "data")

    @classmethod
    def tearDownClass(cls):
        cls.t.close()

    def test_preview_passes(self):
        self.assertEqual(self.code, 0, self.log)
        self.assertEqual(set(self.html), {"index.html", "grapevine/index.html", "dallas/index.html",
                                          "order/index.html", "catering/index.html",
                                          "menu/index.html", "menu/grapevine/index.html",
                                          "menu/dallas/index.html", "menu/print/index.html",   # W2c menu pages
                                          "happy-hour/index.html", "private-events/index.html",
                                          "contact/index.html", "reserve/index.html", "privacy/index.html",
                                          "accessibility/index.html", "404.html",   # W3b new pages
                                          "about/index.html"})   # W3c
        robots = (self.t.site / "public" / "robots.txt").read_text(encoding="utf-8")
        self.assertIn("Disallow: /", robots)
        for name, h in self.html.items():
            self.assertIn('<meta name="robots" content="noindex, nofollow">', h, name)
            self.assertIn("kk-preview-banner", h, name)

    def test_contact_accessibility_option_a(self):
        # W3b owner decision (option A): accessibility is its own page; /contact/ keeps one contact line only
        h = self.html["contact/index.html"]
        h = h[h.index("<main"):h.index("</main>")]   # the footer's legal line links /accessibility/ too
        self.assertEqual(h.count("Trouble using this website?"), 1)
        self.assertNotIn('id="access"', h)
        self.assertNotIn('href="#access"', h)
        self.assertEqual(h.count('href="/accessibility/"'), 1)

    def test_order_links(self):
        want = {k: L["order_url"] for k, L in self.data["locations"].items()}
        # D1: a location's own gift card link (answer 6c) is the only other Toast link it may carry
        gifts = {k: (L.get("links") or {}).get("gift_card") for k, L in self.data["locations"].items()}
        gifts = {k: v for k, v in gifts.items() if v}
        seen, seen_gift = set(), set()
        for name, h in self.html.items():
            for m in re.finditer(r'<a [^>]*href="(https://order\.toasttab\.com[^"]*)"[^>]*data-loc="([a-z]+)"', h):
                if "/egiftcards/" in m.group(1):
                    self.assertEqual(m.group(1), gifts.get(m.group(2)), name)
                    seen_gift.add(m.group(1))
                    continue
                self.assertEqual(m.group(1), want[m.group(2)], name)
                seen.add(m.group(1))
            self.assertNotIn("?diningOption", h)
            self.assertNotIn("clover", h.lower())
            self.assertNotIn("[Dallas delivery: client to confirm]", h)
            for m in re.finditer(r'href="([^"]*toasttab[^"]*)"', h):
                self.assertNotIn("?", m.group(1))
        self.assertEqual(len(seen), 2)
        self.assertEqual(seen_gift, set(gifts.values()))

    def test_gift_card_buttons(self):
        # W4b: home and /order/ show one gift card button per location whose links.gift_card is set,
        # each with its own data-loc and exact link; no rewards or loyalty text anywhere on any page (W7b: was main only)
        gifts = {k: L["links"]["gift_card"] for k, L in self.data["locations"].items() if L["links"].get("gift_card")}
        self.assertTrue(gifts)
        for name in ("index.html", "order/index.html"):
            h = self.html[name]
            for k, url in gifts.items():
                self.assertIn(f'href="{url}" data-loc="{k}"', h, name)
                self.assertIn(f"Gift card, {self.data['locations'][k]['short']}", h, name)
        self.assertNotIn("[Gift card link: client to supply]", "".join(self.html.values()))
        for name, h in self.html.items():
            # W7b: the whole page (header, main, footer, mobile bar), not only <main>
            self.assertIsNotNone(re.search(r"<main\b.*?</main>", h, re.S), name)
            self.assertIsNone(re.search(r"reward|loyalty", h, re.I), name)

    def test_wording(self):
        d = self.html["dallas/index.html"]
        self.assertIn("Order <span class=\"vh\">Dallas </span>pickup or delivery on Toast", d)
        self.assertIn("Pickup and delivery through Toast", d)
        g = self.html["grapevine/index.html"]
        self.assertIn("Order <span class=\"vh\">Grapevine </span>pickup on Toast", g)
        self.assertNotIn("delivery", re.sub(r"<[^>]+>", " ", g.split('id="main"')[1].split("</main>")[0]).lower())

    def test_order_label_one_flex_item(self):
        # The order links are inline-flex: the label must be ONE child span, or the space
        # next to the hidden .vh span is dropped ("Orderpickup on Toast", W2b round 2).
        for name, h in self.html.items():
            for m in re.finditer(r'<a [^>]*data-href="order"[^>]*>(.*?)</a>', h, re.S):
                inner = re.sub(r"<svg.*?</svg>", "", m.group(1), flags=re.S)
                # G3: the header / bottom bar direct link reads "Order online" with the rest in a hidden span inside the label
                self.assertRegex(inner, r'^<span[^>]*>Order .*on Toast(</span>)?</span>$', (name, inner))

    def test_scripts_off_location_facts(self):
        for loc in ("grapevine", "dallas"):
            L = self.data["locations"][loc]
            h = self.html[f"{loc}/index.html"]
            main = h.split('id="main"')[1].split("</main>")[0]
            for fact in (L["short"], L["street"], L["zip"], L["phone"], L["tel"], L["order_url"], "11:00 AM to 12:00 AM"):
                self.assertIn(fact.replace("&", "&amp;"), main, (loc, fact))

    def test_hours_marks_match_register(self):
        reg = json.loads(REGISTER.read_text(encoding="utf-8"))
        for entry in reg["hours_marks"]:
            for page in set(entry["pages"]):
                got = len(re.findall(r'kk-mark--hours ph" data-loc="%s"' % entry["location"], self.html[page]))
                self.assertEqual(got, entry["pages"].count(page), (entry["location"], page))

    def test_asset_hash_length_matches_test_helper(self):
        """W7: tests/asset_names.py keeps its own copy of the hash length (no Jinja in the browser venv)."""
        from kk import assets
        self.assertEqual(asset_names.HASH_LEN, assets.HASH_LEN)

    def test_kk_data_has_only_hours(self):
        js = asset_names.built_script(self.t.site / "public", "kk-data.js").read_text(encoding="utf-8")
        doc = json.loads(js.split("window.KK_DATA = ", 1)[1].rstrip().rstrip(";"))
        self.assertEqual(set(doc), {"timeZone", "locations"})
        for L in doc["locations"].values():
            self.assertEqual(set(L), {"short", "confirmed", "phone", "tel", "week", "specialDays", "happyHour"})
        self.assertNotIn("toasttab", js)

    def test_no_menu_data_script_on_home(self):
        self.assertNotIn("menu-data.js", self.html["index.html"])
        self.assertFalse((self.t.site / "public" / "assets" / "js" / "menu-data.js").exists())

    def test_mobile_bar_before_footer(self):
        # W1b: the bar is read before the footer (it stays fixed at the bottom on screen); one order chooser in it.
        for name, h in self.html.items():
            bar, foot = h.find('<nav class="mbar"'), h.find('<footer')
            self.assertGreater(bar, 0, name)
            self.assertLess(bar, foot, name)
            nav = h[bar:h.find("</nav>", bar)]
            self.assertEqual(nav.count("chooser--order"), 1, name)

    def test_menu_link_current_on_menu_pages(self):
        # W1b: the header "Menu" link is the current page on every /menu/ page, and only there.
        # W3c: Happy Hour, About and Contact lead to their own pages and are current only there.
        own = {"catering/": "/catering/", "happy-hour/": "/happy-hour/", "about/": "/about/", "contact/": "/contact/"}
        for name, h in self.html.items():
            header = h.split('<header', 1)[1].split("</header>", 1)[0]
            current = re.findall(r'<a href="([^"]+)" aria-current="page">', header)
            expect = ["/menu/"] if name.startswith("menu/") else                 [url for pre, url in own.items() if name.startswith(pre)]
            self.assertEqual(current, expect, name)

    def test_header_links_lead_to_new_pages(self):
        # W3c: no header link (desktop and mobile share the one nav) points to the old home anchors.
        for name, h in self.html.items():
            header = h.split('<header', 1)[1].split("</header>", 1)[0]
            for label, url in (("Happy Hour", "/happy-hour/"), ("About", "/about/"), ("Contact", "/contact/")):
                self.assertRegex(header, r'<a href="%s"( aria-current="page")?>%s</a>' % (re.escape(url), label), name)
            for old in ("/#bar", "/#story", "/#contact"):
                self.assertNotIn('href="%s"' % old, h, name)

    def test_about_story_and_home_teaser(self):
        # W3c: /about/ shows the story from src/content/story.html; home shows the lead line and the
        # link to /about/. D2: the client approved the story (12-02), so no draft label and no story
        # placeholder in preview (the label itself is proved on a copy: BuildSafety.test_story_draft_label).
        about, home = self.html["about/index.html"], self.html["index.html"]
        self.assertIs(self.data["site"]["release"]["story_approved"], True)
        for page in (about, home):
            self.assertNotIn("Draft for approval", page)
            self.assertNotIn("Story draft for approval", page)
            self.assertNotIn("draft", re.sub(r"<[^>]+>", " ", page).lower())
        self.assertIn("began as a heartfelt dream", about)
        self.assertIn("From momos and thali plates to curries", about)
        self.assertIn("A gathering place where stories are shared.", about)
        self.assertIn("began as a heartfelt dream", home)
        self.assertIn('<a class="link-arrow" href="/about/">Read our story', home)

    def test_happy_hour_every_day_and_note(self):
        """D2: all seven days read "every day" (both restaurants); the Grapevine note shows under the
        times on home, the Grapevine page (box and FAQ) and /happy-hour/; Dallas has no note."""
        note = "In December: Friday and Saturday only"      # 12-03 owner: gone; Grapevine is Monday to Friday
        self.assertNotIn("note", self.data["hours"]["grapevine"]["happy_hour"])
        for rel in ("index.html", "grapevine/index.html", "dallas/index.html", "happy-hour/index.html",
                    "menu/grapevine/index.html", "menu/dallas/index.html"):
            h = self.html[rel]
            self.assertNotIn("Sunday, Monday", h, rel)
            self.assertNotIn("Happy hour days", h, rel)
        for rel in ("index.html", "happy-hour/index.html", "grapevine/index.html"):
            h = self.html[rel]
            for loc in ("grapevine", "dallas"):
                box = re.search(r'<div class="hh2" data-loc="%s">(.*?)</div>' % loc, h, re.S)
                if box is None:
                    continue
                want = "Monday to Thursday"
                self.assertIn('<p class="small">%s</p>' % want, box.group(1), (rel, loc))
                self.assertNotIn(note, box.group(1), (rel, loc))
        g = self.html["grapevine/index.html"]
        # the FAQ answer (R1: one sentence block, days with the time first, then the note, then the price mark)
        self.assertRegex(g, r"Happy hour at Grapevine runs 4 PM to 7 PM on Monday to Thursday, with [^<]*\. "
                            r"<span class=\"kk-mark kk-mark--placeholder ph\"")
        self.assertRegex(self.html["dallas/index.html"],                 # Dallas FAQ: no note
                         r"Happy hour at Dallas runs 4 PM to 7 PM on Monday to Thursday, with [^<]*\.</p>")
        self.assertNotIn(note, self.html["dallas/index.html"])
        self.assertIn("Happy hour 4 PM to 7 PM, Monday to Thursday.</p>", self.html["menu/grapevine/index.html"])
        self.assertNotIn(note, self.html["menu/dallas/index.html"])          # menu line: Dallas no note

    def test_home_one_live_status_per_location(self):
        # W1b: home shows each location's status twice (hero and card); only the card is a live region.
        h = self.html["index.html"]
        for loc in self.data["locations"]:
            lines = re.findall(r'<p class="status"([^>]*)data-status data-loc="%s"' % loc, h)
            self.assertEqual(len(lines), 2, loc)
            self.assertEqual(sum('role="status"' in a for a in lines), 1, loc)


@needs_register
class BuildSafety(unittest.TestCase):
    def setUp(self):
        self.t = Throwaway()
        out = self.t.site / "public"
        out.mkdir()
        (out / "marker.txt").write_text("old site", encoding="utf-8")

    def tearDown(self):
        self.t.close()

    def assert_untouched(self):
        self.assertEqual((self.t.site / "public" / "marker.txt").read_text(encoding="utf-8"), "old site")
        self.assertEqual([p.name for p in self.t.site.iterdir() if p.name.startswith(".public")], [])

    def test_bad_data_leaves_public(self):
        self.t.data_file("hours.json").write_text("{ not json", encoding="utf-8")
        code, log = self.t.build("--mode", "preview")
        self.assertEqual(code, 1)
        self.assert_untouched()

    def test_missing_developer_field_fails_build(self):
        self.t.edit_json("locations.json", lambda d: d["dallas"].pop("area"))   # optional in data, used by templates
        code, log = self.t.build("--mode", "preview")
        self.assertEqual(code, 1, log)
        self.assertIn("UndefinedError", log)
        self.assert_untouched()

    def test_safe_filter_fails_build(self):
        p = self.t.site / "src" / "templates" / "pages" / "order.html"
        p.write_text(p.read_text(encoding="utf-8").replace("{{ L.short }}", "{{ L.short|safe }}", 1), encoding="utf-8")
        code, log = self.t.build("--mode", "preview")
        self.assertEqual(code, 1)
        self.assertIn("|safe", log)
        self.assert_untouched()

    def test_out_refused(self):
        for bad in (str(self.t.dir / "public"), str(self.t.site / "dist"), str(self.t.site / "src")):
            code, log = self.t.build("--mode", "preview", "--out", bad)
            self.assertEqual(code, 1)
            self.assertIn("refused", log)
        self.assert_untouched()

    def test_production_refused_with_reasons(self):
        # D1 confirmed hours and emails in the real data: the gates are proved on the throwaway copy,
        # with the flags set back to unconfirmed. D2: the story is approved in the real data, so the
        # story gate is proved with the flag set back to false on the copy.
        self.t.edit_json("site.json", lambda d: d["release"].update(story_approved=False))
        code, log = self.t.build("--mode", "production")
        self.assertEqual(code, 1)
        self.assertIn("story is not approved", log)
        self.assertNotIn("Hours of Grapevine are not confirmed", log)
        self.assertNotIn("Enquiry email of Dallas", log)

        def unconfirm_hours(doc):
            for loc in doc.values():
                loc["confirmed"] = False

        def unconfirm_emails(doc):
            for loc in doc.values():
                loc["enquiry_email_confirmed"] = False
        self.t.edit_json("hours.json", unconfirm_hours)
        self.t.edit_json("locations.json", unconfirm_emails)
        code, log = self.t.build("--mode", "production")
        self.assertEqual(code, 1)
        self.assertIn("Hours of Grapevine are not confirmed", log)
        self.assertIn("Enquiry email of Dallas", log)
        self.assertIn("story is not approved", log)
        self.assertNotIn("Photos not through photo intake", log)     # W2p: every photo has a register_id
        self.assertNotIn("conflict", log.lower())
        self.assert_untouched()

    def test_production_refuses_photo_not_through_intake(self):
        """A shown photo with register_id null still stops production (the gate W2p cleared stays in place)."""
        def unregister(doc):
            for e in doc["photos"]:
                if e["key"] == "storefront":
                    e["register_id"] = None
        self.t.edit_json("photos.json", unregister)
        code, log = self.t.build("--mode", "production")
        self.assertEqual(code, 1)
        self.assertIn("Photos not through photo intake", log)
        self.assertIn("storefront", log)
        self.assert_untouched()

    def test_production_refuses_missing_legal_name(self):
        """W3b: the privacy page's legal business names come from site.json legal.entities; a restaurant
        without one shows a launch-blocking placeholder, which stops production."""
        self.t.edit_json("site.json", lambda d: d["release"].update(story_approved=False))   # D2: approved in real data
        code, log = self.t.build("--mode", "production")
        self.assertEqual(code, 1)                                    # still refused for the story
        self.assertNotIn("Legal business name", log)
        self.t.edit_json("site.json", lambda d: d["release"].update(story_approved=True))    # back to the real value
        self.t.edit_json("site.json", lambda d: d["legal"].update(
            entities=[e for e in d["legal"]["entities"] if e["location"] != "dallas"]))
        code, log = self.t.build("--mode", "production")
        self.assertEqual(code, 1)
        self.assertIn("Launch-blocking placeholder still open: [Legal business name: client to supply]", log)
        self.t.edit_json("site.json", lambda d: d["legal"].update(
            entities=d["legal"]["entities"] + [{"name": "Test Value Inc", "location": "dallas"}]))
        code, log = self.t.build("--mode", "production")
        self.assertNotIn("Legal business name", log)
        code, log = self.t.build("--mode", "preview")
        self.assertEqual(code, 0, log)
        self.assertIn("Test Value Inc", self.t.page("privacy/index.html"))
        self.assertIn("Teatro Bistro LLC", self.t.page("privacy/index.html"))

    def test_story_bad_format_fails_build(self):
        """W3c: story.html allows only one h2 and paragraphs with <em>; anything else stops the build."""
        p = self.t.site / "src" / "content" / "story.html"
        p.write_text(p.read_text(encoding="utf-8").replace("</h2>", "</h2><script>x()</script>", 1), encoding="utf-8")
        code, log = self.t.build("--mode", "preview")
        self.assertEqual(code, 1)
        self.assertIn("story.html", log)
        self.assertIn("<script> is not allowed", log)
        self.assert_untouched()

    def test_story_draft_label(self):
        """W3c (moved to a copy in D2): while release.story_approved is false the preview shows the
        "Draft for approval" label and the launch-blocking story placeholder on /about/ and home."""
        self.t.edit_json("site.json", lambda d: d["release"].update(story_approved=False))
        code, log = self.t.build("--mode", "preview", "--register", "")
        self.assertEqual(code, 0, log)
        about, home = self.t.page("about/index.html"), self.t.page("index.html")
        self.assertIn("Draft for approval", about)
        self.assertIn("[Story draft for approval: client to approve]", about)
        self.assertIn("[Story draft for approval: client to approve]", home)
        self.assertIn("began as a heartfelt dream", home)

    def test_story_approved_lifts_story_gate(self):
        """W3c: with release.story_approved true the story reason is gone and the preview has no draft label."""
        self.t.edit_json("site.json", lambda d: d["release"].update(story_approved=True))
        code, log = self.t.build("--mode", "production")
        self.assertNotIn("story is not approved", log)
        self.assertNotIn("Story draft for approval", log)

    def test_success_replaces_public(self):
        code, log = self.t.build("--mode", "preview")
        self.assertEqual(code, 0, log)
        self.assertFalse((self.t.site / "public" / "marker.txt").exists())
        self.assertTrue((self.t.site / "public" / "index.html").is_file())

    def test_phone_change_everywhere(self):
        self.t.edit_json("locations.json", lambda d: d["dallas"].update(phone="(469) 555-0100", tel="tel:+14695550100"))
        code, log = self.t.build("--mode", "preview")
        self.assertEqual(code, 0, log)
        for name, h in self.t.pages().items():
            self.assertNotIn("(469) 722-1100", h, name)
            self.assertNotIn("+14697221100", h, name)
            self.assertIn("(469) 555-0100", h, name)        # footer and mobile bar on every page
            self.assertIn('href="tel:+14695550100"', h, name)


class Swap(unittest.TestCase):
    """Step 9 when Windows/OneDrive briefly locks folders (WinError 5): no real waiting, no stray folders."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="kk-swap-"))
        self.out = self.dir / "public"
        self.out.mkdir()
        (self.out / "old.txt").write_text("old", encoding="utf-8")
        self.tmp = self.dir / ".public-build-x"
        (self.tmp / "sub").mkdir(parents=True)
        (self.tmp / "sub" / "new.txt").write_text("new", encoding="utf-8")
        self.real_rename = Path.rename

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def leftovers(self):
        return sorted(p.name for p in self.dir.iterdir() if p.name != "public")

    def patch_rename(self, fail):
        """fail(src_name, call_no) -> True raises PermissionError for that rename."""
        calls = {}
        real = self.real_rename

        def fake(path, target):
            n = calls[path.name] = calls.get(path.name, 0) + 1
            if fail(path.name, n):
                raise PermissionError(5, "Access is denied")
            return real(path, target)
        from unittest import mock
        return mock.patch.object(Path, "rename", fake)

    def test_new_folder_rename_blocked_then_ok(self):
        with self.patch_rename(lambda name, n: name.startswith(".public-build") and n <= 3):
            build.swap(self.tmp, self.out, sleep=lambda s: None)
        self.assertEqual((self.out / "sub" / "new.txt").read_text(encoding="utf-8"), "new")
        self.assertFalse((self.out / "old.txt").exists())
        self.assertEqual(self.leftovers(), [])

    def test_new_folder_rename_always_blocked_copies(self):
        with self.patch_rename(lambda name, n: name.startswith(".public-build")):
            build.swap(self.tmp, self.out, sleep=lambda s: None)
        self.assertEqual((self.out / "sub" / "new.txt").read_text(encoding="utf-8"), "new")
        self.assertFalse((self.out / "old.txt").exists())
        self.assertEqual(self.leftovers(), [])       # swap() itself deletes the copied build folder

    def test_copied_build_folder_locked_warns_and_succeeds(self):
        import contextlib
        import io
        from unittest import mock
        real_rmtree = shutil.rmtree
        tries = []

        def rmtree(path, *a, **k):
            if Path(path).name.startswith(".public-build"):
                tries.append(path)
                raise PermissionError(5, "Access is denied")
            return real_rmtree(path, *a, **k)
        err = io.StringIO()
        with self.patch_rename(lambda name, n: name.startswith(".public-build")), \
                mock.patch.object(build.shutil, "rmtree", rmtree), contextlib.redirect_stderr(err):
            build.swap(self.tmp, self.out, sleep=lambda s: None)       # no exception: build exit 0
        self.assertEqual((self.out / "sub" / "new.txt").read_text(encoding="utf-8"), "new")
        self.assertGreater(len(tries), 1)                             # retried
        self.assertIn("WARNING: the temporary build folder .public-build-x", err.getvalue())
        self.assertEqual(self.leftovers(), [".public-build-x"])      # still there, and named

    def test_run_keeps_a_leftover_build_folder_in_mind(self):
        """run() must not drop a build folder that still exists after swap(): its finally retries it."""
        from unittest import mock
        seen = {}

        def fake_swap(tmp, out, sleep=None):
            seen["tmp"] = Path(tmp)               # leave tmp in place, like a locked copy
        with mock.patch.object(build, "swap", fake_swap), \
                mock.patch.object(build, "static_check", lambda *a: (0, "")):
            code = build.run(["--mode", "preview", "--register", ""], stream=io.StringIO())
        self.assertEqual(code, 0)
        self.assertFalse(seen["tmp"].exists())

    def test_old_folder_blocked_plain_error_public_unchanged(self):
        with self.patch_rename(lambda name, n: name == "public"):
            with self.assertRaises(build.BuildError) as cm:
                build.swap(self.tmp, self.out, sleep=lambda s: None)
        self.assertIn("public/ was not changed", str(cm.exception))
        self.assertTrue((self.out / "old.txt").is_file())

    def test_copy_fails_restores_old(self):
        from unittest import mock
        with self.patch_rename(lambda name, n: name.startswith(".public-build")), \
                mock.patch.object(build.shutil, "copytree", side_effect=PermissionError(5, "Access is denied")):
            with self.assertRaises(build.BuildError) as cm:
                build.swap(self.tmp, self.out, sleep=lambda s: None)
        self.assertIn("public/ was not changed", str(cm.exception))
        self.assertTrue((self.out / "old.txt").is_file())
        self.assertEqual(self.leftovers(), [".public-build-x"])   # only the build folder, removed by run()


if __name__ == "__main__":
    unittest.main()
