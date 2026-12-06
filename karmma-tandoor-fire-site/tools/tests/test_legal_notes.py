"""Legal lines on the location pages (W3a, SCOPE F4, A5, check 11).

    site/.venv/Scripts/python.exe -m unittest discover -s site/tools/tests -p "test_legal_notes.py"

Renders partials/legal-notes.html on its own in both modes with the real site.json legal texts and
locations.json, flipping `alcohol_to_go_confirmed` per case. One preview build on a throwaway copy
checks the hookah rules on the real pages.
"""
import copy
import json
import re
import sys
import unittest
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined

TOOLS = Path(__file__).resolve().parent.parent
SITE = TOOLS.parent
DATA = SITE / "src" / "data"
TEMPLATES = SITE / "src" / "templates"
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from kk import marks as marks_mod  # noqa: E402
from kk.pages import HOOKAH_LOCATION  # noqa: E402

LEGAL = json.loads((DATA / "site.json").read_text(encoding="utf-8"))["legal"]
LOCS = json.loads((DATA / "locations.json").read_text(encoding="utf-8"))
ALCOHOL = "Alcohol to go: 21 and older, valid photo ID required, must be ordered with food."


def render(mode, loc_key, **flags):
    """legal-notes.html for one location; flags override locations.json fields."""
    marks = marks_mod.Marks(mode)
    env = Environment(loader=FileSystemLoader(str(TEMPLATES)), autoescape=True, undefined=StrictUndefined,
                      trim_blocks=True, lstrip_blocks=True)
    env.globals.update(marks=marks, mark=marks.mark, placeholder=marks.placeholder)
    loc = copy.deepcopy(LOCS[loc_key])
    loc.update(flags)
    src = '{% from "partials/legal-notes.html" import notes %}{{ notes(k, loc, legal, hookah_loc) }}'
    return env.from_string(src).render(k=loc_key, loc=loc, legal=LEGAL, hookah_loc=HOOKAH_LOCATION), marks


def plain_text(html):
    """Text outside any kk-mark element (marks removed whole)."""
    no_marks = re.sub(r'<span class="kk-mark[^"]*"[^>]*>.*?</span>', " ", html, flags=re.S)
    return re.sub(r"<[^>]+>", " ", no_marks)


class Texts(unittest.TestCase):
    def test_site_json_alcohol_line_is_exact(self):
        self.assertEqual(LEGAL["alcohol_to_go"], ALCOHOL)

    def test_partial_has_no_delivery_or_pickup_words(self):
        text = (TEMPLATES / "partials" / "legal-notes.html").read_text(encoding="utf-8")
        body = text.split("-#}", 1)[1].lower()   # the comment explains the rule; the markup must obey it
        for word in ("deliver", "pickup", "pick up", "pick-up"):
            self.assertNotIn(word, body)

    def test_today_both_flags_false(self):
        """The real data drives the line: each flag is a real true/false, and the partial rendered with the
        real (unchanged) location writes the alcohol line only where that flag is true. Today both are false
        (owner: no alcohol to go, CLIENT-ANSWERS.md, W3d); the test does not fail when a flag changes (D1)."""
        for k in LOCS:
            flag = LOCS[k].get("alcohol_to_go_confirmed")
            self.assertIsInstance(flag, bool, k)
            for mode in ("production", "preview"):
                html, _ = render(mode, k)
                self.assertEqual(html.count(ALCOHOL), 1 if flag else 0, f"{mode} {k}")
                if not flag:
                    self.assertNotIn("alcohol", html.lower(), f"{mode} {k}")


class Production(unittest.TestCase):
    def test_both_false_no_alcohol_line(self):
        for k in LOCS:
            html, marks = render("production", k, alcohol_to_go_confirmed=False)
            self.assertNotIn("Alcohol", html, k)
            self.assertNotIn("kk-mark", html, k)
            self.assertIn(LEGAL["allergen"], html, k)
            self.assertEqual(marks.placeholders, [], k)

    def test_dallas_true_plain_line_for_dallas_only(self):
        html, _ = render("production", "dallas", alcohol_to_go_confirmed=True)
        self.assertEqual(html.count(ALCOHOL), 1)
        self.assertIn(f'<p class="small muted">{ALCOHOL}</p>', html)
        self.assertNotIn("kk-mark", html)
        html, _ = render("production", "grapevine", alcohol_to_go_confirmed=False)
        self.assertNotIn(ALCOHOL, html)

    def test_missing_flag_counts_as_false(self):
        loc = copy.deepcopy(LOCS["dallas"])
        loc.pop("alcohol_to_go_confirmed")
        marks = marks_mod.Marks("production")
        env = Environment(loader=FileSystemLoader(str(TEMPLATES)), autoescape=True)
        env.globals.update(marks=marks)
        src = '{% from "partials/legal-notes.html" import notes %}{{ notes("dallas", loc, legal, "dallas") }}'
        self.assertNotIn(ALCOHOL, env.from_string(src).render(loc=loc, legal=LEGAL))


class Preview(unittest.TestCase):
    """W3d: the owner said no alcohol to go; preview writes nothing either (no line, label or mark)."""

    def test_both_false_no_alcohol_line_no_placeholder(self):
        for k in LOCS:
            html, marks = render("preview", k, alcohol_to_go_confirmed=False)
            self.assertNotIn("Alcohol", html, k)
            self.assertNotIn("alcohol", html.lower(), k)
            self.assertNotIn("question 4b", html, k)
            self.assertNotIn("lp-legal__ph", html, k)
            self.assertNotIn("kk-mark", html, k)
            self.assertIn(LEGAL["allergen"], html, k)
            self.assertEqual(marks.placeholders, [], k)

    def test_dallas_true_plain_line_for_dallas_only(self):
        html, _ = render("preview", "dallas", alcohol_to_go_confirmed=True)
        self.assertEqual(html.count(ALCOHOL), 1)
        self.assertIn(f'<p class="small muted">{ALCOHOL}</p>', html)
        self.assertNotIn("kk-mark", html)
        html, _ = render("preview", "grapevine", alcohol_to_go_confirmed=False)
        self.assertNotIn(ALCOHOL, html)
        self.assertNotIn("kk-mark", html)

    def test_register_has_no_alcohol_to_go_entry(self):
        reg = SITE.parent / "project" / "placeholders.json"
        if not reg.is_file():
            self.skipTest("project/placeholders.json not present (client repo / CI)")
        texts = reg.read_text(encoding="utf-8").lower()
        self.assertNotIn("alcohol to go", texts)
        self.assertNotIn("question 4b", texts)


class Hookah(unittest.TestCase):
    def test_hookah_line_dallas_only_in_both_modes(self):
        for mode in ("preview", "production"):
            html, _ = render(mode, "dallas")
            self.assertEqual(html.lower().count("hookah"), 1, mode)
            self.assertIn(f'<p class="small muted">{LEGAL["hookah"]}</p>', html)
            html, _ = render(mode, "grapevine")
            self.assertNotIn("hookah", html.lower(), mode)


class BuiltPages(unittest.TestCase):
    """Preview build of a throwaway copy: hookah and alcohol on the real pages."""

    @classmethod
    def setUpClass(cls):
        from test_render import Throwaway
        cls.t = Throwaway()
        code, out = cls.t.build("--mode", "preview", "--host", "none")
        if code != 0:
            cls.t.close()
            raise AssertionError(out)
        cls.pages = cls.t.pages()

    @classmethod
    def tearDownClass(cls):
        cls.t.close()

    def test_dallas_hookah_once_not_in_faq_no_attr(self):
        html = self.pages["dallas/index.html"]
        self.assertEqual(html.lower().count("hookah"), 1)
        self.assertIn(LEGAL["hookah"], html)
        faq = html.split('id="faq"', 1)[1]
        self.assertNotIn("hookah", faq.lower())
        self.assertIsNone(re.search(r'(id|href|data-[\w-]+)="[^"]*hookah', html, re.I))
        self.assertIsNone(re.search(r"<h[1-6][^>]*>[^<]*hookah", html, re.I))

    def test_no_hookah_on_home_or_grapevine(self):
        for p in ("index.html", "grapevine/index.html"):
            self.assertNotIn("hookah", self.pages[p].lower(), p)

    def test_no_alcohol_to_go_on_any_page(self):
        """W3d: flags false, so no page shows the line, the old label or the old wrapper."""
        for p, html in self.pages.items():
            self.assertNotIn(ALCOHOL, html, p)
            self.assertNotIn("alcohol to go", html.lower(), p)
            self.assertNotIn("question 4b", html, p)
            self.assertNotIn("lp-legal__ph", html, p)

    def test_no_alcohol_and_deliver_in_one_sentence(self):
        for p, html in self.pages.items():
            text = re.sub(r"<[^>]+>", "\n", html)
            for sentence in re.split(r"[.!?\n]", text):
                s = sentence.lower()
                self.assertFalse("alcohol" in s and "deliver" in s, f"{p}: {sentence.strip()}")

    def test_titles_short_and_unique(self):
        titles = {}
        for p, html in self.pages.items():
            m = re.search(r"<title>([^<]*)</title>", html)
            self.assertIsNotNone(m, p)
            t = m.group(1).replace("&amp;", "&")
            self.assertLessEqual(len(t), 60, f"{p}: {t}")
            titles.setdefault(t, []).append(p)
        self.assertEqual([t for t, ps in titles.items() if len(ps) > 1], [])


class BuiltPagesDallasConfirmed(unittest.TestCase):
    """Throwaway copy with dallas.alcohol_to_go_confirmed true: the capability stays (unused today)."""

    @classmethod
    def setUpClass(cls):
        from test_render import Throwaway
        cls.t = Throwaway()
        cls.t.edit_json("locations.json", lambda d: d["dallas"].update(alcohol_to_go_confirmed=True))
        code, out = cls.t.build("--mode", "preview", "--host", "none")
        if code != 0:
            cls.t.close()
            raise AssertionError(out)
        cls.pages = cls.t.pages()

    @classmethod
    def tearDownClass(cls):
        cls.t.close()

    def test_exact_plain_line_on_dallas_only(self):
        html = self.pages["dallas/index.html"]
        self.assertEqual(html.count(ALCOHOL), 1)
        self.assertIn(f'<p class="small muted">{ALCOHOL}</p>', html)
        self.assertIn(ALCOHOL, plain_text(html))
        for p, other in self.pages.items():
            if p != "dallas/index.html":
                self.assertNotIn(ALCOHOL, other, p)


class PagesJson(unittest.TestCase):
    def test_every_title_and_description(self):
        doc = json.loads((DATA / "pages.json").read_text(encoding="utf-8"))
        titles = [pg["title"] for pg in doc["pages"]]
        descs = [pg["description"] for pg in doc["pages"]]
        self.assertEqual(len(set(titles)), len(titles))
        self.assertEqual(len(set(descs)), len(descs))
        for pg in doc["pages"]:
            self.assertLessEqual(len(pg["title"]), 60, pg["url"])
            for word in ("best", "rated", "award", "#1", "stars"):
                self.assertNotIn(word, (pg["title"] + " " + pg["description"]).lower(), pg["url"])
        by_url = {pg["url"]: pg["title"] for pg in doc["pages"]}
        # R1 (search check S1, seo-6): the location pages keep the live site's titles, which lead with the
        # main search words and name the city (was: start with the city, W3a)
        self.assertEqual(by_url["/grapevine/"], "Nepali & Indian Restaurant Grapevine | Karmma & Kocktails")
        self.assertEqual(by_url["/dallas/"], "Nepali & Indian Restaurant Dallas | Karmma & Kocktails")


if __name__ == "__main__":
    unittest.main()
