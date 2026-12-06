"""Test helpers for the W7 content-hash asset names (tools/kk/assets.py AssetMap).

A page links ONE style sheet `/assets/css/kk-<hash>.css` (its parts joined in cascade order; the first
line names them) and each script as `/assets/js/<name>.<hash>.js`. These helpers let a test keep
asserting what it asserted before ("this page loads catering.css", "this page loads menu.js").
"""
import re
import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parent.parent
SITE = TOOLS.parent
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

HASH_LEN = 10   # kk/assets.py HASH_LEN (kept here so the browser tests need no Jinja/markupsafe; test_render checks both agree)
HASH = r"[0-9a-f]{%d}" % HASH_LEN
SHEET_HREF = re.compile(r'<link rel="stylesheet" href="(/assets/css/kk-%s\.css)">' % HASH)
PARTS = re.compile(r"^/\* Built by tools/build\.py from src/static/css: (.+?) \(in this order\)\. Do not edit\. \*/")


def script_tags(html, name):
    """Every <script src> of src/static/js/<name> (or the generated kk-data.js) in the page."""
    stem = re.escape(name[:-3])
    return re.findall(r'<script src="/assets/js/%s\.%s\.js" defer></script>' % (stem, HASH), html)


def script_src(html, name):
    m = re.search(r'src="(/assets/js/%s\.%s\.js)"' % (re.escape(name[:-3]), HASH), html)
    return m.group(1) if m else None


def script_in_text(text, name):
    """True when text (a stack trace, a URL) names the content-hash file of src/static/js/<name>."""
    return re.search(r"/assets/js/%s\.%s\.js" % (re.escape(name[:-3]), HASH), text) is not None


def is_script_path(path, name):
    """True when a request path is the content-hash name of src/static/js/<name>."""
    return re.fullmatch(r"/assets/js/%s\.%s\.js" % (re.escape(name[:-3]), HASH), path) is not None


def sheet_hrefs(html):
    return SHEET_HREF.findall(html)


def bundle_text(href, public=None):
    """The bundle's text: from the build's shared asset map (pages rendered in this process), else from
    the built folder `public`."""
    rel = href[len("/assets/"):]
    kk_assets = sys.modules.get("kk.assets")   # loaded only when this process rendered pages
    if kk_assets is not None:
        amap = kk_assets.asset_map(SITE / "src" / "static")
        if rel in amap.files:
            return amap.files[rel].decode("utf-8")
    p = Path(public or SITE / "public") / "assets" / rel
    return p.read_text(encoding="utf-8")


def sheet_parts(html, public=None):
    """The src/static/css files the page's one style sheet is made of, in order ([] when none)."""
    hrefs = sheet_hrefs(html)
    if len(hrefs) != 1:
        return []
    m = PARTS.match(bundle_text(hrefs[0], public))
    return m.group(1).split(" + ") if m else []


def built_script(public, name):
    """Path of the one built file of src/static/js/<name> (or kk-data.js) in `public`; fails loudly when
    there is not exactly one."""
    found = sorted((Path(public) / "assets" / "js").glob(f"{name[:-3]}.*.js"))
    found = [p for p in found if re.fullmatch(r"%s\.%s\.js" % (re.escape(name[:-3]), HASH), p.name)]
    if len(found) != 1:
        raise AssertionError(f"expected one built {name} in {public}/assets/js, found {[p.name for p in found]} "
                             "(rebuild site/public)")
    return found[0]
