"""Tests for tools/kk/data.py and the converted data (W2a). Standard library only.

Run from karmma-kocktails-site/:
    site/.venv/Scripts/python.exe -m unittest discover -s site/tools/tests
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
sys.path.insert(0, str(TOOLS))
from kk.data import (DataError, ID_MISSING_PLAIN, load_all, safe_url, unconfirmed_counts)  # noqa: E402

DATA = TOOLS.parent / "src" / "data"
# D2: the 78 Grapevine items whose every shown price comes from the Toast sheet (applied table:
# project/qa/D2/grapevine-prices-applied.md). Every other Grapevine item stays unconfirmed.
GRAPEVINE_TOAST_CONFIRMED = frozenset((
    'vegetable-pakora', 'samosa-3-pcs', 'paneer-chilli', 'gobi-manchurian', 'chips-chilli', 'fries',
    'dynamite-chicken', 'chicken-chilli', 'chicken-65', 'mustang-chicken', 'sambal-lamb', 'shrimp-chilli',
    'samosa-chaat', 'dahi-puri', 'pani-puri', 'chatpate', 'steam-momo', 'jhol-momo', 'fried-momo',
    'chilli-momo', 'choila-momo', 'butter-tikka-momo', 'jhatka-chicken', 'karmas-delight',
    'chefs-special-fried-rice', 'chicken-tandoori', 'paneer-kebab', 'tandoori-shrimp', 'achari-chicken',
    'lamb-chops', 'paneer-tikka-masala', 'butter-paneer', 'malai-kofta', 'dal-makhani', 'aloo-gobi-masala',
    'okra-masala', 'navarattan-korma', 'palak-paneer', 'kadhai-paneer', 'matar-paneer', 'channa-masala',
    'butter-chicken', 'chicken-tikka-masala', 'rogan-josh', 'malabari-curry', 'chicken-biryani',
    'goat-biryani', 'lamb-biryani', 'vegetable-biryani', 'egg-fried-rice', 'hawaiian-fried-rice', 'thukpa',
    'spicy-garlic-wings', 'honey-garlic-wings', 'tandoori-wings', 'plain-naan', 'butter-naan', 'garlic-naan',
    'bullet-naan', 'cheese-naan', 'chef-special-naan', 'tandoori-roti', 'naan-basket-choose-3',
    'kids-delight', 'chicken-tenders', 'gulab-jamun', 'kheer', 'mithai-chaat', 'sandheko-wai-wai',
    'sadheko-aloo', 'sadheko-bhatmas', 'sadheko-peanuts', 'buff-sukuti-sadheko', 'pork-sekuwa',
    'pork-chilli', 'pork-sadheko', 'buff-sukuti-chatpate', 'sausage-on-sticks'))
assert len(GRAPEVINE_TOAST_CONFIRMED) == 78
RULES =json.loads((TOOLS / "forbidden.json").read_text(encoding="utf-8"))
F3 = "has no price. Add a price or ask your developer."


def item(**kw):
    base = {"id": "test-dish", "name": "Test Dish", "description": "", "price": 9.99, "variants": [],
            "price_on_request": False, "vegetarian": False, "photo": "", "photo_alt": "",
            "photo_rights_ok": False, "hidden": False, "confirmed": False}
    base.update(kw)
    return base


class DataCase(unittest.TestCase):
    """Each test works on a fresh copy of the real converted data."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.dir = self.tmp / "data"
        shutil.copytree(DATA, self.dir)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def doc(self, name):
        return json.loads((self.dir / name).read_text(encoding="utf-8"))

    def save(self, name, doc):
        (self.dir / name).write_text(json.dumps(doc, indent=2), encoding="utf-8")

    def edit(self, name, fn):
        d = self.doc(name)
        fn(d)
        self.save(name, d)

    def first_item(self, fn, name="menu-dallas.json"):
        def go(d):
            fn(d["categories"][0]["items"][0])
        self.edit(name, go)

    def assertFails(self, file, path_part, msg_part=None, plain_part=None):
        with self.assertRaises(DataError) as cm:
            load_all(self.dir)
        text = str(cm.exception)
        hits = [l for l in text.splitlines() if l.startswith(f"{file} > ") and path_part in l.split(":")[0]]
        self.assertTrue(hits, f"no problem for {file} > ...{path_part} in:\n{text}")
        if msg_part:
            self.assertTrue(any(msg_part in l for l in hits), f"{msg_part!r} not in {hits}")
        if plain_part:
            self.assertIn(plain_part, cm.exception.plain_text())
        return cm.exception


class TestConvertedData(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = load_all(DATA)
        cls.raw = {p.name: json.loads(p.read_text(encoding="utf-8")) for p in DATA.glob("*.json")}
        cls.text = {p.name: p.read_text(encoding="utf-8") for p in DATA.glob("*.json")}

    def items(self, loc):
        return [i for c in self.data["menus"][loc]["categories"] for i in c["items"]]

    def test_loads(self):
        self.assertEqual(set(self.data["menus"]), {"grapevine", "dallas"})

    def test_counts(self):
        g = self.raw["menu-grapevine.json"]["categories"]
        d = self.raw["menu-dallas.json"]["categories"]
        # G1: 95 food items (unchanged) + 66 bar and happy hour items from the bar photos;
        # D2: + the 5 bar items the client priced on 12-02 (71 bar items)
        self.assertEqual(sum(len(c["items"]) for c in g if not c["bar"]), 95)
        self.assertEqual(sum(len(c["items"]) for c in g), 166)
        self.assertEqual(sum(len(c["items"]) for c in d), 154)
        # D1: every visible Dallas item matches the Toast dine-in export (answer 2b).
        # D2: 78 Grapevine items take the Toast online price (answer 3); 166 - 78 = 88 stay unconfirmed
        self.assertEqual(unconfirmed_counts(self.data), {"grapevine": 88, "dallas": 0})

    def test_grapevine_bar_g1(self):
        g = self.raw["menu-grapevine.json"]["categories"]
        self.assertEqual([c["id"] for c in g if c["bar"]],
                         ["happy-hour", "cocktails", "wine", "beer-shots", "bar-snacks"])
        names = " ".join(i["name"] + " " + i["description"] for c in g for i in c["items"]).lower()
        self.assertNotIn("karma fusion", names)   # answer 3d: never added
        self.assertFalse(any("placeholder" in c for c in g if c["items"]))
        hh = self.raw["hours.json"]["grapevine"]["happy_hour"]
        # 4 to 7 PM from the client; 12-03 owner: happy hour is Monday to Thursday at both restaurants, no note
        self.assertEqual(hh, {"days": ["mon", "tue", "wed", "thu"], "from": "16:00",
                              "to": "19:00", "confirmed": True})
        self.assertEqual(self.raw["hours.json"]["dallas"]["happy_hour"]["days"], ["mon", "tue", "wed", "thu"])
        self.assertNotIn("note", self.raw["hours.json"]["dallas"]["happy_hour"])   # no note

    def test_grapevine_d2_bar_items(self):
        """D2 (answer 1): the five bar items priced by the client, and the Prosecco shown as a split.
        Not in the Toast sheet, so they stay unconfirmed."""
        g = {c["id"]: c for c in self.raw["menu-grapevine.json"]["categories"]}

        def item(cat, iid):
            return next(i for i in g[cat]["items"] if i["id"] == iid)
        for cat, iid, name, price in (("cocktails", "classic-tini-2", "Classic Tini", 14),
                                      ("cocktails", "electric-tini", "Electric Tini", 14),
                                      ("cocktails", "cosmopolitan-2", "Cosmopolitan", 14),
                                      ("beer-shots", "karma-sour", "Karma Sour", 9)):
            i = item(cat, iid)
            self.assertEqual((i["name"], i["price"], i["variants"], i["confirmed"]), (name, price, [], False))
        m = item("wine", "the-show-malbec-argentina")
        self.assertEqual(m["variants"], [{"label": "Glass", "price": 13}, {"label": "Bottle", "price": 45}])
        self.assertIs(m["confirmed"], False)
        p = item("wine", "torresella-prosecco-italy")
        self.assertEqual((p["name"], p["price"], p["confirmed"]), ("Prosecco split", 12, False))

    def test_no_hookah_category(self):
        for c in self.raw["menu-dallas.json"]["categories"]:
            self.assertNotIn("hookah", c["id"].lower())
            self.assertNotIn("hookah", c["name"].lower())
            for i in c["items"]:
                self.assertNotIn("hookah", (i["id"] + i["name"]).lower())

    def test_every_item_unconfirmed_with_id(self):
        for loc in ("grapevine", "dallas"):
            ids = [i["id"] for i in self.items(loc)]
            self.assertEqual(len(ids), len(set(ids)))
            for i in self.items(loc):
                # D1: Dallas confirmed except the hidden item (never shown). D2: a Grapevine item is
                # confirmed exactly when it is one of the items priced from the Toast sheet
                want = (not i["hidden"]) if loc == "dallas" else i["id"] in GRAPEVINE_TOAST_CONFIRMED
                self.assertIs(i["confirmed"], want, f"{loc} {i['id']}")
                self.assertTrue(i["id"])
                self.assertNotIn("[price", i["description"])

    def test_banned_text_absent(self):
        for name, t in self.text.items():
            if name == "menu-dallas.json":
                # G2: the only exception is the true/false key itself, in this file only; the word stays
                # banned in every text value and everywhere else in the file
                t = re.sub(r'"gluten_free": (true|false)', "", t)
            else:
                self.assertNotIn('"gluten_free"', t, name)
            for w in ("conflict", "clover", "halal", "gluten", "bottomless"):
                self.assertNotIn(w, t.lower(), f"{w} in {name}")

    def test_fixed_values(self):
        site, locs = self.raw["site.json"], self.raw["locations.json"]
        self.assertEqual(site["legal"]["alcohol_to_go"], RULES["alcohol_to_go_line"])
        self.assertEqual(site["legal"]["hookah"], RULES["hookah_line"])
        self.assertIs(site["release"]["hours_launch_gate"], True)
        self.assertEqual(locs["dallas"]["order_url"],
                         "https://order.toasttab.com/online/karma-kocktails-dallas-3011-gulden-ln-unit-102")
        self.assertEqual(locs["grapevine"]["order_url"],
                         "https://order.toasttab.com/online/teatro-karma-kocktails-120-s-main-st-suite-50")
        for loc in locs.values():
            # real true/false values (today both false); the line's wording rules follow the flags (D1: the
            # test no longer fails when a flag changes, the validator and test_legal_notes prove the effect)
            self.assertIsInstance(loc["alcohol_to_go_confirmed"], bool)
            self.assertIsInstance(loc["alcohol_delivery_confirmed"], bool)
            if loc["alcohol_delivery_confirmed"] is not True:
                self.assertNotIn("deliver", site["legal"]["alcohol_to_go"].lower())
            self.assertNotIn("?", loc["order_url"])
        # allergen sentence (answer 5b) never joins "alcohol" and "deliver"
        allergen = site["legal"]["allergen"].lower()
        self.assertFalse("alcohol" in allergen and "deliver" in allergen)
        karma = [i for i in self.items("dallas") if i["name"] == "Karma Fusion"]
        self.assertEqual(len(karma), 1)
        self.assertIs(karma[0]["hidden"], True)

    def test_signature_ids_resolve(self):
        self.assertEqual(self.data["warnings"], [])


class TestRules(DataCase):
    P = "categories[0].items[0]"

    def test_real_data_passes(self):
        load_all(self.dir)

    # prices
    def test_price_abc(self):
        self.first_item(lambda i: i.update(price="abc"))
        self.assertFails("menu-dallas.json", f"{self.P}.price", "must be a number")

    def test_price_three_decimals(self):
        self.first_item(lambda i: i.update(price=12.999))
        self.assertFails("menu-dallas.json", f"{self.P}.price", "2 decimals")

    def test_price_empty_string(self):
        self.first_item(lambda i: i.update(price=""))
        self.assertFails("menu-dallas.json", f"{self.P}.price", plain_part='"Vegetable Pakora" ' + F3)

    def test_price_zero(self):
        self.first_item(lambda i: i.update(price=0))
        self.assertFails("menu-dallas.json", f"{self.P}.price", plain_part=F3)

    def test_price_missing_key(self):
        self.first_item(lambda i: i.pop("price"))
        self.assertFails("menu-dallas.json", f"{self.P}.price", plain_part=F3)

    def test_price_null_no_variants_no_request(self):
        self.first_item(lambda i: i.update(price=None, variants=[]))
        self.assertFails("menu-dallas.json", f"{self.P}.price", plain_part=F3)

    def test_price_too_high_or_negative(self):
        self.first_item(lambda i: i.update(price=500))
        self.assertFails("menu-dallas.json", f"{self.P}.price")
        self.first_item(lambda i: i.update(price=-1))
        self.assertFails("menu-dallas.json", f"{self.P}.price")

    def test_price_and_variants(self):
        self.first_item(lambda i: i.update(price=9.99, variants=[{"label": "Small", "price": 5}]))
        self.assertFails("menu-dallas.json", f"{self.P}.variants")

    def test_variant_bad_price(self):
        self.first_item(lambda i: i.update(price=None, variants=[{"label": "Small", "price": ""}]))
        self.assertFails("menu-dallas.json", f"{self.P}.variants[0].price", plain_part=F3)

    def test_variant_and_request_items_pass(self):
        self.first_item(lambda i: i.update(price=None, variants=[{"label": "Small", "price": 5}, {"label": "Large", "price": 9.5}]))
        load_all(self.dir)
        self.first_item(lambda i: i.update(price=None, variants=[], price_on_request=True))
        d = load_all(self.dir)
        self.assertIs(d["menus"]["dallas"]["categories"][0]["items"][0]["price_on_request"], True)

    # text rules
    def test_halal(self):
        self.first_item(lambda i: i.update(description="Halal chicken."))
        self.assertFails("menu-dallas.json", f"{self.P}.description", "halal")

    def test_gf_word(self):
        self.first_item(lambda i: i.update(description="Crispy (GF)."))
        self.assertFails("menu-dallas.json", f"{self.P}.description", "\"GF\"")

    def test_gf_inside_word_ok(self):
        self.first_item(lambda i: i.update(description="Gfresh is not a word but passes."))
        load_all(self.dir)

    def test_gluten(self):
        self.first_item(lambda i: i.update(name="Gluten-Free Naan"))
        self.assertFails("menu-dallas.json", f"{self.P}.name", "gluten")

    # G2: the gluten_free tag (true/false, Dallas menu file only); the word ban for free text stays
    def test_gluten_free_flag_ok_in_dallas(self):
        self.first_item(lambda i: i.update(gluten_free=True))
        d = load_all(self.dir)
        self.assertIs(d["menus"]["dallas"]["categories"][0]["items"][0]["gluten_free"], True)
        self.first_item(lambda i: i.update(gluten_free=False))
        load_all(self.dir)

    def test_gluten_free_flag_must_be_bool(self):
        for bad in ("true", "Gluten-free", 1, None, ["yes"]):
            with self.subTest(value=bad):
                self.first_item(lambda i: i.update(gluten_free=bad))
                self.assertFails("menu-dallas.json", f"{self.P}.gluten_free", "true or false")

    def test_gluten_free_flag_refused_outside_dallas_menu(self):
        self.first_item(lambda i: i.update(gluten_free=True), name="menu-grapevine.json")
        self.assertFails("menu-grapevine.json", f"{self.P}.gluten_free", "only in menu-dallas.json")
        self.first_item(lambda i: i.update(gluten_free=False), name="menu-grapevine.json")
        self.assertFails("menu-grapevine.json", f"{self.P}.gluten_free", "only in menu-dallas.json")

    def test_gluten_free_flag_refused_in_catering(self):
        self.edit("catering.json", lambda d: d["groups"][0]["items"][0].update(gluten_free=True))
        self.assertFails("catering.json", "gluten_free", "unknown field")

    def test_gluten_free_flag_does_not_open_free_text(self):
        """A tagged dish still may not carry the word in its name or description, in any wording."""
        for field, text in (("description", "Gluten-free."), ("description", "gluten free"),
                            ("description", "Made without gluten."), ("name", "GF Curry")):
            with self.subTest(text=text):
                self.first_item(lambda i: i.update(gluten_free=True, **{field: text}))
                self.assertFails("menu-dallas.json", f"{self.P}.{field}")

    def test_bottomless(self):
        self.first_item(lambda i: i.update(description="Bottomless mimosas."))
        self.assertFails("menu-dallas.json", f"{self.P}.description", "bottomless")

    def test_bottomless_happy_hour(self):
        self.edit("hours.json", lambda d: d["dallas"]["happy_hour"].update(days=[], to="19:00", note="bottomless"))
        self.assertFails("hours.json", "dallas.happy_hour.note", "bottomless")

    def test_script_tag(self):
        self.first_item(lambda i: i.update(description="<script>alert(1)</script>"))
        self.assertFails("menu-dallas.json", f"{self.P}.description", "< or >")

    def test_javascript_link(self):
        self.edit("locations.json", lambda d: d["dallas"]["links"].update(reserve="javascript:alert(1)"))
        self.assertFails("locations.json", "dallas.links.reserve", "unsafe")

    def test_javascript_in_text(self):
        self.first_item(lambda i: i.update(description="java script: no; javascript:alert(1)"))
        self.assertFails("menu-dallas.json", f"{self.P}.description", "javascript")

    def test_http_link_rejected(self):
        self.edit("site.json", lambda d: d["social"].update(instagram="http://instagram.com/x"))
        self.assertFails("site.json", "social.instagram", "unsafe")

    def test_clover(self):
        self.edit("locations.json", lambda d: d["dallas"].update(order_url="https://karmmaandkocktails.cloveronline.com"))
        self.assertFails("locations.json", "dallas.order_url", "clover")

    def test_order_url_query(self):
        self.edit("locations.json", lambda d: d["grapevine"].update(
            order_url=d["grapevine"]["order_url"] + "?diningOption=takeout"))
        self.assertFails("locations.json", "grapevine.order_url", "must not contain ?")

    # hours
    def test_happy_hour_note_rules(self):
        """D2: happy_hour.note is optional plain text: one line, at most 120 characters, no HTML."""
        self.edit("hours.json", lambda d: d["grapevine"]["happy_hour"].update(note="x" * 121))
        self.assertFails("hours.json", "grapevine.happy_hour.note", "longer than 120",
                         plain_part="under 120 characters")
        self.edit("hours.json", lambda d: d["grapevine"]["happy_hour"].update(note="<b>Fri</b>"))
        self.assertFails("hours.json", "grapevine.happy_hour.note", "no HTML")
        self.edit("hours.json", lambda d: d["grapevine"]["happy_hour"].update(note="Fri\nSat"))
        self.assertFails("hours.json", "grapevine.happy_hour.note", "one line")
        self.edit("hours.json", lambda d: d["grapevine"]["happy_hour"].update(note=5))
        self.assertFails("hours.json", "grapevine.happy_hour.note", "must be a text")
        self.edit("hours.json", lambda d: d["grapevine"]["happy_hour"].update(note=""))   # empty = no note
        load_all(self.dir)

    def test_happy_hour_after_23(self):
        self.edit("hours.json", lambda d: d["dallas"]["happy_hour"].update(to="23:30"))
        self.assertFails("hours.json", "dallas.happy_hour.to", "23:00", plain_part="cannot end after 11:00 PM")

    def test_bad_time_format(self):
        self.edit("hours.json", lambda d: d["dallas"]["week"][0].update(open="9am"))
        self.assertFails("hours.json", "dallas.week[0].open", "HH:MM")

    def test_close_before_open(self):
        self.edit("hours.json", lambda d: d["dallas"]["week"][1].update(open="11:00", close="10:00", closes_next_day=False))
        self.assertFails("hours.json", "dallas.week[1].close", "not after opening")

    def test_closes_next_day_ok(self):
        self.edit("hours.json", lambda d: d["dallas"]["week"][1].update(open="11:00", close="02:00", closes_next_day=True))
        load_all(self.dir)

    def test_week_missing_day(self):
        self.edit("hours.json", lambda d: d["grapevine"]["week"].pop())
        self.assertFails("hours.json", "grapevine.week", "exactly one row")

    # ids
    def test_duplicate_id(self):
        def dup(d):
            items = d["categories"][0]["items"]
            items[1]["id"] = items[0]["id"]
        self.edit("menu-dallas.json", dup)
        self.assertFails("menu-dallas.json", "categories[0].items[1].id", "already used",
                         plain_part='"Samosa (3 pcs)" has the same ID as "Vegetable Pakora"')

    def test_missing_id(self):
        self.first_item(lambda i: i.pop("id"))
        self.assertFails("menu-dallas.json", f"{self.P}.id", "never creates", plain_part=ID_MISSING_PLAIN)

    def test_empty_id(self):
        self.first_item(lambda i: i.update(id=""))
        self.assertFails("menu-dallas.json", f"{self.P}.id", plain_part=ID_MISSING_PLAIN)

    def test_validator_never_writes(self):
        self.first_item(lambda i: i.pop("id"))
        before = (self.dir / "menu-dallas.json").read_bytes()
        with self.assertRaises(DataError):
            load_all(self.dir)
        self.assertEqual(before, (self.dir / "menu-dallas.json").read_bytes())

    # photos
    def photo_item(self):
        """(category index, item index) of the first Dallas dish with a photo key (W2p: the photo data changes
        when photos go through intake, so the tests find one instead of naming a dish)."""
        doc = json.loads((self.dir / "menu-dallas.json").read_text(encoding="utf-8"))
        for ci, c in enumerate(doc["categories"]):
            for ii, it in enumerate(c["items"]):
                if it.get("photo"):
                    return ci, ii
        self.fail("no Dallas dish has a photo key")

    def test_rendered_photo_without_alt(self):
        ci, ii = self.photo_item()
        self.edit("menu-dallas.json", lambda d: d["categories"][ci]["items"][ii].update(photo_rights_ok=True, photo_alt=""))
        self.assertFails("menu-dallas.json", f"categories[{ci}].items[{ii}].photo_alt", "alt text")

    def test_rendered_photo_with_alt_passes(self):
        ci, ii = self.photo_item()
        self.edit("menu-dallas.json", lambda d: d["categories"][ci]["items"][ii].update(
            photo_rights_ok=True, photo_alt="The dish on a plate"))
        load_all(self.dir)

    def test_photo_key_must_be_in_photos_json(self):
        ci, ii = self.photo_item()
        self.save("photos.json", {"photos": [{"key": "no-such-photo", "files": []}]})
        self.assertFails("menu-dallas.json", f"categories[{ci}].items[{ii}].photo", "not in photos.json")

    # home signature pairs (W2p note 2: pairing never depends on the photo key)
    def test_signature_pairs_valid(self):
        load_all(self.dir)

    def test_signature_pair_must_name_listed_dishes(self):
        self.edit("site.json", lambda d: d["home"].update(signature_pairs=[["grapevine:butter-chicken", "dallas:nope"]]))
        self.assertFails("site.json", "home.signature_pairs[0]", "signature_ids")

    def test_signature_pair_one_dish_per_restaurant(self):
        self.edit("site.json", lambda d: d["home"].update(
            signature_pairs=[["grapevine:butter-chicken", "grapevine:chicken-65"]]))
        self.assertFails("site.json", "home.signature_pairs[0]", "each restaurant")

    def test_signature_pair_shape(self):
        self.edit("site.json", lambda d: d["home"].update(signature_pairs=[["grapevine:butter-chicken"]]))
        self.assertFails("site.json", "home.signature_pairs[0]", "pair")
        self.edit("site.json", lambda d: d["home"].update(signature_pairs=[
            ["grapevine:butter-chicken", "dallas:butter-chicken-shrimp"],
            ["grapevine:butter-chicken", "dallas:chicken-65"]]))
        self.assertFails("site.json", "home.signature_pairs[1]", "two pairs")

    # legal and alcohol
    def test_alcohol_delivery_words(self):
        self.edit("site.json", lambda d: d["legal"].update(
            alcohol_to_go="Alcohol to go: 21 and older, valid photo ID required, must be ordered with food and on delivery."))
        self.assertFails("site.json", "legal.alcohol_to_go", "must be exactly")

    def test_alcohol_flags_booleans(self):
        self.edit("locations.json", lambda d: d["dallas"].update(alcohol_to_go_confirmed="no"))
        self.assertFails("locations.json", "dallas.alcohol_to_go_confirmed", "true or false")
        self.edit("locations.json", lambda d: d["dallas"].update(alcohol_to_go_confirmed=False, alcohol_delivery_confirmed=1))
        self.assertFails("locations.json", "dallas.alcohol_delivery_confirmed", "true or false")

    def test_hours_launch_gate_boolean(self):
        self.edit("site.json", lambda d: d["release"].update(hours_launch_gate="true"))
        self.assertFails("site.json", "release.hours_launch_gate", "true or false")

    def test_no_conflict_switch(self):
        self.edit("site.json", lambda d: d["release"].update(accept_unresolved_conflicts=True))
        self.assertFails("site.json", "release.accept_unresolved_conflicts")

    # legal business names (W3b, client answer 11c)
    def test_legal_entities_real_data(self):
        site = load_all(self.dir)["site"]
        self.assertEqual({e["location"]: e["name"] for e in site["legal"]["entities"]},
                         {"grapevine": "Teatro Bistro LLC", "dallas": "Shresha Foods Inc"})

    def test_legal_entities_shape(self):
        self.edit("site.json", lambda d: d["legal"].update(entities="Teatro Bistro LLC"))
        self.assertFails("site.json", "legal.entities", "must be a list")
        self.edit("site.json", lambda d: d["legal"].update(entities=[{"name": "X LLC", "location": "dallas", "url": ""}]))
        self.assertFails("site.json", "legal.entities[0]", "no other fields")
        self.edit("site.json", lambda d: d["legal"].update(entities=[{"name": " ", "location": "dallas"}]))
        self.assertFails("site.json", "legal.entities[0].name", "empty")

    def test_legal_entities_location(self):
        self.edit("site.json", lambda d: d["legal"].update(entities=[{"name": "X LLC", "location": "austin"}]))
        self.assertFails("site.json", "legal.entities[0].location", "unknown location")
        self.edit("site.json", lambda d: d["legal"].update(entities=[{"name": "X LLC", "location": "dallas"},
                                                                     {"name": "Y Inc", "location": "dallas"}]))
        self.assertFails("site.json", "legal.entities[1].location", "twice")

    def test_legal_entities_empty_list_allowed(self):
        self.edit("site.json", lambda d: d["legal"].update(entities=[]))
        load_all(self.dir)

    def test_hookah_line_exact(self):
        self.edit("site.json", lambda d: d["legal"].update(hookah="Hookah lounge open late."))
        self.assertFails("site.json", "legal.hookah")

    def test_hookah_outside_legal(self):
        self.first_item(lambda i: i.update(description="Pairs well with hookah."))
        self.assertFails("menu-dallas.json", f"{self.P}.description", "hookah")

    def test_hookah_category(self):
        self.edit("menu-dallas.json", lambda d: d["categories"].append(
            {"id": "smoke", "name": "Hookah", "note": "", "bar": True, "items": []}))
        e = self.assertFails("menu-dallas.json", "categories[", "hookah")
        self.assertIn("hookah section", e.plain_text())

    def test_conflict_key(self):
        self.first_item(lambda i: i.update(conflict=True))
        self.assertFails("menu-dallas.json", f"{self.P}.conflict", "not allowed")
        self.first_item(lambda i: (i.pop("conflict"), i.update(conflict_note="x")))
        self.assertFails("menu-dallas.json", f"{self.P}.conflict_note", "not allowed")

    def test_unknown_item_field(self):
        self.first_item(lambda i: i.update(confimed=True))
        self.assertFails("menu-dallas.json", f"{self.P}.confimed", "unknown field")

    def test_all_problems_listed_at_once(self):
        def go(d):
            items = d["categories"][0]["items"]
            items[0]["price"] = "abc"
            items[1]["description"] = "halal"
        self.edit("menu-dallas.json", go)
        with self.assertRaises(DataError) as cm:
            load_all(self.dir)
        self.assertGreaterEqual(len(cm.exception.problems), 2)

    def test_optional_keys_default_in_memory(self):
        self.first_item(lambda i: [i.pop(k) for k in ("vegetarian", "photo", "photo_alt", "photo_rights_ok", "hidden")])
        d = load_all(self.dir)
        it = d["menus"]["dallas"]["categories"][0]["items"][0]
        self.assertIs(it["hidden"], False)
        self.assertNotIn("hidden", self.doc("menu-dallas.json")["categories"][0]["items"][0])

    def test_hidden_signature_warns(self):
        self.edit("menu-grapevine.json", lambda d: [i.update(hidden=True) for c in d["categories"]
                                                     for i in c["items"] if i["id"] == "chicken-65"])
        d = load_all(self.dir)
        # shared plate (Dallas still has it): the plate stays, and the warning says so (owner 12-01)
        self.assertEqual(d["warnings"], ["Chicken 65 is shown on the home page. It is now hidden, so its plate stays "
                                         "on the home page and shows \"Not on the Grapevine menu\"."])

    def test_hidden_signature_at_both_warns_one_dish_fewer(self):
        for name in ("menu-grapevine.json", "menu-dallas.json"):
            self.edit(name, lambda d: [i.update(hidden=True) for c in d["categories"]
                                       for i in c["items"] if i["id"] == "chicken-65"])
        d = load_all(self.dir)
        self.assertEqual(d["warnings"], ["Chicken 65 is shown on the home page. It is now hidden, so the home page "
                                         "shows one dish fewer."])

    def test_deleted_signature_at_one_warns_both_outcomes(self):
        self.edit("menu-dallas.json", lambda d: [c.update(items=[i for i in c["items"] if i["id"] != "chicken-65"])
                                                 for c in d["categories"]])
        d = load_all(self.dir)
        self.assertEqual(d["warnings"], ["dallas:chicken-65 is shown on the home page. It is now deleted, so the home "
                                         "page shows one dish fewer, or, if it shared a plate with the other "
                                         "restaurant, that plate stays and shows \"Not on the Dallas menu\"."])


class TestSafeUrl(unittest.TestCase):
    def test_allowed(self):
        for u in ("https://example.com/x", "tel:+14697221100", "mailto:a@b.co", "/menu/dallas/"):
            self.assertEqual(safe_url(u), u)

    def test_rejected(self):
        for u in ("javascript:alert(1)", "JavaScript:alert(1)", " javascript:alert(1)", "http://x.com", "//x.com",
                  "data:text/html,1", "https://", "tel:", "ftp://x.com", "https://x.com/\"onmouseover"):
            with self.assertRaises(ValueError, msg=u):
                safe_url(u)


if __name__ == "__main__":
    unittest.main()
