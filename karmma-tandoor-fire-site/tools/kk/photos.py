"""Photo table and the photo helper (BUILD-PLAN ADR-8, 5.2, 5.5).

`src/data/photos.json` (manager-only) lists every photo the site may show:
    {"photos": [{"key", "alt", "register_id", "light"?, "approved"?, "files": [{"path", "width", "height", "sha256"}]}]}
Templates and menu items refer to photo KEYS only. `partials/photo.html` is the only template that
writes <img>; it asks `PhotoTable.get(key, size)` for src, srcset, width, height and alt.

An unknown key, an entry with no files, or an entry with `"approved": false` gives None, so the
place shows nothing (no empty element, no stock image). A menu item's photo also needs
`photo_rights_ok: true` on the item. `register_id: null` means "not through photo intake yet"
(W2p): allowed in preview; the production gate fails on every such photo that was rendered.
"""
import hashlib
import json
from pathlib import Path


class PhotoError(Exception):
    pass


def load_table(path):
    p = Path(path)
    if not p.is_file():
        return {"photos": []}
    return json.loads(p.read_text(encoding="utf-8-sig"))   # W7c: a UTF-8 BOM is accepted


def entries(doc):
    if doc is None:
        return []
    items = doc.get("photos") if isinstance(doc, dict) else doc
    return [e for e in items or [] if isinstance(e, dict)]


class PhotoTable:
    def __init__(self, doc):
        self.by_key = {}
        for e in entries(doc):
            key = e.get("key")
            if not isinstance(key, str) or not key:
                raise PhotoError("photos.json: every photo needs a key")
            if key in self.by_key:
                raise PhotoError(f"photos.json: key {key!r} is listed twice")
            files = e.get("files")
            if not isinstance(files, list):
                raise PhotoError(f"photos.json > {key}: files must be a list")
            for f in files:
                if not (isinstance(f, dict) and isinstance(f.get("path"), str) and f["path"].startswith("photos/")
                        and f["path"].lower().endswith(".webp") and isinstance(f.get("width"), int)
                        and isinstance(f.get("height"), int) and isinstance(f.get("sha256"), str)):
                    raise PhotoError(f"photos.json > {key}: each file needs path (photos/....webp), width, height, sha256")
            if not isinstance(e.get("alt", ""), str):
                raise PhotoError(f"photos.json > {key}: alt must be text")
            self.by_key[key] = e
        self.rendered = set()   # keys written into a page

    def entry(self, key):
        e = self.by_key.get(key) if isinstance(key, str) else None
        if not e or not e.get("files") or e.get("approved") is False:
            return None
        return e

    def available(self, key):
        """True when photo(key) would write an <img> (templates use it to skip a wrapper)."""
        return self.entry(key) is not None

    def item_available(self, item):
        return bool(item) and item.get("photo_rights_ok") is True and self.available(item.get("photo"))

    def light(self, key):
        e = self.entry(key)
        return bool(e and e.get("light"))

    def get(self, key, size, alt=None):
        """Everything <img> needs, or None when the key has no approved entry.
        size = the wanted file width for `src` (nearest file is used)."""
        e = self.entry(key)
        if e is None:
            return None
        files = sorted(e["files"], key=lambda f: f["width"])
        src = min(files, key=lambda f: (abs(f["width"] - int(size)), -f["width"]))
        big = files[-1]
        self.rendered.add(key)
        return {
            "key": key,
            "src": "/assets/" + src["path"],
            "srcset": ", ".join(f"/assets/{f['path']} {f['width']}w" for f in files) if len(files) > 1 else "",
            "width": big["width"],
            "height": big["height"],
            "alt": e.get("alt", "") if alt is None else alt,
            "light": bool(e.get("light")),
        }

    def for_item(self, item, size):
        """A menu item's photo: only with an approved entry AND photo_rights_ok on the item."""
        if not item or not item.get("photo") or item.get("photo_rights_ok") is not True:
            return None
        return self.get(item["photo"], size, alt=(item.get("photo_alt") or None))

    def url(self, key, width):
        """Site-relative URL of one file (for og:image and preload), or ''."""
        e = self.entry(key)
        if e is None:
            return ""
        f = min(e["files"], key=lambda f: abs(f["width"] - int(width)))
        self.rendered.add(key)
        return "/assets/" + f["path"]

    def unregistered_rendered(self):
        return sorted(k for k in self.rendered if self.by_key[k].get("register_id") in (None, ""))

    def files_to_copy(self, static_dir):
        """[(source Path, relative path)] of every listed file, each SHA-256 verified."""
        out = []
        for key, e in self.by_key.items():
            for f in e.get("files", []):
                src = Path(static_dir) / f["path"]
                if not src.is_file():
                    raise PhotoError(f"photos.json > {key}: file {f['path']} is missing in src/static/")
                h = hashlib.sha256(src.read_bytes()).hexdigest()
                if h != f["sha256"].lower():
                    raise PhotoError(f"photos.json > {key}: {f['path']} does not match its sha256 (file changed?)")
                out.append((src, f["path"]))
        return out
