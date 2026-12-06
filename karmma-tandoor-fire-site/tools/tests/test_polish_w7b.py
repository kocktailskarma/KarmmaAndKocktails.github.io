"""W7b polish: the rendered results of the card's items (home notes, happy-hour price marks, order cards,
contact line, gluten-free legend, axe markup) and the static enquiry-address rule.

    site/.venv/Scripts/python.exe -m unittest discover -s site/tools/tests -p "test_polish_w7b.py"

Pages are rendered with build.render_pages() into a temporary folder (preview and production), from the
real data or an in-memory copy changed by the test (as test_menu.py does).
"""
import copy
import html as html_mod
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
from kk import pages  # noqa: E402
from kk.data import load_all  # noqa: E402

DATA_DIR = SITE / "src" / "data"
PRICE_MARK = "[Prices: client to confirm]"
LEGEND = '<p class="menu-key">Gluten-free: the dishes marked gluten-free on our Dallas menu.</p>'


def render_all(data, mode):
    tmp = Path(tempfile.mkdtemp(prefix="kk-w7b-"))
    try:
        pages_doc = pages.load_pages(DATA_DIR / "pages.json")
        build.render_pages(SITE, data, pages_doc, mode, tmp)
        return {p.relative_to(tmp).as_posix(): p.read_text(encoding="utf-8") for p in tmp.rglob("*.html")}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def visible_text(h):
    """Text a visitor can read: no scripts, styles, comments or tag attributes."""
    h = re.sub(r"<(script|style)\b.*?</\1>", " ", h, flags=re.S | re.I)
    h = re.sub(r"<!--.*?-->", " ", h, flags=re.S)
    return html_mod.unescape(re.sub(r"<[^>]+>", " ", h))


def box(h, loc):
    m = re.search(r'<div class="hh2" data-loc="%s">(.*?)</div>' % loc, h, re.S)
    return m.group(1) if m else None


class RealData(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = load_all(DATA_DIR)
        cls.html = render_all(cls.data, "preview")

    def test_home_price_note_follows_grapevine_prices(self):
        """12-03 (owner): the home signature plates show no prices, so no price note and no price lines."""
        h = self.html["index.html"]
        plates = h.split('id="plates-track"', 1)[1].split("</ol>", 1)[0]
        self.assertNotIn("plate-card__price", plates)
        self.assertNotIn("$", plates)
        foot = h.split('class="container plates__foot"', 1)[1].split("</section>", 1)[0]
        self.assertNotIn("Prices shown for", foot)
        self.assertNotIn(PRICE_MARK, foot)

    def test_home_bar_sentence_from_data(self):
        """G1: both menus have bar sections with visible items, so the home line names both."""
        self.assertEqual(pages.bar_menu_locs(self.data), ["grapevine", "dallas"])
        h = self.html["index.html"]
        self.assertIn("Both restaurants serve drinks. Both bar menus are online now.", h)
        self.assertNotIn("The Dallas bar menu is online now", h)

    def test_grapevine_happy_hour_grid_marked(self):
        """G1: the Grapevine grid prices are unconfirmed: the mark shows by the grid on home, the Grapevine
        page box and its FAQ; the Dallas grid (all confirmed) carries none."""
        self.assertFalse(pages.grid_confirmed(self.data, "grapevine", pages.load_pages(DATA_DIR / "pages.json")["happy_hour_grid"]))
        home, gv, dl = self.html["index.html"], self.html["grapevine/index.html"], self.html["dallas/index.html"]
        self.assertIn(PRICE_MARK, box(home, "grapevine"))
        self.assertNotIn(PRICE_MARK, box(home, "dallas"))
        self.assertIn(PRICE_MARK, box(gv, "grapevine"))
        faq = re.search(r"Happy hour at Grapevine runs .*?</p>", gv, re.S).group(0)
        self.assertIn(PRICE_MARK, faq)
        self.assertNotIn(PRICE_MARK, dl)

    def test_contact_email_line_points_to_buttons(self):
        h = self.html["contact/index.html"]
        self.assertIn("or email us (see the Email buttons above), and tell us what did not work.", h)

    def test_gluten_free_legend_without_gf(self):
        h = self.html["menu/dallas/index.html"]
        self.assertEqual(h.count(LEGEND), 1)
        self.assertIsNone(re.search(r"\bGF\b", visible_text(h)))
        self.assertNotIn("menu-key", self.html["menu/grapevine/index.html"])

    def test_menu_happy_hour_line_unchanged(self):
        """12-03 owner: happy hour is Monday to Thursday at both restaurants."""
        self.assertIn("Happy hour 4 PM to 7 PM, Monday to Thursday.</p>",
                      self.html["menu/grapevine/index.html"])
        self.assertIn("Happy hour 4 PM to 7 PM, Monday to Thursday.</p>", self.html["menu/dallas/index.html"])

    def test_no_aside_inside_main_and_banner_is_a_region(self):
        """axe moderate findings (W3b): no complementary landmark inside <main>; the preview banner is a
        named region."""
        for name, h in self.html.items():
            main = re.search(r"<main\b.*?</main>", h, re.S)
            if main:
                self.assertNotIn("<aside", main.group(0), name)
            self.assertIn('<p class="kk-preview-banner" role="region" aria-label="Preview notice">', h, name)

    def test_order_help_line_has_no_midnight_sentence(self):
        h = self.html["order/index.html"]
        help_line = re.search(r'<p class="order__help">.*?</p>', h, re.S).group(0)
        self.assertNotIn("midnight", help_line)

    def test_no_enquiry_address_as_visible_text(self):
        """W3e: an enquiry address is never visible text in the built pages (only mailto links and data
        attributes); the after-send panel (written by enquiry.js after a send) is the only place it shows."""
        emails = [L["enquiry_email"] for L in self.data["locations"].values() if L.get("enquiry_email")]
        self.assertTrue(emails)
        for name, h in self.html.items():
            text = visible_text(h).lower()
            for e in emails:
                self.assertNotIn(e.lower(), text, name)
        # the address still reaches the page for the buttons and the panel
        self.assertTrue(any(f"mailto:{emails[0]}" in h for h in self.html.values()))


class OrderCardsUnconfirmedHours(unittest.TestCase):
    """W4: in production with unconfirmed hours each order card says "Hours being confirmed" once."""

    def test_neutral_line_once_per_card(self):
        data = copy.deepcopy(load_all(DATA_DIR))
        for loc in data["hours"]:
            data["hours"][loc]["confirmed"] = False
        data["site"]["release"]["accept_unconfirmed_hours"] = False
        for mode, want in (("production", 1), ("preview", 1)):
            with self.subTest(mode=mode):
                h = render_all(data, mode)["order/index.html"]
                cards = re.findall(r'<li class="op-loc op-card" data-loc="([a-z]+)"(?: data-for="[a-z]+")?>(.*?)</li>\s*(?=<li class="op-loc|</ul>)', h, re.S)
                self.assertEqual(len(cards), len(data["locations"]))
                for loc, card in cards:
                    self.assertEqual(card.count("Hours being confirmed"), want, (mode, loc))
                    if mode == "preview":
                        self.assertIn("op-card__hours", card)       # preview still shows the times (with marks)
                    else:
                        self.assertNotIn("op-card__hours", card)

    def test_confirmed_hours_show_times(self):
        h = render_all(load_all(DATA_DIR), "production")["order/index.html"]
        self.assertEqual(h.count('class="op-card__hours"'), 2)


class OrderRememberedNoShift(unittest.TestCase):
    """W7b item 11: order.js runs before the card list (no defer) and order.css paints the remembered card
    first for every location key, so the later DOM move shifts nothing (browser proof: test_order_browser)."""

    def test_script_before_list_without_defer(self):
        h = render_all(load_all(DATA_DIR), "production")["order/index.html"]
        tag = re.search(r'<script src="/assets/js/order\.[0-9a-f]+\.js"( defer)?></script>', h)
        self.assertIsNotNone(tag)
        self.assertIsNone(tag.group(1), "order.js must not be deferred")
        self.assertLess(tag.start(), h.index("data-order-list"))
        self.assertEqual(len(re.findall(r'/assets/js/order\.[0-9a-f]+\.js', h)), 1)

    def test_css_rule_for_every_location(self):
        css = (SITE / "src" / "static" / "css" / "order.css").read_text(encoding="utf-8")
        for loc in load_all(DATA_DIR)["locations"]:
            self.assertIn(f'[data-kk-first="{loc}"] .op-card[data-loc="{loc}"]', css, loc)


if __name__ == "__main__":
    unittest.main()
