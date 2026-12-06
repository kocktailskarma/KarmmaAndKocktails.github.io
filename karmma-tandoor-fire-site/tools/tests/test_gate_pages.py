"""G3 gateway, pages side (builder B): DOM-level checks on a throwaway preview build, no browser.

    site/.venv/Scripts/python.exe -m unittest discover -s site/tools/tests -p "test_gate_pages.py"

- every data-for carries exactly one of the two restaurant keys;
- for each choice, the <main> of every page (legal pages and 404 excepted, location and menu pages
  only for their own restaurant) with the scoped hiding applied (data-for of the other restaurant,
  .kk-no-loc, data-sig-for of the other, [hidden] except signature blocks) names nothing of the other
  restaurant: city, street, ZIP, phone, tel, email target, Toast, reserve, directions, gift, social;
- without a choice (no script) both restaurants are still in <main> (the fallback).
The browser audit (visible text at 390/1440 px, whole page) is test_gate_browser.py (integrator).
"""
import json
import re
import sys
import unittest
from html.parser import HTMLParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_render import Throwaway  # noqa: E402

KEYS = ("grapevine", "dallas")
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
EXEMPT = {"privacy/index.html", "accessibility/index.html", "404.html"}
OWN = {"grapevine/index.html": "grapevine", "dallas/index.html": "dallas",
       "menu/grapevine/index.html": "grapevine", "menu/dallas/index.html": "dallas"}


class Node:
    def __init__(self, tag, attrs, parent):
        self.tag, self.attrs, self.parent, self.kids = tag, dict(attrs), parent, []


class Tree(HTMLParser):
    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.root = Node("#root", {}, None)
        self.cur = self.root
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        n = Node(tag, attrs, self.cur)
        self.cur.kids.append(n)
        if tag not in VOID:
            self.cur = n

    def handle_startendtag(self, tag, attrs):
        self.cur.kids.append(Node(tag, attrs, self.cur))

    def handle_endtag(self, tag):
        n = self.cur
        while n is not self.root and n.tag != tag:
            n = n.parent
        if n is not self.root:
            self.cur = n.parent

    def handle_data(self, data):
        self.cur.kids.append(data)


def walk(n):
    yield n
    for k in n.kids:
        if isinstance(k, Node):
            yield from walk(k)


def find(n, tag):
    return next((x for x in walk(n) if x.tag == tag), None)


def shown(n, loc):
    """Text and link targets of n when html[data-kk-loc=loc] (loc None: no choice, nothing hidden)."""
    out = []

    def rec(x, gift=False):
        if isinstance(x, str):
            out.append(x)
            return
        a = x.attrs
        cls = (a.get("class") or "").split()
        if x.tag in ("script", "style", "template"):
            return
        if loc:
            other = KEYS[1 - KEYS.index(loc)]
            if a.get("data-for") == other or a.get("data-sig-for") == other or "kk-no-loc" in cls:
                return
            if "hidden" in a and "data-sig-for" not in a:
                return
            if gift and a.get("data-loc") == other:   # order.css: .op-gift [data-loc] of the other
                return
        else:
            if "kk-if-loc" in cls:
                return
        for att in ("href", "data-email", "data-tel", "data-copy-text"):
            if a.get(att):
                out.append(" " + a[att] + " ")
        for k in x.kids:
            rec(k, gift or "op-gift" in cls)

    rec(n)
    return " ".join(out)


def needles(L):
    links = L.get("links", {})
    vals = [L["street"], L["zip"], L["phone"], L["tel"], L["order_url"], L.get("enquiry_email", "")]
    vals += [links.get(k, "") for k in ("reserve", "directions", "instagram", "instagram_handle", "gift_card",
                                         "facebook", "facebook_name")]
    return [v for v in vals if v]


class GatePages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.t = Throwaway()
        cls.code, cls.log = cls.t.build("--mode", "preview")
        cls.html = cls.t.pages() if cls.code == 0 else {}
        cls.locs = json.loads((cls.t.site / "src" / "data" / "locations.json").read_text(encoding="utf-8"))
        cls.trees = {name: Tree(h) for name, h in cls.html.items()}

    @classmethod
    def tearDownClass(cls):
        cls.t.close()

    def test_build_ok(self):
        self.assertEqual(self.code, 0, self.log)

    def test_data_for_values(self):
        n = 0
        for name, tree in self.trees.items():
            for x in walk(tree.root):
                if "data-for" in x.attrs:
                    n += 1
                    self.assertIn(x.attrs["data-for"], KEYS, (name, x.tag, x.attrs))
        self.assertGreater(n, 30)

    def test_scoped_main_names_only_the_chosen_restaurant(self):
        for name, tree in self.trees.items():
            if name in EXEMPT:
                continue
            main = find(tree.root, "main")
            self.assertIsNotNone(main, name)
            for loc in KEYS:
                if OWN.get(name, loc) != loc:
                    continue
                other = KEYS[1 - KEYS.index(loc)]
                text = shown(main, loc)
                for v in needles(self.locs[other]) + ["/%s/" % other, "/menu/%s/" % other]:
                    self.assertNotIn(v, text, (name, loc, v))
                # the other city by name ("E. Dallas Rd." is a Grapevine street in the parking text)
                city = re.search(r"%s(?! Rd)" % re.escape(self.locs[other]["city"]), text)
                self.assertIsNone(city, (name, loc, text[max(0, city.start() - 80):city.end() + 40] if city else ""))
                self.assertIn(self.locs[loc]["short"], text, (name, loc))

    def test_no_choice_keeps_both(self):
        for name in ("index.html", "order/index.html", "contact/index.html", "reserve/index.html",
                     "happy-hour/index.html", "catering/index.html", "private-events/index.html",
                     "about/index.html", "menu/index.html"):
            text = shown(find(self.trees[name].root, "main"), None)
            for loc in KEYS:
                self.assertIn(self.locs[loc]["short"], text, (name, loc))

    def test_scoped_wording(self):
        h = self.html
        self.assertNotIn("plates__where", h["index.html"])           # 12-03: no prices on the home plates, so no price switch
        self.assertIn('<nav class="seg kk-no-loc" aria-label="Choose a location">', h["menu/dallas/index.html"])
        self.assertIn('data-menu-choose', h["menu/index.html"])
        self.assertRegex(h["menu/index.html"], r'<script src="/assets/js/menu\.[0-9a-f]+\.js" defer>')
        for name in ("catering/index.html", "private-events/index.html"):
            self.assertIn('<fieldset class="enq-choice kk-no-loc"', h[name])


if __name__ == "__main__":
    unittest.main()
