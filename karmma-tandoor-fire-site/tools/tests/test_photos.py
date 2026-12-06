"""Photo table and helper: known, unknown and unapproved keys (W2b, BUILD-PLAN ADR-8).

    site/.venv/Scripts/python.exe -m unittest discover -s site/tools/tests -p "test_photos.py"
"""
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parent.parent
SITE = TOOLS.parent
sys.path.insert(0, str(TOOLS))

from jinja2 import DictLoader, Environment, StrictUndefined  # noqa: E402

from kk.photos import PhotoError, PhotoTable  # noqa: E402

PARTIAL = (SITE / "src" / "templates" / "partials" / "photo.html").read_text(encoding="utf-8")


def table():
    return PhotoTable({"photos": [
        {"key": "momo", "register_id": None, "alt": "Steamed momo", "light": True,
         "files": [{"path": "photos/momo-400.webp", "width": 400, "height": 267, "sha256": "a"},
                   {"path": "photos/momo-800.webp", "width": 800, "height": 534, "sha256": "b"}]},
        {"key": "logo", "register_id": "RP-001", "alt": "",
         "files": [{"path": "photos/logo-96.webp", "width": 96, "height": 96, "sha256": "c"}]},
        {"key": "withdrawn", "register_id": None, "alt": "x", "approved": False,
         "files": [{"path": "photos/w-400.webp", "width": 400, "height": 300, "sha256": "d"}]},
        {"key": "empty", "register_id": None, "alt": "x", "files": []},
    ]})


def render(src, photos):
    env = Environment(loader=DictLoader({"partials/photo.html": PARTIAL, "t.html": src}), autoescape=True,
                      undefined=StrictUndefined)
    env.globals["photos"] = photos
    return env.get_template("t.html").render()


class Helper(unittest.TestCase):
    def test_known_key(self):
        p = table().get("momo", 400)
        self.assertEqual(p["src"], "/assets/photos/momo-400.webp")
        self.assertEqual((p["width"], p["height"]), (800, 534))
        self.assertEqual(p["alt"], "Steamed momo")
        self.assertIn("momo-800.webp 800w", p["srcset"])

    def test_unknown_and_unapproved(self):
        t = table()
        for key in ("nope", "withdrawn", "empty", "", None):
            self.assertIsNone(t.get(key, 400))
            self.assertFalse(t.available(key))

    def test_item_needs_rights(self):
        t = table()
        self.assertIsNone(t.for_item({"photo": "momo", "photo_rights_ok": False}, 400))
        self.assertIsNone(t.for_item({"photo": "nope", "photo_rights_ok": True}, 400))
        p = t.for_item({"photo": "momo", "photo_rights_ok": True, "photo_alt": "Momo plate"}, 400)
        self.assertEqual(p["alt"], "Momo plate")

    def test_unregistered_rendered(self):
        t = table()
        t.get("momo", 400)
        t.get("logo", 96)
        self.assertEqual(t.unregistered_rendered(), ["momo"])

    def test_bad_table(self):
        with self.assertRaises(PhotoError):
            PhotoTable({"photos": [{"key": "a", "files": [{"path": "photos/a.jpg", "width": 1, "height": 1, "sha256": "x"}]}]})
        with self.assertRaises(PhotoError):
            PhotoTable({"photos": [{"key": "a", "files": []}, {"key": "a", "files": []}]})

    def test_sha256_verified_on_copy(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "photos").mkdir()
            (Path(d) / "photos" / "a-400.webp").write_bytes(b"RIFF....WEBP")
            good = hashlib.sha256(b"RIFF....WEBP").hexdigest()
            entry = lambda h: {"photos": [{"key": "a", "files": [{"path": "photos/a-400.webp", "width": 400, "height": 300, "sha256": h}]}]}
            self.assertEqual(len(PhotoTable(entry(good)).files_to_copy(d)), 1)
            with self.assertRaises(PhotoError):
                PhotoTable(entry("0" * 64)).files_to_copy(d)


class Partial(unittest.TestCase):
    def test_known_key_writes_img(self):
        out = render('{% from "partials/photo.html" import photo %}{{ photo("momo", 400, sizes="50vw") }}', table())
        self.assertIn('<img src="/assets/photos/momo-400.webp"', out)
        self.assertIn('width="800" height="534"', out)
        self.assertIn('alt="Steamed momo"', out)
        self.assertIn('sizes="50vw"', out)

    def test_unknown_or_unapproved_writes_nothing(self):
        for key in ("nope", "withdrawn", "empty"):
            out = render('{% from "partials/photo.html" import photo %}[{{ photo("' + key + '", 400) }}]', table())
            self.assertEqual(out, "[]")

    def test_item_without_rights_writes_nothing(self):
        t = table()
        src = '{% from "partials/photo.html" import photo %}[{{ photo("", 400, item=it) }}]'
        env = Environment(loader=DictLoader({"partials/photo.html": PARTIAL, "t.html": src}), autoescape=True,
                          undefined=StrictUndefined)
        env.globals["photos"] = t
        self.assertEqual(env.get_template("t.html").render(it={"photo": "momo", "photo_rights_ok": False}), "[]")
        self.assertIn("<img", env.get_template("t.html").render(it={"photo": "momo", "photo_rights_ok": True}))

    def test_alt_is_escaped(self):
        t = PhotoTable({"photos": [{"key": "x", "alt": "<b>\"x\"</b>", "files": [
            {"path": "photos/x-400.webp", "width": 400, "height": 300, "sha256": "a"}]}]})
        out = render('{% from "partials/photo.html" import photo %}{{ photo("x", 400) }}', t)
        self.assertIn('alt="&lt;b&gt;&#34;x&#34;&lt;/b&gt;"', out)


class RealTable(unittest.TestCase):
    def test_photos_json_matches_files(self):
        doc = json.loads((SITE / "src" / "data" / "photos.json").read_text(encoding="utf-8"))
        t = PhotoTable(doc)
        files = t.files_to_copy(SITE / "src" / "static")
        self.assertTrue(files)
        on_disk = {p.name for p in (SITE / "src" / "static" / "photos").glob("*.webp")}
        self.assertEqual({Path(r).name for _, r in files}, on_disk)

    def test_location_hero_photos(self):
        """W2q: each location page's hero_photo is an approved, registered key with alt text, 4:3 like the hero box,
        sizes 400, 720 (the file a 2x phone loads), 1600; no file wider than its crop allows."""
        doc = json.loads((SITE / "src" / "data" / "photos.json").read_text(encoding="utf-8"))
        t = PhotoTable(doc)
        copy = json.loads((SITE / "src" / "data" / "pages.json").read_text(encoding="utf-8"))["location_copy"]
        self.assertEqual({k: v["hero_photo"] for k, v in copy.items()},
                         {"grapevine": "group-grapevine", "dallas": "group-dallas"})
        for loc, key in (("grapevine", "group-grapevine"), ("dallas", "group-dallas")):
            e = t.entry(key)
            self.assertIsNotNone(e, key)
            self.assertTrue(e.get("register_id"), key)
            self.assertIn(loc.capitalize(), e["alt"])
            self.assertEqual(sorted(f["width"] for f in e["files"]), [400, 720, 1600], key)
            for f in e["files"]:
                self.assertEqual(f["width"] * 3, f["height"] * 4, f["path"])
        self.assertTrue(t.available("storefront"))      # still the home "Our story" photo

    def test_menu_item_photos(self):
        """W2r: every menu item that shows a photo uses an approved, registered key, has its own alt text and a
        400 px file (the menu circle loads it); menu photo files stay small; no excluded picture is listed."""
        doc = json.loads((SITE / "src" / "data" / "photos.json").read_text(encoding="utf-8"))
        t = PhotoTable(doc)
        used = set()
        for loc in ("grapevine", "dallas"):
            menu = json.loads((SITE / "src" / "data" / f"menu-{loc}.json").read_text(encoding="utf-8"))
            for cat in menu["categories"]:
                for it in cat["items"]:
                    if it.get("photo_rights_ok") is True:
                        e = t.entry(it.get("photo"))
                        self.assertIsNotNone(e, f"{loc}:{it['id']}")
                        self.assertTrue(e.get("register_id"), it["photo"])
                        self.assertTrue(it.get("photo_alt", "").strip(), f"{loc}:{it['id']} has no photo_alt")
                        self.assertIn(400, [f["width"] for f in e["files"]], it["photo"])
                        used.add(it["photo"])
                    else:
                        self.assertFalse(t.item_available(it), f"{loc}:{it['id']}")
        self.assertEqual(used, {
            "shrimp-chilli", "thakali-set", "chicken-65", "thukpa", "momo", "sekuwa-set", "butter-chicken",
            "fried-momo", "choila-momo", "nitro", "himalayan-curry", "karmas-delight",
            "chicken-tandoori", "choila-set", "biryani", "garlic-naan"})
        # W7b: the two stock-looking pictures are off the site until the client answers
        for key, rid in (("dahi-puri", "MP-010"), ("chatpate", "SN-004")):
            self.assertIsNone(t.entry(key), key)
            self.assertNotIn(rid, {e.get("register_id") for e in doc["photos"]})
            self.assertFalse(list((SITE / "src" / "static" / "photos").glob(f"{key}-*")), key)
        for key in used:
            f400 = [f for f in t.entry(key)["files"] if f["width"] == 400][0]
            size = (SITE / "src" / "static" / f400["path"]).stat().st_size
            self.assertLess(size, 40_000, f"{f400['path']} is {size} bytes")
        ids = {e.get("register_id") for e in doc["photos"]}
        for bad in [f"RP-{n:03d}" for n in range(22, 27)] + ["RP-034", "RP-035", "RP-036", "MP-005", "MP-056",
                                                             "MP-002", "MP-076"]:
            self.assertNotIn(bad, ids)

    def test_home_card_photos_not_upscaled_strips(self):
        """W7b: chicken-65 is a square crop (the home card and the menu circle are square), at least 600 px."""
        t = PhotoTable(json.loads((SITE / "src" / "data" / "photos.json").read_text(encoding="utf-8")))
        files = t.entry("chicken-65")["files"]
        self.assertTrue(all(f["width"] == f["height"] for f in files), files)
        self.assertGreaterEqual(max(f["width"] for f in files), 600)

    def test_only_photo_partial_writes_img(self):
        hits = [p.relative_to(SITE / "src" / "templates").as_posix()
                for p in (SITE / "src" / "templates").rglob("*.html") if "<img" in p.read_text(encoding="utf-8")]
        self.assertEqual(hits, ["partials/photo.html"])


if __name__ == "__main__":
    unittest.main()
