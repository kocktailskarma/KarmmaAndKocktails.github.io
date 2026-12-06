"""Catering tray menu from data (W5b, SCOPE F4 and F9). Standard library only.

    site/.venv/Scripts/python.exe -m unittest discover -s site/tools/tests -p "test_catering.py"

Data rules run on a fresh copy of src/data; full builds on a throwaway copy of src/ (test_render.Throwaway),
never on the real public/.
"""
import json
import re
import shutil
import sys
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path

TOOLS = Path(__file__).resolve().parent.parent
SITE = TOOLS.parent
DATA = SITE / "src" / "data"
TEMPLATES = SITE / "src" / "templates"
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from kk import pages, render  # noqa: E402
from kk.data import DataError, load_all  # noqa: E402
from test_render import Throwaway, needs_register  # noqa: E402
import asset_names  # noqa: E402

TERMS = ["No minimum order.", "Please give us at least 24 hours notice.", "Call us any time during opening hours."]
OLD_PLACEHOLDERS = ("Catering tray menu and prices", "Catering minimum order and lead time")


def all_items(cat):
    for g in cat["groups"]:
        for it in g["items"]:
            yield g, None, it
        for s in g.get("subgroups", []):
            for it in s["items"]:
                yield g, s, it


class CateringData(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = json.loads((DATA / "catering.json").read_text(encoding="utf-8"))
        cls.data = load_all(DATA)

    def find(self, group, name, sub=None):
        for g, s, it in all_items(self.raw):
            if g["name"] == group and it["name"] == name and (s or {}).get("name") == sub:
                return it
        self.fail(f"{group} > {sub} > {name} not found")

    def test_counts_as_printed(self):
        self.assertEqual(len(self.raw["groups"]), 14)
        self.assertEqual(sum(1 for _ in all_items(self.raw)), 97)
        self.assertEqual([s["label"] + " (" + s["serves"] + ")" for s in self.raw["sizes"]],
                         ["Small Tray (12-16)", "Medium Tray (18-22)", "Large Tray (25-30)"])

    def test_spot_prices_as_printed(self):
        self.assertEqual(self.find("Veg-Appetizers", "Vegetable Pakora")["prices"], {"small": 50, "medium": 75, "large": 100})
        self.assertEqual(self.find("Chaat & Salads", "Tikka Salad")["prices"], {"small": 65, "medium": 95, "large": 145})
        self.assertEqual(self.find("Non Veg Curries", "Goat", "Kadhai")["prices"], {"small": 85, "medium": 130, "large": 170})
        self.assertEqual(self.find("Breads (Naan)", "Garlic / Bullet Naan")["price"], 2.49)
        self.assertEqual(self.find("Others", "Gulab Jamun")["price"], 0.5)

    def test_chowmein_kept_as_printed(self):
        # client confirmed 12-01: the Veg tray costs more than the Egg tray; both kept, no mark
        self.assertEqual(self.find("Chowmein", "Egg")["prices"], {"small": 65, "medium": 90, "large": 130})
        self.assertEqual(self.find("Chowmein", "Veg")["prices"], {"small": 75, "medium": 110, "large": 150})

    def test_terms(self):
        self.assertEqual(self.raw["terms"], TERMS)
        self.assertEqual(self.data["catering"]["terms"], TERMS)

    def test_defaults_in_memory_only(self):
        g = self.data["catering"]["groups"][0]
        self.assertEqual((g["note"], g["unit"], g["subgroups"]), ("", None, []))
        self.assertNotIn("unit", self.raw["groups"][0])


class CateringRules(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.dir = self.tmp / "data"
        shutil.copytree(DATA, self.dir)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def edit(self, fn):
        p = self.dir / "catering.json"
        d = json.loads(p.read_text(encoding="utf-8"))
        fn(d)
        p.write_text(json.dumps(d, indent=2), encoding="utf-8")

    def fails(self, fn, path_part, plain_part=None):
        self.edit(fn)
        with self.assertRaises(DataError) as cm:
            load_all(self.dir)
        lines = [l for l in str(cm.exception).splitlines() if l.startswith("catering.json")]
        self.assertTrue(any(path_part in l for l in lines), f"{path_part!r} not in {lines}")
        if plain_part:
            self.assertIn(plain_part, cm.exception.plain_text())
        return cm.exception

    def test_good(self):
        load_all(self.dir)

    def test_price_zero(self):
        self.fails(lambda d: d["groups"][0]["items"][0]["prices"].update(small=0), "groups[0].items[0].prices.small",
                   "Catering menu: Catering: \"Vegetable Pakora\" (\"Veg-Appetizers\"): the price must be a number")

    def test_price_too_high(self):
        self.fails(lambda d: d["groups"][0]["items"][0]["prices"].update(large=5000), "prices.large", "less than 1000")
        self.edit(lambda d: d["groups"][0]["items"][0]["prices"].update(large=999.99))
        load_all(self.dir)        # just below the limit is fine

    def test_price_three_decimals_and_text(self):
        self.fails(lambda d: d["groups"][6]["items"][2].update(price=2.499), "groups[6].items[2].price", "at most 2 decimals")
        self.edit(lambda d: d["groups"][6]["items"][2].update(price="2.49"))
        with self.assertRaises(DataError):
            load_all(self.dir)

    def test_missing_size_price(self):
        self.fails(lambda d: d["groups"][0]["items"][0]["prices"].pop("medium"), "groups[0].items[0].prices",
                   "needs a price for each tray size")

    def test_empty_name(self):
        self.fails(lambda d: d["groups"][1]["items"][0].update(name="  "), "groups[1].items[0].name", "has no name")

    def test_duplicate_name_in_group(self):
        self.fails(lambda d: d["groups"][0]["items"][1].update(name="vegetable pakora "), "groups[0].items[1].name",
                   "is listed twice")

    def test_duplicate_name_in_subgroup(self):
        self.fails(lambda d: d["groups"][7]["subgroups"][0]["items"][1].update(name="Chicken"),
                   "groups[7].subgroups[0].items[1].name", "listed twice")

    def test_same_name_in_two_groups_is_fine(self):
        load_all(self.dir)      # "Chicken" is in Korma, Kadhai, Biryani, Fried Rice, Chowmein

    def test_html_refused(self):
        self.fails(lambda d: d["groups"][0]["items"][0].update(name="<b>Pakora</b>"), "groups[0].items[0].name",
                   "plain text only")

    def test_halal_and_gluten_refused(self):
        self.fails(lambda d: d["groups"][0]["items"][0].update(note="Halal chicken"), "groups[0].items[0].note", "halal")
        self.edit(lambda d: d["groups"][0]["items"][0].update(note="Gluten friendly"))
        with self.assertRaises(DataError) as cm:
            load_all(self.dir)
        self.assertIn("gluten", str(cm.exception))

    def test_unknown_field(self):
        self.fails(lambda d: d["groups"][0]["items"][0].update(confirmed=False), "groups[0].items[0].confirmed")

    def test_unit_group_needs_one_price(self):
        self.fails(lambda d: d["groups"][6]["items"][0].update(prices={"small": 1, "medium": 2, "large": 3}),
                   "groups[6].items[0].prices", "needs one price")

    def test_missing_file(self):
        (self.dir / "catering.json").unlink()
        with self.assertRaises(DataError) as cm:
            load_all(self.dir)
        self.assertIn("catering.json: file is missing", str(cm.exception))


class CateringContext(unittest.TestCase):
    def test_resolved_with_money_helper(self):
        ctx = pages.catering_context(load_all(DATA), render.money)
        self.assertEqual([s["label"] for s in ctx["sizes"]], ["Small Tray", "Medium Tray", "Large Tray"])
        g = {x["name"]: x for x in ctx["groups"]}
        self.assertEqual(g["Veg-Appetizers"]["rows"][0], {"name": "Vegetable Pakora", "note": "", "prices": ["$50", "$75", "$100"]})
        self.assertEqual(g["Others"]["rows"][0]["prices"], ["$0.50"])
        self.assertEqual(g["Breads (Naan)"]["unit"], "By Piece")
        self.assertEqual([p["name"] for p in g["Non Veg Curries"]["parts"]],
                         ["Korma", "Kadhai", "Karmma Curry", "Vindaloo", "Malabari Fish Curry"])
        self.assertEqual(len({x["anchor"] for x in ctx["groups"]}), 14)

    def test_templates_hold_no_price_or_dish(self):
        raw = json.loads((DATA / "catering.json").read_text(encoding="utf-8"))
        names = {it["name"] for _, _, it in all_items(raw) if len(it["name"]) > 6}
        for p in TEMPLATES.rglob("*.html"):
            t = p.read_text(encoding="utf-8")
            self.assertIsNone(re.search(r"\$\d", t), p.name)
            if p.name in ("catering.html", "catering-trays.html"):
                for n in names:
                    self.assertNotIn(n, t, p.name)
                for o in OLD_PLACEHOLDERS:
                    self.assertNotIn(o, t, p.name)


class Cells(HTMLParser):
    """Text of each table row inside #trays, plus kk-mark classes found there."""

    def __init__(self):
        super().__init__()
        self.depth, self.in_trays, self.rows, self.row, self.marks, self.terms, self.in_li = 0, 0, [], None, 0, [], False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "section" and a.get("id") == "trays":
            self.in_trays = 1
            return
        if not self.in_trays:
            return
        if tag == "section":
            self.in_trays += 1
        if "kk-mark" in (a.get("class") or ""):
            self.marks += 1
        if tag == "tr":
            self.row = []
        if tag in ("th", "td") and self.row is not None:
            self.row.append("")
        if tag == "li":
            self.in_li = True
            self.terms.append("")

    def handle_endtag(self, tag):
        if not self.in_trays:
            return
        if tag == "section":
            self.in_trays -= 1
        if tag == "tr" and self.row is not None:
            self.rows.append([c.strip() for c in self.row])
            self.row = None
        if tag == "li":
            self.in_li = False

    def handle_data(self, d):
        if not self.in_trays:
            return
        if self.row:
            self.row[-1] += d
        if self.in_li:
            self.terms[-1] += d


@needs_register
class CateringPage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.t = Throwaway()
        cls.code, cls.log = cls.t.build("--mode", "preview")
        cls.html = cls.t.page("catering/index.html") if cls.code == 0 else ""

    @classmethod
    def tearDownClass(cls):
        cls.t.close()

    def test_every_price_on_the_page(self):
        self.assertEqual(self.code, 0, self.log)
        p = Cells()
        p.feed(self.html)
        self.assertEqual(p.marks, 0)                      # no mark on any tray price
        self.assertEqual(p.terms, TERMS)
        body = [r for r in p.rows if len(r) > 1 and r[1].startswith("$")]
        self.assertEqual(len(body), 97)
        raw = json.loads((DATA / "catering.json").read_text(encoding="utf-8"))
        want = []
        for g, _, it in all_items(raw):
            prices = [it["price"]] if "price" in it else [it["prices"][k] for k in ("small", "medium", "large")]
            want.append([it["name"] + (" " + it["note"] if it.get("note") else "")] + [render.money(x) for x in prices])
        # page order: each group's own rows, then its parts
        self.assertEqual(sorted(body), sorted(want))

    def test_old_placeholders_gone_and_trays_above_form(self):
        for o in OLD_PLACEHOLDERS:
            self.assertNotIn(o, self.html)
        self.assertLess(self.html.index('id="trays"'), self.html.index('id="inquiry"'))
        self.assertIn("catering.css", asset_names.sheet_parts(self.html))  # W7: in the page's one hashed sheet

    def test_production_render_has_trays_and_no_mark(self):
        # a production build is still refused by the launch gates, so render the pages directly
        import build
        with tempfile.TemporaryDirectory() as tmp:
            data = load_all(DATA)
            built, *_ = build.render_pages(SITE, data, pages.load_pages(DATA / "pages.json"), "production", tmp)
            html = Path(tmp, "catering", "index.html").read_text(encoding="utf-8")
        p = Cells()
        p.feed(html)
        self.assertEqual(p.marks, 0)
        self.assertEqual(p.terms, TERMS)
        self.assertEqual(len([r for r in p.rows if len(r) > 1 and r[1].startswith("$")]), 97)
        self.assertNotIn("kk-mark", html)


@needs_register
class BadCateringBuild(unittest.TestCase):
    def test_bad_file_fails_and_public_unchanged(self):
        t = Throwaway()
        try:
            code, log = t.build("--mode", "preview")
            self.assertEqual(code, 0, log)
            before = {p.relative_to(t.site / "public").as_posix(): p.read_bytes()
                      for p in (t.site / "public").rglob("*") if p.is_file()}
            cases = [lambda d: d["groups"][0]["items"][0]["prices"].update(small=0),
                     lambda d: d["groups"][0]["items"][0]["prices"].update(small=5000),
                     lambda d: d["groups"][0]["items"][0].update(name=""),
                     lambda d: d["groups"][0]["items"][1].update(name="Vegetable Pakora")]
            good = (t.data_file("catering.json")).read_text(encoding="utf-8")
            for fn in cases:
                t.data_file("catering.json").write_text(good, encoding="utf-8")
                t.edit_json("catering.json", fn)
                code, log = t.build("--mode", "preview")
                self.assertEqual(code, 1, log)
                self.assertIn("BUILD FAILED", log)
                self.assertIn("Catering menu: Catering:", log)
                after = {p.relative_to(t.site / "public").as_posix(): p.read_bytes()
                         for p in (t.site / "public").rglob("*") if p.is_file()}
                self.assertEqual(before, after)
        finally:
            t.close()


if __name__ == "__main__":
    unittest.main()
