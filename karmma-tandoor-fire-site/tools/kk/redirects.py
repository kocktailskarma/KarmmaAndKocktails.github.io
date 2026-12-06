"""Redirect stub pages from src/data/redirects.json (W6, SCOPE F8, check 49).

Each row is {"from", "to", "stub", "note"}. For a row with stub true the build writes a small page at
the old folder URL: canonical to the new URL, an instant meta refresh, a visible link, noindex, and in
preview the preview banner. It works on any static host with no rewrites. A row with stub false
(an old file name such as a .pdf) gets no page: it is a host-level 301 rule only
(docs/OLD-DOMAIN-REDIRECTS.md; host rule files are phase 2, W8b).
A bad table fails the build with a plain message (ValueError).
"""
import json
import re
from pathlib import Path

from . import pages as pages_mod
from . import render

FOLDER_URL = re.compile(r"/(?:[a-z0-9-]+/)+")
OLD_PATH = re.compile(r"/(?:[A-Za-z0-9._-]+/)*[A-Za-z0-9._-]*")
FIELDS = {"from", "to", "stub", "note"}


def load(data_dir):
    """The validated rows ([] when redirects.json does not exist)."""
    p = Path(data_dir) / "redirects.json"
    if not p.is_file():
        return []
    try:
        doc = json.loads(p.read_text(encoding="utf-8-sig"))   # W7c: a UTF-8 BOM is accepted
    except ValueError as exc:
        raise ValueError(f"redirects.json: cannot read ({exc})")
    rows = doc.get("redirects") if isinstance(doc, dict) else None
    if not isinstance(rows, list):
        raise ValueError("redirects.json: needs a \"redirects\" list")
    seen = set()
    for i, r in enumerate(rows):
        where = f"redirects.json > redirects[{i}]"
        if not isinstance(r, dict):
            raise ValueError(f"{where}: must be a group of fields")
        extra = set(r) - FIELDS
        if extra:
            raise ValueError(f"{where}: unknown field(s) {', '.join(sorted(extra))}")
        if not isinstance(r.get("stub"), bool):
            raise ValueError(f"{where}: \"stub\" must be true or false")
        src, dst = r.get("from"), r.get("to")
        if not isinstance(src, str) or not OLD_PATH.fullmatch(src or "") or ".." in src:
            raise ValueError(f"{where}: \"from\" {src!r} must be a site path like /services/")
        if r["stub"] and not FOLDER_URL.fullmatch(src):
            raise ValueError(f"{where}: a stub page needs a folder URL like /services/ (found {src!r}); "
                             "use \"stub\": false for a file name")
        if not isinstance(dst, str) or (dst != "/" and not FOLDER_URL.fullmatch(dst)):
            raise ValueError(f"{where}: \"to\" {dst!r} must be a page of this site like /order/")
        if src == dst:
            raise ValueError(f"{where}: \"from\" and \"to\" are the same")
        if src in seen:
            raise ValueError(f"{where}: {src} is listed twice")
        seen.add(src)
    return rows


def write(out_dir, data_dir, mode, data=None, amap=None):
    """Write one stub page per stub row; returns the written output paths. The target must be a page
    of this build and the old URL must not be a built page. W7c: `amap` is the build's asset map (the
    stubs' style bundle is then written with the pages' assets)."""
    rows = load(data_dir)
    if not rows:
        return []
    if data is None:
        raise ValueError("redirects: the build passes the site data")
    templates = Path(data_dir).parent / "templates"
    env = render.make_env(templates, amap=amap)
    site = data["site"]
    dom = site["domain"].rstrip("/")
    written = []
    for r in rows:
        if not r["stub"]:
            continue
        target = Path(out_dir) / pages_mod.out_path(r["to"])
        if not target.is_file():
            raise ValueError(f"redirects.json: {r['from']} points to {r['to']}, which is not a page of this build")
        rel = pages_mod.out_path(r["from"])
        dest = Path(out_dir) / rel
        if dest.exists():
            raise ValueError(f"redirects.json: {r['from']} is a real page of this build; remove the redirect row")
        html = env.get_template("pages/redirect-stub.html").render(
            site=site, preview=mode == "preview", csp=render.csp(site),
            target=r["to"], canonical=dom + r["to"])
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(html, encoding="utf-8")
        written.append(rel)
    return written
