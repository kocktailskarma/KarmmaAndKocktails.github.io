#!/usr/bin/env python3
"""Static safety check for the Karmma & Kocktails site output (BUILD-PLAN W0, section 7).

Python standard library only: it must run in CI with no installs.

    python tools/check_static.py --mode preview|production --root <folder>
        [--data site/src/data] [--register project/placeholders.json]

Exit code 0 only if every rule passes. Every failure names file, line and rule.
Known issues from the register (preview mode only) are reported as KNOWN and do
not fail the run; in production mode they fail like any other problem.
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import re
import struct
import sys
from collections import Counter, defaultdict
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

HERE = Path(__file__).resolve().parent
DEFAULT_RULES = HERE / "forbidden.json"

TEXT_EXT = {".html", ".htm", ".css", ".js", ".xml", ".txt", ".json", ".webmanifest", ".svg"}
ALLOWED_EXT = {".html", ".css", ".js", ".webp", ".ico", ".svg", ".pdf", ".xml", ".txt", ".json", ".webmanifest"}
ALLOWED_NAMES = {"_headers", "_redirects", ".htaccess"}
ICON_PNG = {"favicon.png", "apple-touch-icon.png"}
PHOTO_EXT = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".gif", ".mov", ".mp4"}
INTAKE_MSG = "Photos must go through photo intake first (ask your developer)."

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param",
        "source", "track", "wbr"}
BLOCK = {"address", "article", "aside", "blockquote", "body", "button", "caption", "dd", "details",
         "div", "dl", "dt", "fieldset", "figcaption", "figure", "footer", "form", "h1", "h2", "h3",
         "h4", "h5", "h6", "head", "header", "hr", "html", "label", "legend", "li", "main", "nav",
         "noscript", "ol", "option", "p", "section", "select", "summary", "table", "tbody", "td",
         "textarea", "tfoot", "th", "thead", "title", "tr", "ul", "br"}
TEXT_ATTRS = {"alt", "title", "aria-label", "placeholder", "content", "value"}
URL_ATTRS = {"href", "src", "action", "poster", "formaction"}
SRCSET_ATTRS = {"srcset", "imagesrcset"}

SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.\-]*:")
TOAST_RE = re.compile(r"https?://[A-Za-z0-9.\-]*toasttab\.com[^\s\"'<>)\\,]*", re.I)
GIFT_CARD_PREFIX = "https://order.toasttab.com/egiftcards/"  # D1: the only other Toast links allowed
BRACKET_RE = re.compile(r"\[[A-Za-z][^\[\]<>]{1,160}\]")
ITEM_PRICE_RE = re.compile(r"\[\s*price", re.I)
SENTENCE_RE = re.compile(r"[^.!?]*(?:[.!?]+|$)")
CSS_URL_RE = re.compile(r"url\(\s*(['\"]?)([^)'\"]+)\1\s*\)", re.I)
SCRIPT_RE = re.compile(r"<script\b.*?(?:</script\s*>|\Z)", re.I | re.S)

# G2 (client confirmed in writing, CLIENT-ANSWERS.md third message row 4): the only text with the word that
# may pass the forbidden-text rule. Exact, case-sensitive markup, on this one page, never inside a script.
GLUTEN_FREE_PAGE = "/menu/dallas/"
GLUTEN_FREE_TAG = '<span class="mi__tag">Gluten-free</span>'
GLUTEN_FREE_LEGEND = ">Gluten-free: the dishes marked gluten-free on our Dallas menu.<"
# W7c: words refused in every output file on top of forbidden.json (the G2 tag and legend above are taken out
# first on /menu/dallas/ only). Substring match, any case: "gluten" covers gluten-friendly, low-gluten, ...
OUTPUT_EXTRA_TERMS = ("gluten", "celiac", "coeliac")
# W7c: diet claims in structured data (schema.org suitableForDiet and the RestrictedDiet values), any output file
DIET_MARKUP_RE = re.compile(r"suitablefordiet|(?<![a-z0-9])(?:diabetic|glutenfree|halal|hindu|kosher|lowcalorie|"
                            r"lowfat|lowlactose|lowsalt|vegan|vegetarian)diet(?![a-z0-9])", re.I)
# W7c (W3a follow-up): layout modifier classes kk/marks.py writes next to a kind (Marks.block() adds
# kk-mark--block). A modifier is not a kind: a mark still needs one allowed kind class.
MARK_MODIFIERS = ("block",)
# W7c (W3d follow-up): the alcohol to-go wording in any case, with any spaces and "to-go" / "to go"
ALCOHOL_TO_GO_RE = re.compile(r"alcohol\s+to[\s\-‐‑]*go\b", re.I)


# --------------------------------------------------------------------------- results

class Report:
    def __init__(self):
        self.failures = []   # (rule, file, line, message)
        self.notes = []
        self._seen = set()

    def fail(self, rule, file, line, message, col=None):
        """Record a failure. Identical failures are reported once, unless `col` (the
        position on the line) tells repeated occurrences on the same line apart."""
        key = (rule, file, line, message)
        seen_key = key if col is None else key + (col,)
        if seen_key in self._seen:
            return
        self._seen.add(seen_key)
        self.failures.append(key)

    def note(self, message):
        if message not in self.notes:
            self.notes.append(message)


def known_issue_matches(issue, rule, file, message="", line=None):
    """A known issue {rule, page[, match][, lines][, max]} waives a failure when the rule
    equals it (or is a sub-rule `rule:detail`), the page equals the file, '*' or a glob of
    it, (when given) the failure message contains the `match` text, and (when `lines` is
    given, a map {file: [line, ...]}) the failure is on one of today's listed lines.
    split_known also applies the budgets: each listed line waives one failure (list a line
    twice to waive two on it) and `max` caps the total the issue may waive."""
    krule = str(issue.get("rule", ""))
    if not krule or not (rule == krule or rule.startswith(krule + ":")):
        return False
    if issue.get("match") and str(issue["match"]) not in message:
        return False
    lines = issue.get("lines")
    if isinstance(lines, dict):
        if line is None or line not in [int(x) for x in lines.get(file, [])]:
            return False
    page = str(issue.get("page", "*"))
    return page == "*" or page == file or fnmatch.fnmatch(file, page)


def split_known(failures, known_issues):
    """Return (real_failures, waived[(failure, issue)], unused_issues). A known issue with
    `max` waives at most that many failures; any more of the same kind are real failures,
    so a new copy of today's problem (even on an already waived line) still fails."""
    real, waived, uses, line_uses = [], [], {}, Counter()
    for f in failures:
        hit = None
        for i, issue in enumerate(known_issues):
            cap = issue.get("max")
            if cap is not None and uses.get(i, 0) >= int(cap):
                continue
            if not known_issue_matches(issue, f[0], f[1], f[3], f[2]):
                continue
            lines = issue.get("lines")
            if isinstance(lines, dict):
                # each listed line waives one failure; list a line twice to waive two on it
                budget = [int(x) for x in lines.get(f[1], [])].count(f[2])
                if line_uses[(i, f[1], f[2])] >= budget:
                    continue
                line_uses[(i, f[1], f[2])] += 1
            hit = i
            break
        if hit is None:
            real.append(f)
        else:
            uses[hit] = uses.get(hit, 0) + 1
            waived.append((f, known_issues[hit]))
    unused = [k for i, k in enumerate(known_issues) if i not in uses]
    return real, waived, unused


# --------------------------------------------------------------------------- helpers

def load_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def read_text(path):
    return Path(path).read_text(encoding="utf-8", errors="replace")


def rel(path, root):
    return Path(path).resolve().relative_to(Path(root).resolve()).as_posix()


def page_url(relpath):
    """Output file path to the URL a guest sees: dallas/index.html -> /dallas/,
    dallas.html -> /dallas/ (flat design pages are treated like folder pages)."""
    if relpath == "index.html":
        return "/"
    if relpath.endswith("/index.html"):
        return "/" + relpath[: -len("index.html")]
    if relpath.endswith(".html"):
        return "/" + relpath[: -len(".html")] + "/"
    return "/" + relpath


def line_of(text, needle, start=0):
    i = text.find(needle, start)
    if i < 0:
        i = text.lower().find(needle.lower(), start)
    return text.count("\n", 0, i) + 1 if i >= 0 else 1


def sentences(text):
    return [s.strip() for s in SENTENCE_RE.findall(text) if s.strip()]


def js_strings(source):
    """Yield (line, value) for every string literal in JavaScript, skipping comments."""
    i, n, line = 0, len(source), 1
    while i < n:
        c = source[i]
        if c == "\n":
            line += 1
            i += 1
        elif source.startswith("//", i):
            j = source.find("\n", i)
            i = n if j < 0 else j
        elif source.startswith("/*", i):
            j = source.find("*/", i + 2)
            j = n if j < 0 else j + 2
            line += source.count("\n", i, j)
            i = j
        elif c in "'\"`":
            start_line, j, buf = line, i + 1, []
            while j < n and source[j] != c:
                if source[j] == "\\" and j + 1 < n:
                    buf.append(source[j + 1])
                    j += 2
                    continue
                if source[j] == "\n":
                    line += 1
                    if c != "`":
                        break
                buf.append(source[j])
                j += 1
            yield start_line, "".join(buf)
            i = j + 1
        else:
            i += 1


def json_strings(obj, path=""):
    """Yield (path, key, value) for every key and string value in a JSON document."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            p = f"{path}.{k}" if path else str(k)
            yield p, k, None
            yield from json_strings(v, p)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from json_strings(v, f"{path}[{i}]")
    elif isinstance(obj, str):
        yield path, None, obj


# --------------------------------------------------------------------------- HTML model

class PageParser(HTMLParser):
    def __init__(self, rules):
        super().__init__(convert_charrefs=True)
        self.item_classes = set(rules.get("menu_item_classes", []))
        self.item_attrs = set(rules.get("menu_item_attributes", []))
        self.stack = []
        self.elements = []   # dicts: tag, attrs, line, loc, in_item, classes
        self.blocks = []     # dicts: text, line, in_item, mark_kinds, loc
        self.attr_texts = [] # (line, text)
        self.scripts = []    # (line, type, text)
        self._buf, self._buf_line, self._buf_ctx = [], None, None
        self._script = None

    # context of the current position
    def _ctx(self):
        in_item = any(e["is_item"] for e in self.stack)
        kinds = tuple(k for e in self.stack for k in e["mark_kinds"])
        in_mark = any(e["is_mark"] for e in self.stack)
        loc = next((e["attrs"]["data-loc"] for e in reversed(self.stack) if e["attrs"].get("data-loc")), None)
        return in_item, kinds, in_mark, loc

    def _flush(self):
        text = re.sub(r"\s+", " ", "".join(self._buf)).strip()
        if text:
            in_item, kinds, in_mark, loc = self._buf_ctx
            self.blocks.append({"text": text, "line": self._buf_line, "in_item": in_item,
                                "mark_kinds": kinds, "in_mark": in_mark, "loc": loc})
        self._buf, self._buf_line, self._buf_ctx = [], None, None

    def handle_starttag(self, tag, attrs):
        line = self.getpos()[0]
        a = {k: (v if v is not None else "") for k, v in attrs}
        classes = a.get("class", "").split()
        is_item = bool(self.item_classes.intersection(classes)) or any(k in a for k in self.item_attrs)
        if tag == "li" and self.stack and "items" in self.stack[-1]["classes"]:
            is_item = True
        mods = [c[len("kk-mark--"):] for c in classes if c.startswith("kk-mark--")]
        mark_kinds = [k for k in mods if k not in MARK_MODIFIERS]   # W7c: kk-mark--block is a modifier
        is_mark = "kk-mark" in classes or bool(mods)
        if tag in BLOCK or is_item or is_mark:
            self._flush()
        parent_loc = self._ctx()[3]
        el = {"tag": tag, "attrs": a, "line": line, "classes": classes, "is_item": is_item,
              "mark_kinds": mark_kinds, "is_mark": is_mark,
              "loc": a.get("data-loc") or parent_loc,
              "in_item": is_item or any(e["is_item"] for e in self.stack)}
        self.elements.append(el)
        for k, v in a.items():
            if k in TEXT_ATTRS and v and not (tag == "meta" and a.get("name") in ("viewport", "robots", "theme-color")):
                self.attr_texts.append((line, v))
        if tag in ("script", "style"):
            self._script = {"line": line, "type": a.get("type", "") if tag == "script" else "css", "buf": []}
        if tag not in VOID:
            self.stack.append(el)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID and self.stack and self.stack[-1]["tag"] == tag:
            self.stack.pop()

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._script is not None:
            self.scripts.append((self._script["line"], self._script["type"], "".join(self._script["buf"])))
            self._script = None
        if not any(e["tag"] == tag for e in self.stack):
            return
        while self.stack:
            el = self.stack.pop()
            if el["is_item"] or el["is_mark"] or el["tag"] in BLOCK:
                self._flush()
            if el["tag"] == tag:
                break
        if tag in BLOCK:
            self._flush()

    def handle_data(self, data):
        if self._script is not None:
            self._script["buf"].append(data)
            return
        if not data.strip() and not self._buf:
            return
        if self._buf_line is None:
            self._buf_line = self.getpos()[0]
            self._buf_ctx = self._ctx()
        self._buf.append(data)

    def close(self):
        super().close()
        self._flush()


def parse_html(text, rules):
    p = PageParser(rules)
    p.feed(text)
    p.close()
    return p


# --------------------------------------------------------------------------- checker

class Checker:
    def __init__(self, mode, root, data=None, register=None, rules_path=DEFAULT_RULES):
        self.mode = mode
        self.root = Path(root).resolve()
        self.data = Path(data).resolve() if data else None
        self.register_path = Path(register).resolve() if register else None
        self.rules = load_json(rules_path)
        self.r = Report()
        self.register = None
        self.pages = {}       # rel -> PageParser
        self.texts = {}       # rel -> str
        self.files = []       # rel paths
        self.data_docs = {}   # name -> parsed json
        self.data_texts = {}

    # ---------------------------------------------------------------- loading
    def load(self):
        if not self.root.is_dir():
            self.r.fail("root:missing", str(self.root), 0, "Output folder does not exist.")
            return False
        for p in sorted(self.root.rglob("*")):
            if p.is_file() and "__pycache__" not in p.parts:
                rp = rel(p, self.root)
                self.files.append(rp)
                if p.suffix.lower() in TEXT_EXT or p.name in ALLOWED_NAMES:
                    self.texts[rp] = read_text(p)
        for rp, text in self.texts.items():
            if rp.lower().endswith((".html", ".htm")):
                self.pages[rp] = parse_html(text, self.rules)
        if self.data is not None:
            if self.data.is_dir():
                for p in sorted(self.data.rglob("*.json")):
                    name = "data/" + rel(p, self.data)
                    txt = read_text(p)
                    if txt.startswith("﻿"):   # W7c: a UTF-8 BOM is accepted, as in kk/data.py
                        txt = txt[1:]
                    self.data_texts[name] = txt
                    try:
                        self.data_docs[name] = json.loads(txt)
                    except ValueError as exc:
                        self.r.fail("data:json", name, getattr(exc, "lineno", 1), f"Not valid JSON: {exc}")
            else:
                self.r.note(f"Data folder {self.data} does not exist yet: data rules skipped.")
                self.data = None
        if self.register_path is not None:
            try:
                self.register = load_json(self.register_path)
            except (OSError, ValueError) as exc:
                self.r.fail("register:read", str(self.register_path), 1, f"Cannot read register: {exc}")
                self.register = None
            else:
                self.check_register_shape()
        return True

    def data_doc(self, filename):
        return self.data_docs.get("data/" + filename)

    # ---------------------------------------------------------------- rule 1 forbidden text
    @staticmethod
    def _script_lines(text):
        """Line numbers that touch a <script> element (JSON-LD and scripts never get the G2 allowance)."""
        lines = set()
        for m in SCRIPT_RE.finditer(text):
            first = text.count("\n", 0, m.start()) + 1
            lines.update(range(first, first + m.group(0).count("\n") + 1))
        return lines

    def check_forbidden(self):
        terms = self.rules["terms"]
        directive = self.rules["csp_directive"].lower()
        allowed_csp = set(self.rules["csp_allowed_files"])
        sources = [(rp, t, True) for rp, t in self.texts.items()]
        sources += [(n, t, False) for n, t in self.data_texts.items()]
        for name, text, is_output in sources:
            # G2: on /menu/dallas/ only, outside scripts, the exact tag markup and the legend (once) are
            # taken out before the word rules run; any other wording, page or file still fails.
            allow = is_output and name.lower().endswith((".html", ".htm")) and page_url(name) == GLUTEN_FREE_PAGE
            skip = self._script_lines(text) if allow else set()
            legend_left = 1
            for ln, line in enumerate(text.splitlines(), 1):
                if allow and ln not in skip:
                    if legend_left and GLUTEN_FREE_LEGEND in line:
                        line = line.replace(GLUTEN_FREE_LEGEND, "><", 1)
                        legend_left = 0
                    line = line.replace(GLUTEN_FREE_TAG, "")
                low = line.lower()
                for term in terms:
                    if term.get("output_only") and not is_output:
                        continue
                    t = term["text"].lower()
                    if term.get("whole_word"):
                        hit = re.search(r"(?<![a-z0-9])" + re.escape(t) + r"(?![a-z0-9])", low)
                    else:
                        hit = t in low
                    if hit:
                        self.r.fail(f"forbidden:{t.replace(' ', '-')}", name, ln,
                                    f"Forbidden text \"{term['text']}\".")
                if is_output:
                    # W7c: the bare words, in every output file (only the G2 tag and legend on /menu/dallas/,
                    # taken out above, may carry "gluten"); and diet claims in structured data
                    for t in OUTPUT_EXTRA_TERMS:
                        if t in low:
                            self.r.fail(f"forbidden:{t}", name, ln,
                                        f"Forbidden text \"{t}\" (only the exact gluten-free tag and legend on "
                                        f"{GLUTEN_FREE_PAGE} may use the word).")
                    m = DIET_MARKUP_RE.search(line)
                    if m:
                        self.r.fail("forbidden:diet-markup", name, ln,
                                    f"Diet claim \"{m.group(0)}\" in the output: no suitableForDiet or "
                                    "...Diet markup in structured data (the menu tag is plain text only).")
                if is_output and directive in low and Path(name).name not in allowed_csp:
                    self.r.fail("forbidden:upgrade-insecure-requests", name, ln,
                                "\"upgrade-insecure-requests\" is only allowed in host header files (_headers, .htaccess).")

    def gluten_free_expected(self):
        """Visible dishes with gluten_free: true in data/menu-dallas.json (None without --data or the file)."""
        doc = self.data_doc("menu-dallas.json") if self.data is not None else None
        if not isinstance(doc, dict):
            return None
        n = 0
        for cat in doc.get("categories") or []:
            for it in (cat.get("items") or []) if isinstance(cat, dict) else []:
                if isinstance(it, dict) and it.get("gluten_free") is True and not it.get("hidden"):
                    n += 1
        return n

    def check_gluten_free_count(self):
        """W7c (G2 follow-up): on /menu/dallas/, outside scripts, the exact tag appears once per tagged dish of the
        data (31 today) and the legend exactly once whenever a tag or the legend is shown. A page with neither
        makes no claim and passes (the forbidden-text rule covers every other page)."""
        for rp, text in self.texts.items():
            if not (rp.lower().endswith((".html", ".htm")) and page_url(rp) == GLUTEN_FREE_PAGE):
                continue
            skip = self._script_lines(text)
            tags = legends = 0
            first = None
            for ln, line in enumerate(text.splitlines(), 1):
                if ln in skip:
                    continue
                n_tag, n_leg = line.count(GLUTEN_FREE_TAG), line.count(GLUTEN_FREE_LEGEND)
                if (n_tag or n_leg) and first is None:
                    first = ln
                tags += n_tag
                legends += n_leg
            if not tags and not legends:
                continue
            want = self.gluten_free_expected()
            if want is None:
                self.r.note(f"{rp}: {tags} gluten-free tag(s); count not compared (needs --data with menu-dallas.json).")
            elif tags != want:
                self.r.fail("gluten:count", rp, first or 1,
                            f"{tags} gluten-free tags on {GLUTEN_FREE_PAGE}; the data marks {want} dishes "
                            "(menu-dallas.json, gluten_free: true, not hidden). Every tag must match a dish the "
                            "client confirmed.")
            if legends != 1:
                self.r.fail("gluten:legend", rp, first or 1,
                            f"The gluten-free legend appears {legends} times on {GLUTEN_FREE_PAGE}; it must appear "
                            "exactly once when the page shows the tag.")
            elif not tags:
                self.r.fail("gluten:legend", rp, first or 1,
                            f"The gluten-free legend is on {GLUTEN_FREE_PAGE} but no dish carries the tag.")

    # ---------------------------------------------------------------- rule 2 hookah
    def _hookah_outside_line(self, line_text):
        """[(position, snippet)] for every "hookah" that is not part of the exact line.
        Each occurrence is reported on its own, so a waiver for one of them never hides
        a new one on the same (possibly very long, minified) line."""
        line = self.rules["hookah_line"]
        stripped = line_text.replace(line, "\x00")
        out = []
        for m in re.finditer("hookah", stripped, re.IGNORECASE):
            i = m.start()
            snippet = re.sub(r"<[^>]*>?", " ", stripped[max(0, i - 40): i + 40]).replace("\x00", " ")
            out.append((i, re.sub(r"\s+", " ", snippet).strip() or "hookah"))
        return out

    def check_hookah(self):
        dallas_pages = tuple(self.rules["hookah_pages"])
        for rp, text in self.texts.items():
            is_page = rp in self.pages
            for ln, line in enumerate(text.splitlines(), 1):
                if "hookah" not in line.lower():
                    continue
                outside = self._hookah_outside_line(line)
                for col, snippet in outside:
                    self.r.fail("hookah:text", rp, ln,
                                f"\"hookah\" outside the exact approved hookah line: \"...{snippet}...\"", col)
                if not outside and is_page and not page_url(rp).startswith(dallas_pages):
                    self.r.fail("hookah:page", rp, ln,
                                f"Hookah line on {page_url(rp)}; allowed only on Dallas pages {', '.join(dallas_pages)}.")
        for rp, page in self.pages.items():
            for el in page.elements:
                for k, v in el["attrs"].items():
                    if (k in ("id", "href") or k.startswith("data-")) and "hookah" in v.lower():
                        self.r.fail("hookah:attr", rp, el["line"],
                                    f"<{el['tag']} {k}=\"{v}\"> contains \"hookah\".")
        for name, doc in self.data_docs.items():
            for path, key, val in json_strings(doc):
                outside = self._hookah_outside_line(val) if val is not None else []
                for col, snippet in outside:
                    self.r.fail("hookah:text", name, line_of(self.data_texts[name], val[:40]),
                                f"{path}: \"hookah\" outside the exact approved hookah line: \"...{snippet}...\"",
                                (path, col))

    # ---------------------------------------------------------------- rule 3 alcohol
    def _alcohol_texts(self):
        """Yield (file, line, text, where). `where` is None outside pages, else
        {"loc": location of the text or None, "marked": inside a kk-mark--placeholder}."""
        locs = self._location_keys()
        for rp, page in self.pages.items():
            page_loc = self._page_location(rp, locs)
            for b in page.blocks:
                loc = b["loc"] if b["loc"] in locs else page_loc
                yield rp, b["line"], b["text"], {"loc": loc, "marked": "placeholder" in b["mark_kinds"]}
            for ln, t in page.attr_texts:
                yield rp, ln, t, {"loc": page_loc, "marked": False}
            for ln, typ, body in page.scripts:
                if typ in ("", "text/javascript", "module", "application/javascript"):
                    for sl, s in js_strings(body):
                        yield rp, ln + sl - 1, s, {"loc": page_loc, "marked": False}
                elif "json" in typ:
                    try:
                        for _, _, s in json_strings(json.loads(body)):
                            if s:
                                yield rp, ln, s, {"loc": page_loc, "marked": False}
                    except ValueError:
                        pass
        for rp, text in self.texts.items():
            if rp.endswith(".js"):
                for ln, s in js_strings(text):
                    yield rp, ln, s, None
            elif rp.endswith((".json", ".webmanifest")):
                try:
                    for _, _, s in json_strings(json.loads(text)):
                        if s:
                            yield rp, line_of(text, s[:40]), s, None
                except ValueError:
                    pass
        for name, doc in self.data_docs.items():
            for _, _, s in json_strings(doc):
                if s:
                    yield name, line_of(self.data_texts[name], s[:40]), s, None

    def _location_keys(self):
        doc = self.data_doc("locations.json") if self.data is not None else None
        if not isinstance(doc, dict):
            return set()
        return {k for k, v in doc.items() if isinstance(v, dict) and not str(k).startswith("_")}

    def alcohol_unconfirmed(self):
        """Locations whose alcohol to go is not confirmed (locations.json
        <loc>.alcohol_to_go_confirmed is not true; a missing flag counts as false). Empty
        without --data: the per-location rule then cannot run."""
        doc = self.data_doc("locations.json") if self.data is not None else None
        return {k for k in self._location_keys() if doc[k].get("alcohol_to_go_confirmed") is not True}

    @staticmethod
    def _page_location(rp, locs):
        """'dallas/index.html' or 'menu/dallas/index.html' -> 'dallas' (when it is a location key)."""
        parts = page_url(rp).strip("/").split("/")
        if parts and parts[0] in locs:
            return parts[0]
        if len(parts) > 1 and parts[0] == "menu" and parts[1] in locs:
            return parts[1]
        return None

    def check_alcohol(self):
        exact = self.rules["alcohol_to_go_line"]
        variants = defaultdict(list)
        unconfirmed = self.alcohol_unconfirmed()
        # W7c: on a page with no known location the line is allowed only when at least one location confirmed it
        none_confirmed = bool(unconfirmed) and unconfirmed == self._location_keys()
        for name, ln, text, where in self._alcohol_texts():
            low = text.lower()
            if "alcohol" not in low:
                continue
            for s in sentences(text):
                sl = s.lower()
                if ALCOHOL_TO_GO_RE.search(s):     # W7c: any case, extra spaces, "to-go"
                    variants[s].append((name, ln))
                    if s != exact:
                        self.r.fail("alcohol:exact", name, ln,
                                    f"Alcohol to-go text must be exactly \"{exact}\"; found \"{s}\".")
                    # W3d: no preview placeholder any more, so a marked line fails too (both modes).
                    if where is not None and where["loc"] in unconfirmed:
                        if self.mode == "production" or where["marked"]:
                            # W7c: plain message (the old one said "no page shows it", which the page contradicts)
                            self.r.fail("alcohol:location", name, ln,
                                        f"Alcohol to-go text on a {where['loc']} page while locations.json "
                                        f"{where['loc']}.alcohol_to_go_confirmed is false: remove it. "
                                        + ("A preview mark does not allow it either." if where["marked"] else
                                           "It may be shown only after the client confirms alcohol to go."))
                        else:
                            self.r.fail("alcohol:unmarked", name, ln,
                                        f"Alcohol to-go text on a {where['loc']} page outside a kk-mark--placeholder "
                                        f"while locations.json {where['loc']}.alcohol_to_go_confirmed is false.")
                    elif where is not None and where["loc"] is None and none_confirmed:
                        self.r.fail("alcohol:location", name, ln,
                                    "Alcohol to-go text on a page of no single location while no location has "
                                    "alcohol_to_go_confirmed true in locations.json: remove it.")
                if "alcohol" in sl and "deliver" in sl:
                    self.r.fail("alcohol:deliver", name, ln,
                                f"A sentence mentions alcohol and delivery: \"{s[:140]}\".")
        if len(variants) > 1:
            where = "; ".join(f"\"{v[:60]}\" ({w[0][0]}:{w[0][1]})" for v, w in variants.items())
            first = next(iter(variants.values()))[0]
            self.r.fail("alcohol:variants", first[0], first[1],
                        f"{len(variants)} different alcohol to-go texts (at most 1 allowed): {where}")

    # ---------------------------------------------------------------- rules 4, 6, 7 links, alt
    def _urls(self, page):
        for el in page.elements:
            for k, v in el["attrs"].items():
                if k in URL_ATTRS:
                    if k == "href" and el["tag"] in ("base",):
                        continue
                    yield el, k, v.strip()
                elif k in SRCSET_ATTRS:
                    for part in v.split(","):
                        u = part.strip().split(" ")[0]
                        if u:
                            yield el, k, u

    def _resolve(self, base_rel, url):
        parts = urlsplit(url)
        path = unquote(parts.path)
        if not path:
            return True
        if path.startswith("/"):
            target = self.root / path.lstrip("/")
        else:
            target = (self.root / base_rel).parent / path
        try:
            target = target.resolve()
            target.relative_to(self.root)
        except (ValueError, OSError):
            return False
        if target.is_dir() or path.endswith("/"):
            return (target / "index.html").is_file()
        return target.is_file()

    def check_links(self):
        schemes = tuple(self.rules["link_schemes"])
        for rp, page in self.pages.items():
            for el, attr, url in self._urls(page):
                low = url.lower()
                if url.startswith("//"):
                    self.r.fail("links:scheme", rp, el["line"], f"{attr}=\"{url}\": protocol-relative link (use https: or a site-relative path).")
                    continue
                if SCHEME_RE.match(url):
                    if not low.startswith(schemes):
                        self.r.fail("links:scheme", rp, el["line"],
                                    f"{attr}=\"{url[:80]}\": scheme not allowed (only site-relative, https:, tel:, mailto:).")
                    continue
                if url.startswith("#") or url == "" or url.startswith("?"):
                    continue
                if not self._resolve(rp, url):
                    self.r.fail("links:missing", rp, el["line"], f"{attr}=\"{url}\" does not resolve to a file in the output.")
            for el in page.elements:
                if el["tag"] == "img" and "alt" not in el["attrs"]:
                    self.r.fail("img:alt", rp, el["line"], f"<img src=\"{el['attrs'].get('src', '')}\"> has no alt attribute.")
        for rp, text in self.texts.items():
            if not rp.endswith(".css"):
                continue
            # inline data: URIs (often SVG with their own url(#id) inside) are not files
            scan = re.sub(r"url\(\s*\"data:[^\"]*\"\s*\)|url\(\s*'data:[^']*'\s*\)|url\(\s*data:[^)]*\)",
                          lambda m: "\n" * m.group(0).count("\n"), text, flags=re.I)
            for m in CSS_URL_RE.finditer(scan):
                url = m.group(2).strip()
                if url.startswith(("data:", "#")) or SCHEME_RE.match(url) or url.startswith("//"):
                    if not url.startswith("data:") and not url.startswith("#") and not url.lower().startswith("https:"):
                        self.r.fail("links:scheme", rp, line_of(text, url), f"url({url[:80]}): scheme not allowed.")
                    continue
                if not self._resolve(rp, url):
                    self.r.fail("links:missing", rp, line_of(text, url), f"url({url}) does not resolve to a file in the output.")

    # ---------------------------------------------------------------- rule 5 Toast
    def allowed_toast(self):
        """{location: url} from src/data/locations.json when it exists, else forbidden.json."""
        doc = self.data_doc("locations.json") if self.data else None
        found = {}
        if doc is not None:
            def walk(o, parent=None):
                if isinstance(o, dict):
                    if isinstance(o.get("order_url"), str):
                        found[str(o.get("key") or o.get("id") or parent)] = o["order_url"]
                    for k, v in o.items():
                        walk(v, k)
                elif isinstance(o, list):
                    for v in o:
                        walk(v, parent)
            walk(doc)
            found = {k: v for k, v in found.items() if "toasttab.com" in v}
        return found or dict(self.rules["toast_urls"])

    def allowed_gift_cards(self):
        """{location: url} for each location's non-empty links.gift_card in src/data/locations.json that
        starts with GIFT_CARD_PREFIX and has no '?' (D1, answer 6c). Nothing without --data."""
        doc = self.data_doc("locations.json") if self.data else None
        out = {}
        if isinstance(doc, dict):
            for key, loc in doc.items():
                links = loc.get("links") if isinstance(loc, dict) else None
                url = links.get("gift_card") if isinstance(links, dict) else None
                if isinstance(url, str) and url.startswith(GIFT_CARD_PREFIX) and "?" not in url \
                        and len(url) > len(GIFT_CARD_PREFIX):
                    out[str(key)] = url
        return out

    def check_toast(self):
        gifts = set(self.allowed_gift_cards().values())
        allowed = set(self.allowed_toast().values()) | gifts
        seen = set()
        for rp, text in self.texts.items():
            for ln, line in enumerate(text.splitlines(), 1):
                for m in TOAST_RE.finditer(line):
                    url = m.group(0).replace("&amp;", "&").rstrip(".;")
                    seen.add(url)
                    if "?" in url:
                        self.r.fail("toast:query", rp, ln, f"Toast link with a parameter: {url}", m.start())
                    elif url not in allowed:
                        self.r.fail("toast:unknown", rp, ln, f"Toast link is not one of the allowed links: {url}", m.start())
        # order links (forbidden.json) plus one per distinct gift card link set in the data
        want = int(self.rules.get("toast_order_link_count", 2)) + len(gifts)
        if len(seen) != want:
            self.r.fail("toast:count", "(output)", 0,
                        f"{len(seen)} distinct Toast links in the output; expected exactly {want} ({', '.join(sorted(seen)) or 'none'}).")

    # ---------------------------------------------------------------- rule 8 marks and placeholders
    def _marks(self):
        allowed = set(self.rules["mark_kinds"])
        price_menu = Counter()
        hours = Counter()
        kinds = Counter()
        for rp, page in self.pages.items():
            for el in page.elements:
                if not el["is_mark"]:
                    continue
                if "kk-mark" not in el["classes"]:
                    self.r.fail("marks:no-base", rp, el["line"], f"{' '.join(el['classes'])}: kind class without kk-mark.")
                if not el["mark_kinds"]:
                    self.r.fail("marks:no-kind", rp, el["line"], "kk-mark without a kind class.")
                for k in el["mark_kinds"]:
                    kinds[k] += 1
                    if k not in allowed:
                        self.r.fail("marks:unknown-kind", rp, el["line"],
                                    f"kk-mark--{k} is not an allowed kind ({', '.join('kk-mark--' + a for a in sorted(allowed))}).")
                    if k.startswith("price") and el["in_item"]:
                        self.r.fail("marks:item-price", rp, el["line"], f"Price mark kk-mark--{k} inside a menu item (no per-item price marks).")
                    if k == "price-menu":
                        price_menu[el["loc"] or "(no data-loc)"] += 1
                    if k == "hours":
                        hours[(el["loc"] or "(no data-loc)", rp)] += 1
            for b in page.blocks:
                if b["in_item"] and ITEM_PRICE_RE.search(b["text"]):
                    self.r.fail("marks:item-price", rp, b["line"], f"Price placeholder inside a menu item: \"{b['text'][:100]}\".")
        official = self.rules.get("menu_level_mark_text", "")
        for rp, text in self.texts.items():
            if rp.endswith(".js"):
                for ln, s in js_strings(text):
                    for m in ITEM_PRICE_RE.finditer(s):
                        if official and s[m.start():].startswith(official):
                            continue
                        self.r.fail("marks:item-price", rp, ln, f"Price placeholder in menu data: \"{s[:100]}\".")
                        break
        return price_menu, hours, kinds

    def _text_placeholders(self):
        """(page, line, text) for bracket placeholders in visible text, excluding the
        fixed texts of price, hours and email marks (those are counted by kind)."""
        for rp, page in self.pages.items():
            for b in page.blocks:
                if b["in_mark"] and any(k in ("price-menu", "hours", "email") for k in b["mark_kinds"]):
                    continue
                for m in BRACKET_RE.finditer(b["text"]):
                    yield rp, b["line"], m.group(0)

    def data_counts(self):
        """Unconfirmed visible items per location and hours confirmation from --data."""
        items, hours = {}, {}
        for name, doc in self.data_docs.items():
            fname = name.split("/")[-1]
            m = re.match(r"menu-([a-z0-9_-]+)\.json$", fname)
            if m:
                count = 0

                def walk(o, hidden=False):
                    nonlocal count
                    if isinstance(o, dict):
                        h = hidden or bool(o.get("hidden"))
                        if "confirmed" in o and ("price" in o or "variants" in o):
                            if not h and o.get("confirmed") is not True:
                                count += 1
                        for v in o.values():
                            walk(v, h)
                    elif isinstance(o, list):
                        for v in o:
                            walk(v, hidden)
                walk(doc)
                items[m.group(1)] = count
        doc = self.data_doc("hours.json")
        if isinstance(doc, dict):
            src = doc.get("locations", doc) if isinstance(doc.get("locations"), dict) else doc
            for loc, v in src.items():
                if isinstance(v, dict) and "confirmed" in v:
                    hours[loc] = v.get("confirmed") is True
        return items, hours

    def check_register_shape(self):
        reg, name = self.register, self.register_path.name
        if not isinstance(reg, dict):
            self.r.fail("register:shape", name, 1, "Register must be a JSON object.")
            self.register = None
            return
        if "conflicts" in reg:
            self.r.fail("register:shape", name, 1, "Register must not have a \"conflicts\" key (OI-7 closed).")
        for loc, v in (reg.get("price_marks") or {}).items():
            if not isinstance(v, dict) or set(v) - {"menu_level", "unconfirmed_items"}:
                self.r.fail("register:shape", name, 1,
                            f"price_marks.{loc} may only hold menu_level and unconfirmed_items (no per-item price marks).")
            elif v.get("menu_level") not in (0, 1) or not isinstance(v.get("unconfirmed_items"), int):
                self.r.fail("register:shape", name, 1, f"price_marks.{loc}: menu_level must be 0 or 1 and unconfirmed_items a number.")
            elif (v["unconfirmed_items"] > 0) != (v["menu_level"] == 1):
                self.r.fail("register:shape", name, 1,
                            f"price_marks.{loc}: menu_level must be 1 while unconfirmed_items > 0 and 0 otherwise.")

    def check_marks(self):
        price_menu, hours, kinds = self._marks()
        reg = self.register
        items, hours_ok = self.data_counts() if self.data is not None else ({}, {})
        regname = self.register_path.name if self.register_path else "register"
        # data must never hold conflict keys
        for name, doc in self.data_docs.items():
            for path, key, _ in json_strings(doc):
                if key in ("conflict", "conflict_note"):
                    self.r.fail("data:conflict", name, line_of(self.data_texts[name], f'"{key}"'),
                                f"{path}: key \"{key}\" is not allowed (OI-7 closed).")
        # register against data
        if reg is not None and self.data is not None:
            pm = reg.get("price_marks") or {}
            for loc, n in items.items():
                entry = pm.get(loc)
                if entry is None:
                    self.r.fail("marks:register-data", regname, 1, f"price_marks.{loc} missing; data has {n} unconfirmed visible items.")
                elif entry.get("unconfirmed_items") != n:
                    self.r.fail("marks:register-data", regname, 1,
                                f"price_marks.{loc}.unconfirmed_items is {entry.get('unconfirmed_items')} but the data has {n} unconfirmed visible items.")
            reg_hours = {e.get("location") for e in reg.get("hours_marks") or []}
            for loc, ok in hours_ok.items():
                if not ok and loc not in reg_hours:
                    self.r.fail("marks:register-data", regname, 1, f"hours of {loc} are unconfirmed but hours_marks has no entry for it.")
                if ok and loc in reg_hours:
                    self.r.fail("marks:register-data", regname, 1, f"hours of {loc} are confirmed but hours_marks still lists it.")
        if self.mode != "preview":
            return
        # output against register (or against data when there is no register)
        if reg is not None:
            for loc, entry in (reg.get("price_marks") or {}).items():
                want = 1 if entry.get("unconfirmed_items", 0) > 0 else 0
                got = price_menu.get(loc, 0)
                if got != want:
                    self.r.fail("marks:price-menu", "(output)", 0,
                                f"{loc}: {got} menu-level price marks (kk-mark--price-menu) in the output; register expects {want}.")
            # one mark per listed page; a page listed twice expects two hours blocks with a mark
            expected = Counter()
            for e in reg.get("hours_marks") or []:
                for p in e.get("pages", []):
                    expected[(e.get("location"), p)] += 1
            for pair in sorted(set(expected) | set(hours), key=str):
                got = hours.get(pair, 0)
                want = expected.get(pair, 0)
                if got != want:
                    self.r.fail("marks:hours", pair[1], 0,
                                f"{pair[0]}: {got} hours marks (kk-mark--hours) on this page; register expects {want}.")
        elif self.data is not None:
            for loc, n in items.items():
                want = 1 if n > 0 else 0
                if price_menu.get(loc, 0) != want:
                    self.r.fail("marks:price-menu", "(output)", 0,
                                f"{loc}: {price_menu.get(loc, 0)} menu-level price marks; data ({n} unconfirmed items) expects {want}.")
            per_loc = Counter()
            for (loc, _), c in hours.items():
                per_loc[loc] += c
            for loc, ok in hours_ok.items():
                if ok and per_loc.get(loc):
                    self.r.fail("marks:hours", "(output)", 0, f"{loc}: hours are confirmed but {per_loc[loc]} hours marks remain.")
                if not ok and not per_loc.get(loc):
                    self.r.fail("marks:hours", "(output)", 0, f"{loc}: hours are unconfirmed but there is no hours mark.")
        # placeholders must be registered
        if reg is not None:
            regs = reg.get("placeholders") or []
            found = set()
            for rp, ln, text in self._text_placeholders():
                ok = False
                for e in regs:
                    if e.get("text") == text and (rp in e.get("pages", []) or "*" in e.get("pages", [])):
                        ok = True
                        found.add((text, rp))
                if not ok:
                    self.r.fail("placeholder:unregistered", rp, ln, f"Placeholder {text} is not in the register for this page.")
            for e in regs:
                for p in e.get("pages", []):
                    if p != "*" and (e.get("text"), p) not in found:
                        self.r.note(f"Register placeholder {e.get('text')} not found on {p} (remove it from the register when it is gone).")
        summary = ", ".join(f"kk-mark--{k}: {v}" for k, v in sorted(kinds.items())) or "no kk-mark elements"
        self.r.note(f"Marks by kind: {summary}; bracket placeholders in text: {sum(1 for _ in self._text_placeholders())}.")

    # ---------------------------------------------------------------- rule 9 mode
    def _has_noindex(self, page):
        return any(el["tag"] == "meta" and el["attrs"].get("name", "").lower() in ("robots", "googlebot")
                   and "noindex" in el["attrs"].get("content", "").lower() for el in page.elements)

    @staticmethod
    def _page_url(rp):
        """Output path -> pages.json url: index.html -> /, menu/print/index.html -> /menu/print/."""
        if rp == "index.html":
            return "/"
        if rp.endswith("/index.html"):
            return "/" + rp[:-len("index.html")]
        return "/" + rp

    def _noindex_allowed(self, rp, page):
        """Production noindex (W6): allowed only with --data and pages.json. A page pages.json lists
        with indexable: false may carry it; a listed page with any other value may not. A page not in
        pages.json may carry it only when it is a redirect stub: a stub row of redirects.json (W7c) and
        a meta refresh. Without pages.json every noindex fails, as before."""
        doc = self.data_doc("pages.json") if self.data is not None else None
        if not isinstance(doc, dict) or not isinstance(doc.get("pages"), list):
            return False
        url = self._page_url(rp)
        for entry in doc["pages"]:
            if isinstance(entry, dict) and entry.get("url") == url:
                return entry.get("indexable") is False
        # W7c (W6 follow-up): an unlisted page must ALSO be a stub row of redirects.json ("stub": true, "from"
        # its URL); a meta refresh alone no longer excuses noindex
        red = self.data_doc("redirects.json")
        rows = red.get("redirects") if isinstance(red, dict) else None
        is_stub_row = isinstance(rows, list) and any(
            isinstance(r, dict) and r.get("stub") is True and r.get("from") == url for r in rows)
        return is_stub_row and any(el["tag"] == "meta" and el["attrs"].get("http-equiv", "").lower() == "refresh"
                                   for el in page.elements)

    def _banner_line(self, page):
        classes = set(self.rules["preview_banner_classes"])
        for el in page.elements:
            if classes.intersection(el["classes"]):
                return el["line"]
        text = self.rules["preview_banner_text"]
        for b in page.blocks:
            if text in b["text"]:
                return b["line"]
        return None

    def check_mode(self):
        robots = self.texts.get("robots.txt")
        robots_lines = [l.split("#")[0].strip().lower() for l in (robots or "").splitlines()]
        disallow_all = "user-agent: *" in robots_lines and "disallow: /" in robots_lines
        if self.mode == "preview":
            for rp, page in self.pages.items():
                if not self._has_noindex(page):
                    self.r.fail("preview:noindex", rp, 1, "Preview page without <meta name=\"robots\" content=\"noindex\">.")
                if self._banner_line(page) is None:
                    self.r.fail("preview:banner", rp, 1, "No visible \"PREVIEW ONLY\" banner on this preview page.")
            if robots is None:
                self.r.fail("preview:robots", "robots.txt", 0, "robots.txt is missing (preview must disallow all).")
            elif not disallow_all:
                self.r.fail("preview:robots", "robots.txt", 1, "Preview robots.txt must contain \"User-agent: *\" and \"Disallow: /\".")
            return
        for rp, page in self.pages.items():
            if self._has_noindex(page) and not self._noindex_allowed(rp, page):
                line = next(el["line"] for el in page.elements if el["tag"] == "meta" and "noindex" in el["attrs"].get("content", "").lower())
                self.r.fail("production:noindex", rp, line, "Production page has noindex.")
            bl = self._banner_line(page)
            if bl is not None:
                self.r.fail("production:banner", rp, bl, "Production page still shows the preview banner.")
            for el in page.elements:
                if el["is_mark"]:
                    self.r.fail("production:mark", rp, el["line"], f"kk-mark in production ({' '.join(el['classes'])}); production uses kk-note.")
        for rp, ln, text in self._text_placeholders():
            self.r.fail("production:placeholder", rp, ln, f"Placeholder {text} in production output.")
        for rp, text in self.texts.items():
            for ln, line in enumerate(text.splitlines(), 1):
                if "[domain]" in line:
                    self.r.fail("production:domain", rp, ln, "\"[domain]\" in production output.")
        if robots is not None and disallow_all:
            self.r.fail("production:robots", "robots.txt", 1, "Production robots.txt blocks every search engine.")
        regs = (self.register or {}).get("placeholders") or []
        for e in regs:
            if e.get("blocks_launch"):
                for rp, text in self.texts.items():
                    if e.get("text") and e["text"] in text:
                        self.r.fail("production:blocks-launch", rp, line_of(text, e["text"]),
                                    f"Launch-blocking placeholder {e['text']} is still in the output.")
        for name, doc in self.data_docs.items():
            def walk(o, path=""):
                if isinstance(o, dict):
                    if "placeholder" in o and o.get("blocks_launch") is True:
                        self.r.fail("production:blocks-launch", name, line_of(self.data_texts[name], str(o["placeholder"])),
                                    f"{path}: launch-blocking placeholder \"{o['placeholder']}\".")
                    for k, v in o.items():
                        walk(v, f"{path}.{k}" if path else k)
                elif isinstance(o, list):
                    for i, v in enumerate(o):
                        walk(v, f"{path}[{i}]")
            walk(doc)

    # ---------------------------------------------------------------- rules 10, 11, 12 files and images
    def check_files(self):
        for rp in self.files:
            name = Path(rp).name
            ext = Path(rp).suffix.lower()
            if name in ALLOWED_NAMES or ext in ALLOWED_EXT:
                continue
            if ext == ".png" and name in ICON_PNG:
                continue
            if ext in PHOTO_EXT:
                self.r.fail("files:photo", rp, 0, INTAKE_MSG)
            else:
                self.r.fail("files:type", rp, 0, f"File type \"{ext or name}\" is not allowed in the output.")
        if self.data is not None:
            photos_dir = self.data.parent / "static" / "photos"
            if photos_dir.is_dir():
                for p in sorted(photos_dir.rglob("*")):
                    if p.is_file() and p.suffix.lower() in PHOTO_EXT:
                        self.r.fail("files:photo", "src/static/photos/" + rel(p, photos_dir), 0, INTAKE_MSG)

    def check_image_meta(self):
        targets = [(rp, self.root / rp) for rp in self.files]
        if self.data is not None:
            photos_dir = self.data.parent / "static" / "photos"
            if photos_dir.is_dir():
                targets += [("src/static/photos/" + rel(p, photos_dir), p) for p in sorted(photos_dir.rglob("*")) if p.is_file()]
        for rp, path in targets:
            ext = path.suffix.lower()
            if ext not in (".webp", ".png", ".jpg", ".jpeg"):
                continue
            data = path.read_bytes()
            for problem in image_metadata_problems(data, ext):
                self.r.fail("image-meta", rp, 0, problem)

    def check_photo_table(self):
        photos_out = [rp for rp in self.files if rp.startswith("assets/photos/")
                      and Path(rp).suffix.lower() in (".webp", ".png", ".jpg", ".jpeg", ".gif", ".heic", ".heif")]
        doc = self.data_doc("photos.json") if self.data is not None else None
        if doc is None:
            if self.mode == "production" and (photos_out or any(rp.endswith(".webp") for rp in self.files)):
                self.r.fail("photo-table:missing", "(output)", 0,
                            "No src/data/photos.json (with --data): production cannot prove the photos went through intake.")
            else:
                self.r.note("Photo table rule skipped: src/data/photos.json does not exist yet (W2b creates it, W2p fills it).")
            return
        entries = doc.get("photos", doc) if isinstance(doc, dict) else doc
        if isinstance(entries, dict):
            entries = [dict(v, key=k) if isinstance(v, dict) else v for k, v in entries.items()]
        by_hash = {}
        for e in entries or []:
            if not isinstance(e, dict):
                continue
            for f in e.get("files", []):
                if isinstance(f, dict) and f.get("sha256"):
                    by_hash[f["sha256"].lower()] = e
        for rp in photos_out:
            h = hashlib.sha256((self.root / rp).read_bytes()).hexdigest()
            e = by_hash.get(h)
            if e is None:
                self.r.fail("photo-table:hash", rp, 0, "Photo is not listed (by SHA-256) in src/data/photos.json.")
            elif self.mode == "production" and e.get("register_id") in (None, ""):
                self.r.fail("photo-table:register", rp, 0,
                            f"Photo \"{e.get('key')}\" has register_id null (not through photo intake) in production.")

    # ---------------------------------------------------------------- run
    def run(self):
        if not self.load():
            return self.r
        self.check_forbidden()
        self.check_gluten_free_count()
        self.check_hookah()
        self.check_alcohol()
        self.check_links()
        self.check_toast()
        self.check_marks()
        self.check_mode()
        self.check_files()
        self.check_image_meta()
        self.check_photo_table()
        return self.r


# --------------------------------------------------------------------------- images

def image_metadata_problems(data, ext):
    out = []
    if ext == ".webp":
        if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
            return ["Not a WebP file (no RIFF/WEBP header)."]
        i = 12
        while i + 8 <= len(data):
            fourcc = data[i:i + 4]
            size = struct.unpack("<I", data[i + 4:i + 8])[0]
            if fourcc == b"EXIF":
                out.append("WebP has an EXIF chunk (metadata must be stripped).")
            elif fourcc == b"XMP ":
                out.append("WebP has an XMP chunk (metadata must be stripped).")
            elif fourcc == b"VP8X" and size >= 1 and i + 8 < len(data):
                flags = data[i + 8]
                if flags & 0x08:
                    out.append("WebP VP8X header sets the EXIF flag.")
                if flags & 0x04:
                    out.append("WebP VP8X header sets the XMP flag.")
            i += 8 + size + (size & 1)
    elif ext == ".png":
        if data[:8] != b"\x89PNG\r\n\x1a\n":
            return ["Not a PNG file."]
        i = 8
        while i + 8 <= len(data):
            size = struct.unpack(">I", data[i:i + 4])[0]
            ctype = data[i + 4:i + 8]
            body = data[i + 8:i + 8 + size]
            if ctype == b"eXIf":
                out.append("PNG has an eXIf chunk (metadata must be stripped).")
            elif ctype in (b"tEXt", b"iTXt", b"zTXt") and body.split(b"\x00", 1)[0] == b"XML:com.adobe.xmp":
                out.append(f"PNG has an XMP {ctype.decode()} chunk (metadata must be stripped).")
            if ctype == b"IEND":
                break
            i += 12 + size
    elif ext in (".jpg", ".jpeg"):
        if data[:2] != b"\xff\xd8":
            return ["Not a JPEG file."]
        i = 2
        while i + 4 <= len(data) and data[i] == 0xFF:
            marker = data[i + 1]
            if marker in (0xD9, 0xDA):
                break
            size = struct.unpack(">H", data[i + 2:i + 4])[0]
            if marker == 0xE1:
                out.append("JPEG has an APP1 segment (EXIF/XMP/GPS metadata).")
            i += 2 + size
    return out


# --------------------------------------------------------------------------- CLI

def format_report(report, mode, known_issues, root):
    real, waived, unused = split_known(report.failures, known_issues)
    lines = []
    for rule, file, line, msg in real:
        lines.append(f"FAIL  [{rule}] {file}:{line}  {msg}")
    for (rule, file, line, msg), issue in waived:
        lines.append(f"KNOWN [{rule}] {file}:{line}  {msg}  (owner {issue.get('owner_card', '?')})")
    for k in unused:
        lines.append(f"NOTE  known issue {k.get('rule')} on {k.get('page')} (owner {k.get('owner_card')}) did not occur: remove it from the register.")
    for n in report.notes:
        lines.append(f"NOTE  {n}")
    by_rule = Counter(f[0] for f in real)
    lines.append(f"check_static: mode={mode} root={root} failures={len(real)} known={len(waived)}"
                 + (f" ({', '.join(f'{k}: {v}' for k, v in sorted(by_rule.items()))})" if by_rule else ""))
    lines.append("RESULT: " + ("PASS" if not real else "FAIL"))
    return real, waived, "\n".join(lines)


def run(argv=None, out=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--mode", choices=["preview", "production"], required=True)
    ap.add_argument("--root", required=True)
    ap.add_argument("--data")
    ap.add_argument("--register")
    ap.add_argument("--rules", default=str(DEFAULT_RULES))
    args = ap.parse_args(argv)
    checker = Checker(args.mode, args.root, args.data, args.register, args.rules)
    report = checker.run()
    known = ((checker.register or {}).get("known_issues") or []) if args.mode == "preview" else []
    known = [k for k in known if not str(k.get("rule", "")).startswith("browser")]  # browser rules: check_site.py
    real, waived, text = format_report(report, args.mode, known, args.root)
    stream = out if out is not None else sys.stdout
    stream.write(text + "\n")
    return 0 if not real else 1


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except AttributeError:
        pass
    sys.exit(run())
