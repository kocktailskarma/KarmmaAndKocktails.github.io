"""Copy static assets and write the data file for scripts (BUILD-PLAN 7 steps 4 and 6, ADR-4).

`src/static/` is copied to `<out>/assets/`, except `photos/`: only files listed in photos.json are
copied, each with its SHA-256 verified. favicon.ico is also copied to the site root, where browsers
ask for it.

W7 content-hash names (`AssetMap`): `css/` and `js/` are not copied as they are. Each page asks for
its style sheets in cascade order (style.css, inner.css, the page's own `css` entries); the sheets are
joined, in that order, into ONE file `assets/css/kk-<hash>.css` whose first line names its parts.
Each script becomes `assets/js/<name>.<hash>.js`, and the generated data file
`assets/js/kk-data.<hash>.js`. The hash is the first 10 hex digits of the SHA-256 of the file's
bytes, so a changed file gets a new name and a host can cache assets for a long time. Only the
bundles and scripts a page or stub asked for are written.

`assets/js/kk-data.js` holds only the time zone, each location's hours (with its `confirmed` flag,
phone and tel: link for the neutral status line), special days and happy hour. Scripts write it
with textContent only.
"""
import hashlib
import json
import re
import shutil
from pathlib import Path

from . import hours as hours_mod
from .data import safe_url

SKIP_DIRS = {"photos", "css", "js"}
HASH_LEN = 10
SHEET_RE = re.compile(r"^[a-z0-9][a-z0-9-]*\.css$")
SCRIPT_RE = re.compile(r"^[a-z0-9][a-z0-9-]*\.js$")
PHOTO_EXT = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".gif", ".mov", ".mp4"}
INTAKE_MSG = "Photos must go through photo intake first (ask your developer)."


class AssetError(Exception):
    pass


CSS_TOKEN = re.compile(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|/\*.*?\*/|\s+|[^"\'/\s]+|/', re.S)


def minify_css(text):
    """Smaller CSS with the same meaning: comments go, runs of white space become one space, and the
    space next to { } ; , and > is dropped. Quoted strings (data: URLs) are kept exactly. A space
    before ':' is kept (it is a descendant selector)."""
    out = []
    for tok in CSS_TOKEN.findall(text):
        if tok.startswith("/*"):
            tok = " "
        elif tok.isspace():
            tok = " "
        if tok == " " and out and out[-1] == " ":
            continue
        out.append(tok)
    s = "".join(out)
    parts = re.split(r'("(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\')', s)
    for i in range(0, len(parts), 2):
        parts[i] = re.sub(r" ?([{};,>]) ?", r"\1", parts[i])
        parts[i] = re.sub(r";}", "}", parts[i])
    return "".join(parts).strip()


def content_hash(data):
    return hashlib.sha256(data).hexdigest()[:HASH_LEN]


class AssetMap:
    """Content-hash names for the CSS bundles and scripts of one build (see the module text).

    Templates call css_href([sheets]) and js_href(name); the build then writes every file that was
    asked for with write(out_dir). `data` (the loaded site data) is needed only for kk-data.js."""

    def __init__(self, static_dir, data=None):
        self.static_dir = Path(static_dir)
        self.data = data
        self.files = {}         # output path under assets/ -> bytes
        self._css = {}
        self._js = {}

    def _read(self, sub, name, pattern):
        if not isinstance(name, str) or not pattern.match(name):
            raise AssetError(f"asset name {name!r}: only lower-case file names in src/static/{sub}/")
        p = self.static_dir / sub / name
        if not p.is_file():
            raise AssetError(f"src/static/{sub}/{name} is missing (asked for by a template or pages.json)")
        return p.read_bytes()

    def css_href(self, sheets):
        """Site-relative URL of the one bundle made of `sheets`, joined in the given order."""
        sheets = [s for s in sheets if s]
        if not sheets:
            raise AssetError("a page asked for an empty list of style sheets")
        key = tuple(dict.fromkeys(sheets))
        if key not in self._css:
            head = ("/* Built by tools/build.py from src/static/css: " + " + ".join(key) +
                    " (in this order). Do not edit. */\n").encode("utf-8")
            body = b"".join(minify_css(self._read("css", s, SHEET_RE).decode("utf-8")).encode("utf-8") + b"\n"
                            for s in key)
            blob = head + body
            rel = f"css/kk-{content_hash(blob)}.css"
            self.files[rel] = blob
            self._css[key] = "/assets/" + rel
        return self._css[key]

    def js_href(self, name):
        """Site-relative URL of src/static/js/<name> under its content-hash name; `kk-data.js` is
        the generated data file (needs `data`)."""
        if name not in self._js:
            if name == "kk-data.js":
                if self.data is None:
                    raise AssetError("kk-data.js needs the site data (the build passes it)")
                blob = js_data(self.data).encode("utf-8")
            else:
                blob = self._read("js", name, SCRIPT_RE)
            rel = f"js/{name[:-3]}.{content_hash(blob)}.js"
            self.files[rel] = blob
            self._js[name] = "/assets/" + rel
        return self._js[name]

    def write(self, out_dir):
        assets = Path(out_dir) / "assets"
        for rel, blob in sorted(self.files.items()):
            dest = assets / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(blob)
        return sorted(self.files)


_MAPS = {}


def asset_map(static_dir, data=None, fresh=False):
    """The shared AssetMap of one static folder: the build starts a fresh one (with the data), and the
    redirect stubs, rendered by their own environment, use the same map so their bundle is written."""
    key = str(Path(static_dir).resolve())
    if fresh or key not in _MAPS:
        _MAPS[key] = AssetMap(static_dir, data)
    elif data is not None:
        _MAPS[key].data = data
    return _MAPS[key]


def copy_static(static_dir, out_dir, photo_table):
    static_dir, out_dir = Path(static_dir), Path(out_dir)
    photos_dir = static_dir / "photos"
    if photos_dir.is_dir():
        bad = [p.name for p in photos_dir.rglob("*") if p.is_file() and p.suffix.lower() in PHOTO_EXT]
        if bad:
            raise AssetError(f"src/static/photos/{bad[0]}: {INTAKE_MSG}")
    assets = out_dir / "assets"
    for p in sorted(static_dir.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(static_dir)
        if rel.parts[0] in SKIP_DIRS:
            continue
        dest = assets / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(p, dest)
    for src, rel in photo_table.files_to_copy(static_dir):
        dest = assets / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest)
    ico = static_dir / "icons" / "favicon.ico"
    if ico.is_file():
        shutil.copyfile(ico, out_dir / "favicon.ico")


def js_data(data):
    out = {"timeZone": data["site"]["time_zone"], "locations": {}}
    for loc, L in data["locations"].items():
        H = data["hours"][loc]
        hh = H["happy_hour"]
        out["locations"][loc] = {
            "short": L["short"],
            "confirmed": H["confirmed"] is True,
            "phone": L["phone"],
            "tel": safe_url(L["tel"]),
            "week": hours_mod.js_week(H["week"]),
            "specialDays": [dict(d) for d in H["special_days"]],
            "happyHour": None if "placeholder" in hh else {
                "days": list(hh["days"]), "from": hours_mod.minutes(hh["from"]),
                "to": hours_mod.minutes(hh["to"]), "confirmed": hh["confirmed"] is True},
        }
    text = json.dumps(out, ensure_ascii=True, indent=1, sort_keys=False)
    text = text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    return ("/* Generated by tools/build.py from src/data (hours.json, locations.json, site.json). "
            "Do not edit. */\nwindow.KK_DATA = " + text + ";\n")


def write_js_data(data, out_dir, amap=None):
    """Write kk-data.js under its content-hash name (W7); returns its site-relative URL."""
    amap = amap or AssetMap(Path(out_dir), data)
    amap.data = data
    href = amap.js_href("kk-data.js")
    rel = href[len("/assets/"):]
    dest = Path(out_dir) / "assets" / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(amap.files[rel])
    return href
