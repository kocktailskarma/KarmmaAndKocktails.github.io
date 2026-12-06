"""R1: fixes from the release gate (12-03), the parts that need no browser (items 4, 5, 6, 7, 10, 14).

    site/.venv/Scripts/python.exe -m unittest discover -s site/tools/tests -p "test_release_r1.py"

Pages are rendered or built on a throwaway copy of site/src (test_render.Throwaway), never into the real
public/. The browser parts of R1 (items 1, 2, 3, 9, 11, 12, 13) are in test_release_r1_browser.py.
"""
import html as html_mod
import json
import re
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parent
SITE = TOOLS.parent
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(HERE))

import check_static  # noqa: E402
from kk import hostfiles, jsonld, marks as marks_mod, pages  # noqa: E402
from kk.data import load_all  # noqa: E402
from test_render import REGISTER, Throwaway  # noqa: E402

DATA = SITE / "src" / "data"
NOTE = "In December: Friday and Saturday only"
PRICE_MARK = "[Prices: client to confirm]"
CF_RULES = ["/services/ /order/ 301",
            "/assets/menus/grapevine-menu.pdf /menu/grapevine/ 301",
            "/assets/menus/dallas-menu.pdf /menu/dallas/ 301"]


def text(h):
    """What a visitor (or a screen reader) reads: tags, scripts and styles removed, spaces collapsed."""
    h = re.sub(r"<(script|style)\b.*?</\1>", " ", h, flags=re.S | re.I)
    return re.sub(r"\s+", " ", html_mod.unescape(re.sub(r"<[^>]+>", " ", h))).strip()


def visible(h):
    """Text without the visually hidden (.vh) spans."""
    return text(re.sub(r'<span class="vh">.*?</span>', " ", h, flags=re.S))


def faq_answer(h, question):
    m = re.search(r'<span class="faq__q">' + re.escape(question) + r'</span></summary><div>(.*?)</div></details>', h, re.S)
    return m.group(1) if m else None


def hh_box(h, loc):
    m = re.search(r'<div class="hh2" data-loc="%s">(.*?)</div>' % loc, h, re.S)
    return m.group(1) if m else None


class Builds:
    """One preview and one production build of a throwaway copy, shared by the tests below."""
    _cache = {}

    @classmethod
    def get(cls, mode, host="none"):
        key = (mode, host)
        if key not in cls._cache:
            t = Throwaway()
            try:
                code, out = t.build("--mode", mode, "--host", host)
                public = t.site / "public"
                files = {p.relative_to(public).as_posix(): p.read_bytes() for p in public.rglob("*") if p.is_file()} \
                    if code == 0 else {}
            finally:
                t.close() if hasattr(t, "close") else None
            cls._cache[key] = (code, out, files)
        return cls._cache[key]

    @classmethod
    def page(cls, mode, rel):
        code, out, files = cls.get(mode)
        if code != 0:
            raise AssertionError(f"{mode} build failed:\n{out}")
        return files[rel].decode("utf-8")


# ------------------------------------------------------------------ item 4: happy hour wording
class HappyHourWording(unittest.TestCase):
    def test_production_faq_is_one_clean_block(self):
        """Days with the time first, then the December note, then the price note; no Toast for drinks."""
        a = faq_answer(Builds.page("production", "grapevine/index.html"), "Do you have a happy hour and a bar?")
        self.assertIsNotNone(a)
        first = text(a.split("</p>", 1)[0])
        self.assertRegex(first, r"^Yes\. Happy hour at Grapevine runs 4 PM to 7 PM on Monday to Thursday, with \$\d[^.]*imported beer\. "
                                r"Prices can change\.$")
        self.assertNotIn("Toast", text(a))
        self.assertNotIn("Every day. In December", text(a))

    def test_production_dallas_faq_reads_the_same_way(self):
        a = faq_answer(Builds.page("production", "dallas/index.html"), "Do you have a happy hour and a bar?")
        first = text(a.split("</p>", 1)[0])
        self.assertRegex(first, r"^Yes\. Happy hour at Dallas runs 4 PM to 7 PM on Monday to Thursday, with \$\d[^.]*imported beer\.$")

    def test_grid_note_does_not_name_toast(self):
        """Home and /grapevine/: the note under the Grapevine happy hour grid is the drinks note."""
        for rel in ("index.html", "grapevine/index.html"):
            box = hh_box(Builds.page("production", rel), "grapevine")
            self.assertIsNotNone(box, rel)
            self.assertIn('<span class="kk-note" data-loc="grapevine">Prices can change.</span>', box, rel)
            self.assertNotIn("Toast", box, rel)
            self.assertNotIn(marks_mod.PRICE_NOTE_TEXT, box, rel)

    def test_food_menu_note_unchanged(self):
        h = Builds.page("production", "menu/grapevine/index.html")
        self.assertEqual(h.count(marks_mod.PRICE_NOTE_TEXT), 1)
        self.assertEqual(pages.HH_PRICE_NOTE, "Prices can change.")

    def test_preview_keeps_the_marks(self):
        """Preview: the price mark still shows by the grid and at the end of the FAQ answer."""
        h = Builds.page("preview", "grapevine/index.html")
        self.assertIn(PRICE_MARK, hh_box(h, "grapevine"))
        a = faq_answer(h, "Do you have a happy hour and a bar?")
        self.assertRegex(a.split("</p>", 1)[0], r'imported beer\. <span class="kk-mark kk-mark--placeholder ph" '
                                                 r'data-loc="grapevine">\[Prices: client to confirm\]</span>$')


# ------------------------------------------------------------------ item 5: titles, descriptions, h1
class TitlesAndHeadings(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc = {pg["url"]: pg for pg in pages.load_pages(DATA / "pages.json")["pages"]}

    def test_titles_are_the_live_wording(self):
        want = {"/grapevine/": "Nepali & Indian Restaurant Grapevine | Karmma & Kocktails",
                "/dallas/": "Nepali & Indian Restaurant Dallas | Karmma & Kocktails",
                "/happy-hour/": "Happy Hour in Grapevine & Dallas | Karmma & Kocktails"}
        for url, title in want.items():
            self.assertEqual(self.doc[url]["title"], title, url)
            self.assertLessEqual(len(title), 60, url)

    def test_descriptions(self):
        hh = self.doc["/happy-hour/"]["description"]
        for words in ("Grapevine", "Dallas", "4 to 7 PM"):
            self.assertIn(words, hh)
        # Grapevine runs happy hour Friday and Saturday only in December (editable note):
        # the search description makes no day claim (manager decision 12-03).
        self.assertNotIn("every day", hh.lower())
        for url in ("/grapevine/", "/menu/grapevine/"):
            d = self.doc[url]["description"].lower()
            self.assertIn("bar", d, url)
            self.assertIn("happy hour", d, url)

    def test_h1_text_for_search_and_screen_readers(self):
        for loc, short in (("grapevine", "Grapevine"), ("dallas", "Dallas")):
            for mode in ("preview", "production"):
                h = Builds.page(mode, f"{loc}/index.html")
                h1 = re.search(r'<h1 id="loc-title">(.*?)</h1>', h, re.S).group(1)
                inline = html_mod.unescape(re.sub(r"<[^>]+>", "", h1))   # inline spans add no space to the name
                self.assertEqual(inline, f"Karmma & Kocktails {short}: Nepali & Indian Restaurant and Bar", (loc, mode))
                self.assertEqual(visible(h1), short, (loc, mode))    # nothing visible changes
                self.assertIn(f"<title>{html_mod.escape(self.doc['/' + loc + '/']['title'], quote=False)}</title>", h)


# ------------------------------------------------------------------ item 6: _redirects for Cloudflare Pages
class CloudflareRedirects(unittest.TestCase):
    def test_rules_come_from_the_table(self):
        self.assertEqual(hostfiles.cloudflare_rules(DATA), CF_RULES)

    def test_build_with_host_cloudflare_writes_exactly_the_three_rules(self):
        code, out, files = Builds.get("production", "cloudflare")
        self.assertEqual(code, 0, out)
        self.assertIn("RESULT: PASS", out)                    # check_static accepts the file
        self.assertIn("Host file: _redirects (--host cloudflare)", out)
        self.assertEqual(files["_redirects"].decode("utf-8"), "\n".join(CF_RULES) + "\n")

    def test_default_build_has_no_redirects_file(self):
        for mode in ("preview", "production"):
            code, out, files = Builds.get(mode)
            self.assertEqual(code, 0, out)
            self.assertNotIn("_redirects", files, mode)
            self.assertNotIn("Host file:", out)

    def test_unknown_host_is_refused_plainly(self):
        with self.assertRaises(hostfiles.HostError) as cm:
            hostfiles.write(SITE, "netlify", data_dir=DATA)
        self.assertIn("--host cloudflare", str(cm.exception))
        self.assertIn("--host hostinger", str(cm.exception))

    def test_check_static_accepts_the_file(self):
        self.assertIn("_redirects", check_static.ALLOWED_NAMES)

    def test_hostinger_writes_htaccess_from_the_same_table(self):
        code, out, files = Builds.get("production", "hostinger")
        self.assertEqual(code, 0, out)
        self.assertIn("RESULT: PASS", out)                    # check_static accepts .htaccess
        self.assertIn("Host file: .htaccess (--host hostinger)", out)
        self.assertNotIn("_redirects", files)
        ht = files[".htaccess"].decode("utf-8")
        self.assertNotIn("\r", ht)
        for rule in CF_RULES:
            src, dst, _ = rule.split()
            self.assertIn(f"Redirect 301 {src} {dst}\n", ht)
        self.assertEqual(ht.count("Redirect 301 "), len(CF_RULES))
        self.assertIn("RewriteRule ^(.*)$ https://www.karmmankocktails.com/$1 [R=301,L]", ht)
        self.assertIn("X-Forwarded-Proto", ht)                # right behind the Cloudflare proxy
        self.assertIn("max-age=31536000, immutable", ht)
        self.assertIn("ErrorDocument 404 /404.html", ht)
        self.assertNotIn("Strict-Transport-Security", ht)     # HSTS is the client's call, not ours

    def test_hostinger_needs_the_data_folder(self):
        with self.assertRaises(hostfiles.HostError):
            hostfiles.write(SITE, "hostinger")

    def test_docs_agree(self):
        publish = (SITE / "docs" / "PUBLISH.md").read_text(encoding="utf-8")
        launch = (SITE / "docs" / "LAUNCH-CHECKLIST.md").read_text(encoding="utf-8")
        self.assertNotIn("none are needed", publish)          # the old contradiction (section 2 vs 3)
        for doc in (publish, launch):
            self.assertIn("--mode production --host cloudflare", doc)
        for rule in CF_RULES:
            self.assertIn(rule, launch)


# ------------------------------------------------------------------ item 7: stale allergy mark
class AllergyLine(unittest.TestCase):
    def test_location_faq_uses_the_approved_line(self):
        allergen = load_all(DATA)["site"]["legal"]["allergen"]
        self.assertEqual(allergen, "Please tell your server about any allergies.")
        for mode in ("preview", "production"):
            for loc in ("grapevine", "dallas"):
                a = faq_answer(Builds.page(mode, f"{loc}/index.html"), "Do you have vegetarian options?")
                self.assertIn(f"<p>{allergen}</p>", a, (mode, loc))
                self.assertNotIn("Please ask us about allergens", a, (mode, loc))
                self.assertNotIn("Allergy and dietary info", a, (mode, loc))

    @unittest.skipUnless(REGISTER.is_file(), "no project register next to site/")
    def test_register_entry_removed(self):
        reg = json.loads(REGISTER.read_text(encoding="utf-8"))
        texts = [e["text"] for e in reg["placeholders"]]
        self.assertNotIn("[Allergy and dietary info: client to supply]", texts)
        self.assertNotIn("[Private event space and capacity: client to supply]", texts)   # 12-03: owner asked to drop it
        self.assertEqual(len(texts), 9)                       # the allergy entry and the private event space entry went


# ------------------------------------------------------------------ item 10: enquiry form required fields
class EnquiryRequired(unittest.TestCase):
    def test_note_and_aria_required(self):
        for rel in ("catering/index.html", "private-events/index.html"):
            h = Builds.page("production", rel)
            form = re.search(r'<form class="form enq-form" id="inquiry-form" novalidate.*?</form>', h, re.S).group(0)
            note = form.index("All fields are needed unless marked optional.")
            self.assertLess(note, form.index("<fieldset"), rel)        # above the fields
            self.assertEqual(len(re.findall(r'<fieldset class="enq-choice(?: kk-no-loc)?" role="radiogroup" aria-required="true"', form)), 2, rel)   # G3: the location choice hides once a restaurant is chosen
            for fid in ("e-name", "e-date", "e-guests"):
                tag = re.search(r'<input id="%s"[^>]*>' % fid, form).group(0)
                self.assertIn('aria-required="true"', tag, (rel, fid))
            for fid in ("e-phone", "e-email"):                            # one of the two is enough (hint)
                self.assertNotIn("aria-required", re.search(r'<input id="%s"[^>]*>' % fid, form).group(0), (rel, fid))
            self.assertNotIn("aria-required", re.search(r"<textarea[^>]*>", form).group(0))
            self.assertNotRegex(form, r"<input[^>]* required[ >]")         # no native required: novalidate form


# ------------------------------------------------------------------ item 14: structured data
class StructuredData(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = load_all(DATA)

    def test_restaurants_have_alternate_name(self):
        for loc in self.data["locations"]:
            b = jsonld.restaurant(self.data, loc)
            self.assertEqual(b["alternateName"], "Karma & Kocktails", loc)

    def test_organization_same_as_is_brand_only(self):
        org = jsonld.organization(self.data)
        self.assertEqual(org["sameAs"], list(self.data["site"]["social"].values()))
        dallas = self.data["locations"]["dallas"]["links"]
        for url in (dallas["instagram"], dallas["facebook"]):
            self.assertNotIn(url, org["sameAs"])
            self.assertIn(url, jsonld.restaurant(self.data, "dallas")["sameAs"])   # still on the Dallas block


if __name__ == "__main__":
    unittest.main()
