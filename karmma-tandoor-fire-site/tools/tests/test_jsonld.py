"""Structured data (W6, SCOPE F7, checks 26d, 46, 47).

    site/.venv/Scripts/python.exe -m unittest discover -s site/tools/tests -p "test_jsonld.py"

Pages are rendered on a throwaway copy of site/src, never into the real public/.
"""
import copy
import json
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
from kk import jsonld, pages  # noqa: E402
from kk.data import load_all  # noqa: E402

DATA = SITE / "src" / "data"
LD = re.compile(r'<script type="application/ld\+json">(.*?)</script>', re.S)


def blocks_in(html):
    return [json.loads(b) for b in LD.findall(html)]


def render_copy(edit=None, mode="production"):
    """Render every page of a throwaway copy of site/src (pages only, no static check, no swap).
    Returns {output path: html}."""
    tmp = Path(tempfile.mkdtemp(prefix="kk-w6-ld-"))
    try:
        shutil.copytree(SITE / "src", tmp / "site" / "src")
        data_dir = tmp / "site" / "src" / "data"
        if edit:
            edit(data_dir)
        data = load_all(data_dir)
        doc = pages.load_pages(data_dir / "pages.json")
        out = tmp / "out"
        out.mkdir()
        build.render_pages(tmp / "site", data, doc, mode, out)
        return {p.relative_to(out).as_posix(): p.read_text(encoding="utf-8") for p in out.rglob("*.html")}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def edit_json(data_dir, name, fn):
    p = Path(data_dir) / name
    doc = json.loads(p.read_text(encoding="utf-8"))
    fn(doc)
    p.write_text(json.dumps(doc, indent=2), encoding="utf-8")


class Blocks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = load_all(DATA)
        cls.dom = cls.data["site"]["domain"].rstrip("/")

    def loc_block(self, loc):
        b = jsonld.page_blocks(self.data, {"template": "location.html", "loc": loc})
        self.assertEqual(len(b), 1)
        return b[0]

    def test_restaurant_fields(self):
        for loc, L in self.data["locations"].items():
            b = self.loc_block(loc)
            self.assertEqual(b["@type"], "Restaurant")
            self.assertEqual(b["@id"], f"{self.dom}/{loc}/#restaurant")
            self.assertEqual(b["url"], f"{self.dom}/{loc}/")
            self.assertEqual(b["menu"], f"{self.dom}/menu/{loc}/")
            self.assertEqual(b["hasMenu"], b["menu"])
            self.assertEqual(b["servesCuisine"], ["Nepali", "Indian"])
            self.assertEqual(b["name"], L["name"])
            self.assertEqual("tel:" + b["telephone"], L["tel"])
            a = b["address"]
            self.assertEqual((a["streetAddress"], a["addressLocality"], a["addressRegion"], a["postalCode"]),
                             (L["street"], L["city"], L["region"], L["zip"]))
            self.assertEqual(b["hasMap"], L["links"]["directions"])
            self.assertEqual(b["potentialAction"]["@type"], "OrderAction")
            self.assertEqual(b["potentialAction"]["target"]["urlTemplate"], L["order_url"])
            self.assertEqual(b["parentOrganization"], {"@id": f"{self.dom}/#organization"})

    def test_dallas_same_as_has_dallas_instagram(self):
        b = self.loc_block("dallas")
        self.assertIn("https://www.instagram.com/karma_kocktails_dallas/", b["sameAs"])
        self.assertIn(self.data["locations"]["dallas"]["links"]["facebook"], b["sameAs"])
        self.assertEqual(self.loc_block("grapevine")["sameAs"], [self.data["locations"]["grapevine"]["links"]["instagram"]])

    def test_never_written(self):
        text = json.dumps([self.loc_block(l) for l in self.data["locations"]] +
                          jsonld.page_blocks(self.data, {"template": "home.html"})).lower()
        for word in ("geo", "pricerange", "aggregaterating", "review", "rating", "suitablefordiet", "halal",
                     "gluten", "clover"):
            self.assertNotIn(f'"{word}', text, word)
        self.assertNotIn("clover", text)

    def test_confirmed_hours_grouped(self):
        b = self.loc_block("dallas")
        spec = b["openingHoursSpecification"]
        days = [d for s in spec for d in s["dayOfWeek"]]
        self.assertEqual(sorted(days), sorted(jsonld.DAY_NAMES.values()))     # each open day once
        rows = {r["day"]: r for r in self.data["hours"]["dallas"]["week"]}
        for s in spec:
            for d in s["dayOfWeek"]:
                key = next(k for k, v in jsonld.DAY_NAMES.items() if v == d)
                self.assertEqual((s["opens"], s["closes"]), (rows[key]["open"], rows[key]["close"]))

    def test_closed_day_and_special_day(self):
        H = copy.deepcopy(self.data["hours"]["dallas"])
        H["week"][1] = {"day": "mon", "closed": True}
        H["special_days"] = [{"date": "2026-12-25", "closed": True},
                             {"date": "2026-12-31", "closed": False, "open": "11:00", "close": "02:00",
                              "closes_next_day": True}]
        spec = jsonld.opening_hours(H)
        self.assertNotIn("Monday", [d for s in spec for d in s.get("dayOfWeek", [])])
        self.assertIn({"@type": "OpeningHoursSpecification", "validFrom": "2026-12-25", "validThrough": "2026-12-25",
                       "opens": "00:00", "closes": "00:00"}, spec)
        self.assertIn({"@type": "OpeningHoursSpecification", "validFrom": "2026-12-31", "validThrough": "2026-12-31",
                       "opens": "11:00", "closes": "02:00"}, spec)

    def test_unconfirmed_hours_left_out_even_when_accepted(self):
        d = copy.deepcopy(self.data)
        d["hours"]["grapevine"]["confirmed"] = False
        d["site"]["release"]["accept_unconfirmed_hours"] = True
        self.assertNotIn("openingHoursSpecification", jsonld.restaurant(d, "grapevine"))
        self.assertIn("openingHoursSpecification", jsonld.restaurant(d, "dallas"))

    def test_home_is_one_organization(self):
        b = jsonld.page_blocks(self.data, {"template": "home.html"})
        self.assertEqual(len(b), 1)
        org = b[0]
        self.assertEqual(org["@type"], "Organization")
        self.assertEqual(org["name"], self.data["site"]["brand"]["name"])
        self.assertEqual(org["alternateName"], self.data["site"]["brand"]["alternate_name"])
        self.assertEqual(org["subOrganization"], [{"@id": f"{self.dom}/{l}/#restaurant"} for l in self.data["locations"]])
        self.assertIn(self.data["site"]["social"]["youtube"], org["sameAs"])
        for k in ("address", "telephone", "openingHoursSpecification", "potentialAction", "menu"):
            self.assertNotIn(k, org)

    def test_other_pages_have_none(self):
        for t in ("menu-location.html", "menu-chooser.html", "order.html", "catering.html", "menu-print.html"):
            self.assertEqual(jsonld.page_blocks(self.data, {"template": t, "loc": "dallas"}), [], t)

    def test_markup_cannot_close_script(self):
        m = str(jsonld.to_markup({"name": "</script><b>A & B</b>"}))
        self.assertNotIn("<", m)
        self.assertNotIn(">", m)
        self.assertNotIn("&", m)
        self.assertEqual(json.loads(m)["name"], "</script><b>A & B</b>")


class BuiltPages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = render_copy(mode="preview")
        cls.data = load_all(DATA)

    def test_one_block_on_home_and_each_location(self):
        self.assertEqual([b["@type"] for b in blocks_in(self.html["index.html"])], ["Organization"])
        for loc in self.data["locations"]:
            b = blocks_in(self.html[f"{loc}/index.html"])
            self.assertEqual(len(b), 1)
            self.assertEqual(b[0]["@id"].rsplit("/", 2)[-2], loc)

    def test_home_has_no_full_restaurant(self):          # check 47
        text = "".join(LD.findall(self.html["index.html"]))
        self.assertNotIn("Restaurant", text)
        self.assertNotIn("streetAddress", text)

    def test_other_pages_none(self):
        for rel, h in self.html.items():
            if rel not in ("index.html", "grapevine/index.html", "dallas/index.html"):
                self.assertEqual(LD.findall(h), [], rel)


class LaunchGateOff(unittest.TestCase):
    """SCOPE check 26d (structured-data part): production render with release.hours_launch_gate false,
    owner acceptance off and Grapevine unconfirmed: Grapevine has no openingHoursSpecification, Dallas has it."""

    @classmethod
    def setUpClass(cls):
        def edit(data_dir):
            edit_json(data_dir, "site.json", lambda d: d["release"].update(
                hours_launch_gate=False, accept_unconfirmed_hours=False, story_approved=True))
            edit_json(data_dir, "hours.json", lambda d: d["grapevine"].update(confirmed=False))
        cls.html = render_copy(edit, mode="production")

    def test_unconfirmed_location_has_no_hours(self):
        b = blocks_in(self.html["grapevine/index.html"])[0]
        self.assertNotIn("openingHoursSpecification", b)
        self.assertEqual(b["@type"], "Restaurant")

    def test_confirmed_location_has_hours(self):
        b = blocks_in(self.html["dallas/index.html"])[0]
        self.assertTrue(b["openingHoursSpecification"])

    def test_production_uses_real_domain(self):
        for rel in ("index.html", "grapevine/index.html", "dallas/index.html"):
            text = "".join(LD.findall(self.html[rel]))
            self.assertIn("https://www.karmmankocktails.com/", text, rel)
            self.assertNotIn("[domain]", text, rel)


if __name__ == "__main__":
    unittest.main()
