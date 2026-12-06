"""Load and validate every data file (BUILD-PLAN 5.2 and section 7 step 1).

    from kk.data import load_all, DataError
    data = load_all("site/src/data")      # one validated object, or DataError listing every problem

DataError lists each problem as `file > path: message` (str(exc)) and in plain words for the
owner's editor (exc.plain_text()). The validator only reads: it never creates, fills or changes
an id or any other value in a file. Optional item keys are defaulted in memory only.
"""
import copy
import json
import math
import re
from datetime import date
from pathlib import Path

TOOLS = Path(__file__).resolve().parent.parent
RULES_PATH = TOOLS / "forbidden.json"

DEFAULT_RULES = {
    "terms": [{"text": "cloveronline"}, {"text": "clover"}, {"text": "halal"}, {"text": "gluten-free"},
              {"text": "gluten free"}, {"text": "GF", "whole_word": True}, {"text": "bottomless"},
              {"text": "hookah lounge"}, {"text": "indoor hookah"}],
    "hookah_line": "Hookah available at Dallas for guests 21 and older. Ask our staff.",
    "alcohol_to_go_line": "Alcohol to go: 21 and older, valid photo ID required, must be ordered with food.",
}
# Always banned in data, on top of forbidden.json (BUILD-PLAN 7 step 1: "gluten" in any form).
EXTRA_TERMS = [{"text": "gluten"}]

PRICE_PLAIN = "{dish} has no price. Add a price or ask your developer."
ID_MISSING_PLAIN = "This dish has no ID. Please add it again with the Add button, or ask your developer."
ID_DUP_PLAIN = "{dish} has the same ID as {other}. Please add it again with the Add button, or ask your developer."

DAYS = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"]
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
LOC_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
HAPPY_HOUR_LATEST = "23:00"
HAPPY_HOUR_NOTE_MAX = 120   # D2: happy_hour.note, plain text
ITEM_KEYS = {"id", "name", "description", "price", "variants", "price_on_request", "vegetarian", "photo",
             "photo_alt", "photo_rights_ok", "hidden", "hidden_reason", "confirmed", "gluten_free"}
# G2: the client confirmed the GF marks of the Dallas food menu only (CLIENT-ANSWERS.md, third message, row 4).
# The field is a plain true/false tag, allowed only in this file; no default (other items carry no field).
GLUTEN_FREE_FILE = "menu-dallas.json"
# W7c: the client's list covers main-menu food only: never on happy hour, drinks or kids, nor any bar category.
GLUTEN_FREE_NOT_IN = ("happy-hour", "drinks", "kids")
ITEM_DEFAULTS = {"description": "", "variants": [], "price_on_request": False, "vegetarian": False, "photo": "",
                 "photo_alt": "", "photo_rights_ok": False, "hidden": False, "hidden_reason": "", "confirmed": False}
REQUIRED_FILES = ("site.json", "locations.json", "hours.json")
CATERING_PRICE_MAX = 1000   # W5b: catering prices are above 0 and below 1000
LINK_TEXT_KEYS = ("_name", "_handle")


class Problem:
    def __init__(self, file, path, message, plain=None):
        self.file, self.path, self.message = file, path, message
        self.plain = plain or message

    def __str__(self):
        return f"{self.file} > {self.path}: {self.message}" if self.path else f"{self.file}: {self.message}"

    def __repr__(self):
        return f"Problem({str(self)!r})"


class DataError(Exception):
    """Every problem found, one per line as `file > path: message`."""

    def __init__(self, problems):
        self.problems = list(problems)
        super().__init__("\n".join(str(p) for p in self.problems))

    def plain_text(self):
        seen, out = set(), []
        for p in self.problems:
            line = f"{friendly_file(p.file)}: {p.plain}"
            if line not in seen:
                seen.add(line)
                out.append(line)
        return "\n".join(out)


def friendly_file(name):
    m = re.match(r"menu-([a-z0-9-]+)\.json$", name)
    if m:
        return f"{m.group(1).capitalize()} menu"
    return {"hours.json": "Opening hours", "site.json": "Site settings", "locations.json": "Locations",
            "photos.json": "Photos", "catering.json": "Catering menu"}.get(name, name)


def load_rules(path=RULES_PATH):
    try:
        rules = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        rules = {}
    out = dict(DEFAULT_RULES)
    out.update({k: v for k, v in rules.items() if k in DEFAULT_RULES})
    out["terms"] = [t for t in out["terms"] if not t.get("output_only")] + EXTRA_TERMS
    return out


# ------------------------------------------------------------------ links
def safe_url(url, schemes=("https:", "tel:", "mailto:"), allow_relative=True):
    """Return url if it is allowed (https:, tel:, mailto: or a site-relative path), else raise ValueError."""
    if not isinstance(url, str) or not url:
        raise ValueError("link is empty or not text")
    if url != url.strip() or re.search(r"[\s\x00-\x1f\x7f\\<>\"']", url):
        raise ValueError("link contains spaces, quotes, angle brackets or control characters")
    low = url.lower()
    if allow_relative and url.startswith("/") and not url.startswith("//"):
        return url
    for s in schemes:
        if low.startswith(s):
            rest = url[len(s):]
            if s == "https:" and not re.match(r"^//[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?::\d+)?(?:[/?#]|$)", rest):
                raise ValueError("https link has no valid host")
            if s in ("tel:", "mailto:") and not rest:
                raise ValueError(f"{s} link is empty")
            if s == "tel:" and not re.fullmatch(r"\+?[0-9-]{3,20}", rest):
                raise ValueError("tel: link may hold only digits, + and -")
            return url
    raise ValueError("link must start with https:, tel:, mailto: or / (site page)")


# ------------------------------------------------------------------ validator
class Validator:
    def __init__(self, data_dir, rules):
        self.dir = Path(data_dir)
        self.rules = rules
        self.problems = []
        self.warnings = []
        self.docs = {}

    # -- helpers
    def bad(self, file, path, message, plain=None):
        self.problems.append(Problem(file, path, message, plain))

    def where(self, file, path):
        """Plain-words location for a path (dish name for menu items)."""
        m = re.match(r"categories\[(\d+)\]\.items\[(\d+)\]", path or "")
        doc = self.docs.get(file)
        if m and isinstance(doc, dict):
            try:
                it = doc["categories"][int(m.group(1))]["items"][int(m.group(2))]
                name = it.get("name") if isinstance(it, dict) else None
                if isinstance(name, str) and name.strip():
                    return f"\"{name.strip()}\""
            except (KeyError, IndexError, TypeError):
                pass
            return "A dish"
        return f"The field {path}" if path else "This file"

    def read(self, name, required=True):
        p = self.dir / name
        if not p.is_file():
            if required:
                self.bad(name, "", "file is missing", "This file is missing. Ask your developer.")
            return None
        try:
            # W7c: utf-8-sig accepts a file saved with a UTF-8 BOM (some editors add one); same data either way
            doc = json.loads(p.read_text(encoding="utf-8-sig"))
        except ValueError as exc:
            self.bad(name, f"line {getattr(exc, 'lineno', '?')}", f"not valid JSON ({exc})",
                     "This file is damaged and cannot be read. Ask your developer.")
            return None
        self.docs[name] = doc
        return doc

    def need(self, file, obj, key, kind, path, allow_empty=False):
        """Type and presence check; returns the value or None."""
        full = f"{path}.{key}" if path else key
        if not isinstance(obj, dict) or key not in obj:
            self.bad(file, full, "required field is missing", f"{self.where(file, path)}: \"{key}\" is missing. Ask your developer.")
            return None
        v = obj[key]
        ok = {"str": isinstance(v, str), "bool": isinstance(v, bool), "list": isinstance(v, list),
              "dict": isinstance(v, dict)}[kind]
        if not ok:
            self.bad(file, full, f"must be {'true or false' if kind == 'bool' else 'a ' + {'str': 'text', 'list': 'list', 'dict': 'group of fields'}[kind]}",
                     f"{self.where(file, path)}: \"{key}\" has the wrong kind of value. Ask your developer.")
            return None
        if kind == "str" and not allow_empty and not v.strip():
            self.bad(file, full, "must not be empty", f"{self.where(file, path)}: \"{key}\" is empty.")
            return None
        return v

    def link(self, file, path, value, https_only=False, allow_empty=True):
        if value == "" and allow_empty:
            return
        try:
            safe_url(value, schemes=("https:",) if https_only else ("https:", "tel:", "mailto:"),
                     allow_relative=not https_only)
        except ValueError as exc:
            self.bad(file, path, f"unsafe or invalid link {str(value)[:80]!r}: {exc}",
                     f"{self.where(file, path)}: links must start with https:, tel: or mailto:.")

    def placeholder(self, file, path, obj):
        if not isinstance(obj, dict) or set(obj) != {"placeholder", "blocks_launch"} \
                or not isinstance(obj.get("placeholder"), str) or not obj["placeholder"].strip() \
                or not isinstance(obj.get("blocks_launch"), bool):
            self.bad(file, path, "placeholder must be {\"placeholder\": text, \"blocks_launch\": true/false}",
                     f"{self.where(file, path)} is not filled in correctly. Ask your developer.")
            return False
        return True

    def time(self, file, path, value, label):
        if not isinstance(value, str) or not TIME_RE.match(value):
            self.bad(file, path, f"time must be HH:MM (24 hours, 00:00 to 23:59); found {value!r}",
                     f"{label}: write the time like 17:30.")
            return None
        h, m = map(int, value.split(":"))
        return h * 60 + m

    # -- generic text rules over every string of every file
    def scan_text(self, file, doc):
        terms = self.rules["terms"]
        hookah_line = self.rules["hookah_line"]

        def walk(o, path):
            if isinstance(o, dict):
                for k, v in o.items():
                    p = f"{path}.{k}" if path else k
                    if k in ("conflict", "conflict_note"):
                        self.bad(file, p, f"key \"{k}\" is not allowed (OI-7 closed: there are no price conflicts)",
                                 f"{self.where(file, path)}: remove \"{k}\" (not used any more). Ask your developer.")
                    walk(v, p)
            elif isinstance(o, list):
                for i, v in enumerate(o):
                    walk(v, f"{path}[{i}]")
            elif isinstance(o, str):
                self.scan_string(file, path, o, terms, hookah_line)
        walk(doc, "")

    def scan_string(self, file, path, s, terms, hookah_line):
        low = s.lower()
        label = self.where(file, re.sub(r"\.[a-z_]+$", "", path) if ".items[" in path else path)
        for t in terms:
            word = t["text"].lower()
            if t.get("whole_word"):
                hit = re.search(r"(?<![a-z0-9])" + re.escape(word) + r"(?![a-z0-9])", low)
            else:
                hit = word in low
            if hit:
                self.bad(file, path, f"banned word \"{t['text']}\"",
                         f"{label}: the word \"{t['text']}\" may not be used on the website. Please remove it.")
        if "<" in s or ">" in s:
            self.bad(file, path, "text may not contain < or > (no HTML or scripts)",
                     f"{label}: please write plain text only (no < or > signs).")
        squashed = re.sub(r"[\s\x00-\x1f]+", "", low)
        if "javascript:" in squashed or "vbscript:" in squashed or squashed.startswith("data:"):
            self.bad(file, path, "text may not contain javascript: (or other script links)",
                     f"{label}: links must start with https:, tel: or mailto:.")
        if "hookah" in low and not (file == "site.json" and path == "legal.hookah" and s == hookah_line):
            self.bad(file, path, "\"hookah\" may appear only in site.json legal.hookah (SCOPE A5)",
                     f"{label}: the word \"hookah\" may not be used here. Ask your developer.")

    # -- files
    def check_site(self, doc, locations):
        f = "site.json"
        if not isinstance(doc, dict):
            self.bad(f, "", "must be a JSON object")
            return
        brand = self.need(f, doc, "brand", "dict", "")
        if brand is not None:
            self.need(f, brand, "name", "str", "brand")
            for k in ("alternate_name", "tagline"):
                if k in brand:
                    self.need(f, brand, k, "str", "brand", allow_empty=True)
        dom = self.need(f, doc, "domain", "str", "")
        if dom is not None:
            self.link(f, "domain", dom, https_only=True, allow_empty=False)
        self.need(f, doc, "time_zone", "str", "")
        social = doc.get("social", {})
        if not isinstance(social, dict):
            self.bad(f, "social", "must be a group of fields")
        else:
            for k, v in social.items():
                if isinstance(v, dict):
                    self.placeholder(f, f"social.{k}", v)
                elif not isinstance(v, str):
                    self.bad(f, f"social.{k}", "must be a link or empty text")
                else:
                    self.link(f, f"social.{k}", v, https_only=True)
        rel = self.need(f, doc, "release", "dict", "")
        if rel is not None:
            mode = self.need(f, rel, "mode", "str", "release")
            if mode is not None and mode not in ("preview", "production"):
                self.bad(f, "release.mode", f"must be \"preview\" or \"production\"; found {mode!r}")
            for k in ("hours_launch_gate", "accept_unconfirmed_hours", "story_approved"):
                self.need(f, rel, k, "bool", "release")
            extra = set(rel) - {"mode", "hours_launch_gate", "accept_unconfirmed_hours", "story_approved"}
            for k in sorted(extra):
                self.bad(f, f"release.{k}", "unknown release switch (there is no conflict switch)")
        legal = self.need(f, doc, "legal", "dict", "")
        if legal is not None:
            hk = self.need(f, legal, "hookah", "str", "legal")
            if hk is not None and hk != self.rules["hookah_line"]:
                self.bad(f, "legal.hookah", f"must be exactly \"{self.rules['hookah_line']}\"")
            atg = self.need(f, legal, "alcohol_to_go", "str", "legal")
            delivery_ok = bool(locations) and all(isinstance(l, dict) and l.get("alcohol_delivery_confirmed") is True
                                                  for l in locations.values())
            if atg is not None and not delivery_ok and atg != self.rules["alcohol_to_go_line"]:
                self.bad(f, "legal.alcohol_to_go",
                         f"must be exactly \"{self.rules['alcohol_to_go_line']}\" while alcohol delivery is not "
                         "confirmed for every location (SCOPE F4)",
                         "The alcohol to-go line may not be changed until alcohol delivery is confirmed in writing. "
                         "Ask your developer.")
            if atg is not None and "deliver" in atg.lower() and not delivery_ok:
                self.bad(f, "legal.alcohol_to_go", "must not mention delivery while alcohol delivery is not confirmed")
            self.need(f, legal, "allergen", "str", "legal")
            if "entities" in legal:
                self.check_entities(f, legal["entities"], locations)
        an =self.need(f, doc, "analytics", "dict", "")
        if an is not None:
            self.need(f, an, "enabled", "bool", "analytics")
            if "token" in an:
                self.need(f, an, "token", "str", "analytics", allow_empty=True)
        enq = self.need(f, doc, "enquiry", "dict", "")
        if enq is not None:
            ep = self.need(f, enq, "endpoint", "str", "enquiry", allow_empty=True)
            if ep:
                self.link(f, "enquiry.endpoint", ep)
        home = self.need(f, doc, "home", "dict", "")
        if home is not None:
            ids = self.need(f, home, "signature_ids", "list", "home")
            for i, s in enumerate(ids or []):
                if not isinstance(s, str) or not re.fullmatch(r"[a-z0-9-]+:[A-Za-z0-9_-]+", s):
                    self.bad(f, f"home.signature_ids[{i}]", f"must look like \"dallas:mango-lassi\"; found {s!r}")
                elif locations and s.split(":")[0] not in locations:
                    self.bad(f, f"home.signature_ids[{i}]", f"unknown location in {s!r}")
            if "signature_pairs" in home:
                pairs = self.need(f, home, "signature_pairs", "list", "home", allow_empty=True)
                seen = set()
                for i, pr in enumerate(pairs or []):
                    where = f"home.signature_pairs[{i}]"
                    if not (isinstance(pr, list) and len(pr) == 2 and all(isinstance(s, str) for s in pr)):
                        self.bad(f, where, "must be a pair like [\"grapevine:butter-chicken\", \"dallas:butter-chicken-shrimp\"]")
                        continue
                    if any(s not in (ids or []) for s in pr):
                        self.bad(f, where, f"both dishes must be in home.signature_ids; found {pr!r}")
                    elif pr[0].split(":")[0] == pr[1].split(":")[0]:
                        self.bad(f, where, f"pairs one dish of each restaurant; found {pr!r}")
                    elif seen & set(pr):
                        self.bad(f, where, f"a dish is in two pairs: {pr!r}")
                    seen |= set(pr)

    def check_entities(self, f, ents, locations):
        """site.json legal.entities (W3b, client answer 11c): the legal business name of each
        restaurant, [{"name": "Teatro Bistro LLC", "location": "grapevine"}, ...]. Printed on the
        privacy page; a location without an entry shows a launch-blocking placeholder there."""
        if not isinstance(ents, list):
            self.bad(f, "legal.entities", "must be a list of {\"name\": text, \"location\": location key}",
                     "The legal business names are not filled in correctly. Ask your developer.")
            return
        seen = set()
        for i, e in enumerate(ents):
            p = f"legal.entities[{i}]"
            if not isinstance(e, dict) or set(e) != {"name", "location"}:
                self.bad(f, p, "must be {\"name\": text, \"location\": location key} (no other fields)",
                         "A legal business name is not filled in correctly. Ask your developer.")
                continue
            self.need(f, e, "name", "str", p)
            loc = self.need(f, e, "location", "str", p)
            if loc is None:
                continue
            if locations and loc not in locations:
                self.bad(f, f"{p}.location", f"unknown location {loc!r} (use a key of locations.json)",
                         f"A legal business name names an unknown restaurant ({loc}). Ask your developer.")
            elif loc in seen:
                self.bad(f, f"{p}.location", f"location {loc!r} is listed twice",
                         f"The restaurant {loc} has two legal business names. Keep one.")
            seen.add(loc)

    def check_locations(self, doc):
        f = "locations.json"
        if not isinstance(doc, dict) or not doc:
            self.bad(f, "", "must be a JSON object with one entry per location")
            return {}
        for loc, L in doc.items():
            if not LOC_RE.match(loc):
                self.bad(f, loc, "location key must be lowercase letters, digits or -")
            if not isinstance(L, dict):
                self.bad(f, loc, "must be a group of fields")
                continue
            for k in ("name", "short", "street", "city", "region", "zip", "phone"):
                self.need(f, L, k, "str", loc)
            if "area" in L:
                self.need(f, L, "area", "str", loc)
            tel = self.need(f, L, "tel", "str", loc)
            if tel is not None:
                if not tel.lower().startswith("tel:"):
                    self.bad(f, f"{loc}.tel", "must start with tel:")
                else:
                    self.link(f, f"{loc}.tel", tel, allow_empty=False)
            url = self.need(f, L, "order_url", "str", loc)
            if url is not None:
                self.link(f, f"{loc}.order_url", url, https_only=True, allow_empty=False)
                if not url.startswith("https://order.toasttab.com/online/"):
                    self.bad(f, f"{loc}.order_url", "must be a Toast link (https://order.toasttab.com/online/...)")
                if "?" in url or "#" in url:
                    self.bad(f, f"{loc}.order_url", "must not contain ? or # (no parameters are ever added, BUILD-PLAN 8)")
            for k in ("delivery_on_toast", "alcohol_to_go_confirmed", "alcohol_delivery_confirmed", "enquiry_email_confirmed"):
                self.need(f, L, k, "bool", loc)
            em = self.need(f, L, "enquiry_email", "str", loc)
            if em is not None and not EMAIL_RE.match(em):
                self.bad(f, f"{loc}.enquiry_email", f"not a valid email address: {em!r}")
            links = self.need(f, L, "links", "dict", loc)
            for k, v in (links or {}).items():
                p = f"{loc}.links.{k}"
                if isinstance(v, dict):
                    self.placeholder(f, p, v)
                elif not isinstance(v, str):
                    self.bad(f, p, "must be text")
                elif not k.endswith(LINK_TEXT_KEYS):
                    self.link(f, p, v)
        return doc

    def check_hours(self, doc, locations):
        f = "hours.json"
        if not isinstance(doc, dict):
            self.bad(f, "", "must be a JSON object with one entry per location")
            return
        for loc in locations:
            if loc not in doc:
                self.bad(f, loc, "hours for this location are missing")
        for loc, H in doc.items():
            if locations and loc not in locations:
                self.bad(f, loc, "unknown location (not in locations.json)")
            if not isinstance(H, dict):
                self.bad(f, loc, "must be a group of fields")
                continue
            name = locations.get(loc, {}).get("short", loc) if isinstance(locations.get(loc), dict) else loc
            self.need(f, H, "confirmed", "bool", loc)
            week = self.need(f, H, "week", "list", loc)
            if week is not None:
                days = [r.get("day") if isinstance(r, dict) else None for r in week]
                if sorted(d for d in days if isinstance(d, str)) != sorted(DAYS) or len(week) != 7:
                    self.bad(f, f"{loc}.week", f"must have exactly one row for each day {', '.join(DAYS)}; found {days}",
                             f"{name} hours: every day of the week must appear once.")
                for i, row in enumerate(week):
                    self.check_day(f, f"{loc}.week[{i}]", row, f"{name} {row.get('day') if isinstance(row, dict) else ''}")
            sd = self.need(f, H, "special_days", "list", loc)
            for i, row in enumerate(sd or []):
                p = f"{loc}.special_days[{i}]"
                if not isinstance(row, dict):
                    self.bad(f, p, "must be a group of fields")
                    continue
                d = self.need(f, row, "date", "str", p)
                if d is not None:
                    try:
                        date.fromisoformat(d)
                        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
                            raise ValueError
                    except ValueError:
                        self.bad(f, f"{p}.date", f"date must be YYYY-MM-DD; found {d!r}", f"{name} special day: write the date like 2026-12-25.")
                self.need(f, row, "label", "str", p)
                self.check_day(f, p, row, f"{name} special day", need_day=False)
            if "happy_hour" not in H:
                self.bad(f, f"{loc}.happy_hour", "required field is missing (use a placeholder object if unknown)")
            else:
                self.check_happy_hour(f, f"{loc}.happy_hour", H["happy_hour"], name)

    def check_day(self, f, p, row, label, need_day=True):
        if not isinstance(row, dict):
            self.bad(f, p, "must be a group of fields")
            return
        if need_day:
            d = self.need(f, row, "day", "str", p)
            if d is not None and d not in DAYS:
                self.bad(f, f"{p}.day", f"day must be one of {', '.join(DAYS)}")
        closed = self.need(f, row, "closed", "bool", p)
        if closed:
            return
        o = self.time(f, f"{p}.open", row.get("open"), f"{label} opening time")
        c = self.time(f, f"{p}.close", row.get("close"), f"{label} closing time")
        nxt = row.get("closes_next_day", False)
        if not isinstance(nxt, bool):
            self.bad(f, f"{p}.closes_next_day", "must be true or false")
            return
        if o is None or c is None:
            return
        if not nxt and c <= o:
            self.bad(f, f"{p}.close", f"closing time {row['close']} is not after opening time {row['open']} "
                                      "(set closes_next_day for times past midnight)",
                     f"{label}: the closing time must be after the opening time. If you close after midnight, "
                     "tick \"Closes after midnight\".")
        if nxt and c > o:
            self.bad(f, f"{p}.close", f"closes_next_day with close {row['close']} later than open {row['open']} "
                                      "means open more than 24 hours",
                     f"{label}: the hours are longer than one day. Please check them.")

    def check_happy_hour(self, f, p, hh, name):
        if isinstance(hh, dict) and "placeholder" in hh:
            self.placeholder(f, p, hh)
            return
        if not isinstance(hh, dict):
            self.bad(f, p, "must be a group of fields or a placeholder object")
            return
        days = self.need(f, hh, "days", "list", p)
        for i, d in enumerate(days or []):
            if d not in DAYS:
                self.bad(f, f"{p}.days[{i}]", f"day must be one of {', '.join(DAYS)}; found {d!r}")
        if days and len(set(days)) != len(days):
            self.bad(f, f"{p}.days", "a day is listed twice")
        a = self.time(f, f"{p}.from", hh.get("from"), f"{name} happy hour start")
        b = self.time(f, f"{p}.to", hh.get("to"), f"{name} happy hour end")
        latest = int(HAPPY_HOUR_LATEST[:2]) * 60 + int(HAPPY_HOUR_LATEST[3:])
        if b is not None and b > latest:
            self.bad(f, f"{p}.to", f"happy hour may not end after {HAPPY_HOUR_LATEST}; found {hh['to']}",
                     f"{name} happy hour cannot end after 11:00 PM.")
        if a is not None and b is not None and b <= a:
            self.bad(f, f"{p}.to", f"happy hour end {hh['to']} is not after its start {hh['from']}",
                     f"{name} happy hour: the end time must be after the start time.")
        self.need(f, hh, "confirmed", "bool", p)
        # D2: optional plain-text note shown under the times (e.g. a seasonal change). Empty = no note.
        # No HTML and no banned words: scan_text covers every string of the file.
        if "note" in hh:
            note = self.need(f, hh, "note", "str", p, allow_empty=True)
            if note is not None:
                if len(note) > HAPPY_HOUR_NOTE_MAX:
                    self.bad(f, f"{p}.note", f"note is longer than {HAPPY_HOUR_NOTE_MAX} characters ({len(note)})",
                             f"{name} happy hour note: please keep it under {HAPPY_HOUR_NOTE_MAX} characters.")
                if re.search(r"[\x00-\x1f\x7f]", note):
                    self.bad(f, f"{p}.note", "note must be one line (no line breaks or control characters)",
                             f"{name} happy hour note: please write it on one line.")

    def valid_price(self, v):
        return (isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and 0 < v < 500
                and abs(v * 100 - round(v * 100)) < 1e-6)

    def price_problem(self, v):
        """Why a non-null price value is bad (None when good)."""
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return "price must be a number" if v != "" else None
        if not math.isfinite(v) or v <= 0 or v >= 500:
            return "price must be more than 0 and less than 500" if v != 0 else None
        if abs(v * 100 - round(v * 100)) >= 1e-6:
            return "price may have at most 2 decimals"
        return None

    def check_menu(self, f, doc, loc, photo_keys):
        if not isinstance(doc, dict):
            self.bad(f, "", "must be a JSON object")
            return
        if doc.get("location") != loc:
            self.bad(f, "location", f"must be \"{loc}\" (the file name)")
        cats = self.need(f, doc, "categories", "list", "")
        ids, cat_ids = {}, set()
        for ci, cat in enumerate(cats or []):
            cp = f"categories[{ci}]"
            if not isinstance(cat, dict):
                self.bad(f, cp, "must be a group of fields")
                continue
            cid = self.need(f, cat, "id", "str", cp)
            cname = self.need(f, cat, "name", "str", cp)
            if cid is not None:
                if not ID_RE.match(cid):
                    self.bad(f, f"{cp}.id", f"category id may hold only letters, digits, - and _; found {cid!r}")
                if cid in cat_ids:
                    self.bad(f, f"{cp}.id", f"category id {cid!r} is used twice in this file")
                cat_ids.add(cid)
            if any(isinstance(x, str) and "hookah" in x.lower() for x in (cid, cname)):
                self.bad(f, cp, "no menu category may be about hookah (SCOPE A5)",
                         "The menu may not have a hookah section. Ask your developer.")
            for k in ("note",):
                if k in cat and not isinstance(cat[k], str):
                    self.bad(f, f"{cp}.{k}", "must be text")
            if "bar" in cat and not isinstance(cat["bar"], bool):
                self.bad(f, f"{cp}.bar", "must be true or false")
            if "placeholder" in cat:
                self.placeholder(f, f"{cp}.placeholder", cat["placeholder"])
            extra = set(cat) - {"id", "name", "note", "bar", "placeholder", "items"}
            for k in sorted(extra):
                if k not in ("conflict", "conflict_note"):
                    self.bad(f, f"{cp}.{k}", "unknown field")
            items = self.need(f, cat, "items", "list", cp)
            for ii, it in enumerate(items or []):
                self.check_item(f, f"{cp}.items[{ii}]", it, ids, photo_keys, cat=cat)

    def check_item(self, f, p, it, ids, photo_keys, cat=None):
        if not isinstance(it, dict):
            self.bad(f, p, "must be a group of fields")
            return
        dish = self.where(f, p)
        name = self.need(f, it, "name", "str", p)
        for k in sorted(set(it) - ITEM_KEYS):
            if k not in ("conflict", "conflict_note"):  # reported by scan_text
                self.bad(f, f"{p}.{k}", "unknown field", f"{dish}: unknown field \"{k}\". Ask your developer.")
        # id: stored data, never generated here
        iid = it.get("id")
        if not isinstance(iid, str) or not iid.strip():
            self.bad(f, f"{p}.id", "every dish needs a non-empty id (the validator never creates one)", ID_MISSING_PLAIN)
        elif not ID_RE.match(iid):
            self.bad(f, f"{p}.id", f"id may hold only letters, digits, - and _; found {iid!r}", ID_MISSING_PLAIN)
        elif iid in ids:
            other_p, other_name = ids[iid]
            self.bad(f, f"{p}.id", f"id {iid!r} is already used by {other_p}",
                     ID_DUP_PLAIN.format(dish=dish, other=f"\"{other_name}\"" if other_name else "another dish"))
        else:
            ids[iid] = (p, name)
        for k in ("description", "photo", "photo_alt", "hidden_reason"):
            if k in it and not isinstance(it[k], str):
                self.bad(f, f"{p}.{k}", "must be text")
        for k in ("price_on_request", "vegetarian", "photo_rights_ok", "hidden", "confirmed"):
            if k in it and not isinstance(it[k], bool):
                self.bad(f, f"{p}.{k}", "must be true or false", f"{dish}: \"{k}\" must be ticked or unticked.")
        if "gluten_free" in it:
            if f != GLUTEN_FREE_FILE:
                self.bad(f, f"{p}.gluten_free", f"gluten_free is allowed only in {GLUTEN_FREE_FILE} (G2)",
                         f"{dish}: this tag is only for the Dallas menu. Ask your developer.")
            elif not isinstance(it["gluten_free"], bool):
                self.bad(f, f"{p}.gluten_free", "must be true or false",
                         f"{dish}: \"gluten_free\" must be ticked or unticked.")
            elif isinstance(cat, dict) and (cat.get("id") in GLUTEN_FREE_NOT_IN or cat.get("bar") is True):
                # W7c: present at all (true or false) is refused here; the tag is for main-menu food only
                self.bad(f, f"{p}.gluten_free",
                         f"gluten_free is allowed only on main-menu food categories, not in category "
                         f"{cat.get('id')!r} (happy hour, drinks, kids and bar categories never carry it; G2)",
                         f"{dish}: the gluten-free tag is only for dishes on the main food menu, not in "
                         f"\"{cat.get('name') or cat.get('id')}\". Ask your developer.")
        # price shapes (SCOPE F3, BUILD-PLAN 5.2)
        plain = PRICE_PLAIN.format(dish=dish if dish != "A dish" else "This dish")
        variants = it.get("variants", [])
        por = it.get("price_on_request", False)
        if not isinstance(variants, list):
            self.bad(f, f"{p}.variants", "must be a list", plain)
            variants = None
        if "price" not in it:
            self.bad(f, f"{p}.price", "price key is missing (write null when the dish uses variants or price on request)", plain)
        else:
            price = it["price"]
            if price is not None:
                why = self.price_problem(price)
                if why:
                    self.bad(f, f"{p}.price", f"{why}; found {price!r}",
                             f"{dish}: the price must be a number like 12.99 (more than 0, less than 500, "
                             "at most 2 decimals).")
                elif not self.valid_price(price):
                    self.bad(f, f"{p}.price", f"no valid price; found {price!r}", plain)
                elif variants:
                    self.bad(f, f"{p}.variants", "a dish with a single price may not also have variants (set price to null)",
                             f"{dish} has both a price and price options. Keep one of them.")
                elif por is True:
                    self.bad(f, f"{p}.price_on_request", "price_on_request must be false when a price is set")
            elif variants:
                if por is True:
                    self.bad(f, f"{p}.price_on_request", "price_on_request must be false when variants are set")
                for vi, v in enumerate(variants):
                    vp = f"{p}.variants[{vi}]"
                    if not isinstance(v, dict) or set(v) - {"label", "price"}:
                        self.bad(f, vp, "variant must be {\"label\": text, \"price\": number}", plain)
                        continue
                    if not isinstance(v.get("label"), str) or not v["label"].strip():
                        self.bad(f, f"{vp}.label", "variant label must not be empty", f"{dish}: a price option has no name.")
                    if not self.valid_price(v.get("price")):
                        why = self.price_problem(v.get("price")) if v.get("price") not in (None, "", 0) else "variant has no price"
                        self.bad(f, f"{vp}.price", f"{why}; found {v.get('price')!r}", plain)
            elif por is not True:
                self.bad(f, f"{p}.price", "no price: price is null, variants are empty and price_on_request is not true", plain)
        # photo
        photo = it.get("photo", "")
        if isinstance(photo, str) and photo:
            if photo_keys is not None and photo not in photo_keys:
                self.bad(f, f"{p}.photo", f"photo key {photo!r} is not in photos.json",
                         f"{dish}: this photo is not in the photo list. Ask your developer.")
            if it.get("photo_rights_ok") is True and not (isinstance(it.get("photo_alt"), str) and it["photo_alt"].strip()):
                self.bad(f, f"{p}.photo_alt", "a shown photo needs alt text (photo_alt)",
                         f"{dish}: the photo needs a short description for blind guests.")

    # -- catering tray menu (W5b, SCOPE F4 and F9)
    def catering_price_problem(self, v):
        """Why a catering price is bad (None when good): a number above 0 and below 1000, at most 2 decimals."""
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return "price must be a number"
        if not math.isfinite(v) or v <= 0 or v >= CATERING_PRICE_MAX:
            return f"price must be more than 0 and less than {CATERING_PRICE_MAX}"
        if abs(v * 100 - round(v * 100)) >= 1e-6:
            return "price may have at most 2 decimals"
        return None

    def check_catering(self, doc):
        f = "catering.json"
        if not isinstance(doc, dict):
            self.bad(f, "", "must be a JSON object", "The catering menu file is damaged. Ask your developer.")
            return
        for k in sorted(set(doc) - {"_about", "sizes", "terms", "groups"}):
            self.bad(f, k, "unknown field", f"Unknown field \"{k}\" in the catering menu. Ask your developer.")
        sizes = self.need(f, doc, "sizes", "list", "")
        keys = []
        for i, s in enumerate(sizes or []):
            p = f"sizes[{i}]"
            if not isinstance(s, dict) or set(s) - {"key", "label", "serves"}:
                self.bad(f, p, "size must be {\"key\", \"label\", \"serves\"}", "A tray size is not filled in correctly. Ask your developer.")
                continue
            key = self.need(f, s, "key", "str", p)
            self.need(f, s, "label", "str", p)
            if "serves" in s:
                self.need(f, s, "serves", "str", p, allow_empty=True)
            if key is not None:
                if not LOC_RE.match(key):
                    self.bad(f, f"{p}.key", f"size key may hold only lowercase letters, digits and -; found {key!r}")
                elif key in keys:
                    self.bad(f, f"{p}.key", f"size key {key!r} is listed twice", "A tray size is listed twice. Ask your developer.")
                keys.append(key)
        if sizes is not None and not sizes:
            self.bad(f, "sizes", "needs at least one tray size", "The catering menu has no tray sizes. Ask your developer.")
        terms = self.need(f, doc, "terms", "list", "")
        for i, t in enumerate(terms or []):
            if not isinstance(t, str) or not t.strip():
                self.bad(f, f"terms[{i}]", "a term must be non-empty text", "A catering term line is empty. Please fill it in or remove it.")
        groups = self.need(f, doc, "groups", "list", "")
        if groups is not None and not groups:
            self.bad(f, "groups", "needs at least one group", "The catering menu has no dishes. Ask your developer.")
        names = set()
        for gi, g in enumerate(groups or []):
            gp = f"groups[{gi}]"
            if not isinstance(g, dict):
                self.bad(f, gp, "must be a group of fields", "A catering group is not filled in correctly. Ask your developer.")
                continue
            for k in sorted(set(g) - {"name", "note", "unit", "items", "subgroups"}):
                self.bad(f, f"{gp}.{k}", "unknown field", f"Catering: unknown field \"{k}\". Ask your developer.")
            gname = self.need(f, g, "name", "str", gp)
            label = f"\"{gname.strip()}\"" if gname else "A catering group"
            if gname is not None:
                if gname.strip().lower() in names:
                    self.bad(f, f"{gp}.name", f"group name {gname!r} is used twice",
                             f"Catering: the group {label} is listed twice. Please remove one.")
                names.add(gname.strip().lower())
            if "note" in g:
                self.need(f, g, "note", "str", gp, allow_empty=True)
            unit = self.need(f, g, "unit", "str", gp) if "unit" in g else None
            items = self.need(f, g, "items", "list", gp)
            subs = self.need(f, g, "subgroups", "list", gp) if "subgroups" in g else []
            if items is not None and not items and not subs:
                self.bad(f, f"{gp}.items", "a group needs at least one dish", f"Catering: {label} has no dishes.")
            self.check_catering_items(f, f"{gp}.items", items or [], keys, unit, label)
            sub_names = set()
            for si, sg in enumerate(subs or []):
                sp = f"{gp}.subgroups[{si}]"
                if not isinstance(sg, dict) or set(sg) - {"name", "items"}:
                    self.bad(f, sp, "subgroup must be {\"name\", \"items\"}", f"Catering: a part of {label} is not filled in correctly. Ask your developer.")
                    continue
                sname = self.need(f, sg, "name", "str", sp)
                slabel = f"{label} > \"{sname.strip()}\"" if sname else label
                if sname is not None:
                    if sname.strip().lower() in sub_names:
                        self.bad(f, f"{sp}.name", f"subgroup name {sname!r} is used twice in this group",
                                 f"Catering: {slabel} is listed twice. Please remove one.")
                    sub_names.add(sname.strip().lower())
                sitems = self.need(f, sg, "items", "list", sp)
                if sitems is not None and not sitems:
                    self.bad(f, f"{sp}.items", "a subgroup needs at least one dish", f"Catering: {slabel} has no dishes.")
                self.check_catering_items(f, f"{sp}.items", sitems or [], keys, unit, slabel)

    def check_catering_items(self, f, path, items, size_keys, unit, label):
        seen = {}
        for ii, it in enumerate(items):
            p = f"{path}[{ii}]"
            if not isinstance(it, dict):
                self.bad(f, p, "must be a group of fields", f"Catering: a dish in {label} is not filled in correctly. Ask your developer.")
                continue
            for k in sorted(set(it) - {"name", "note", "prices", "price"}):
                self.bad(f, f"{p}.{k}", "unknown field", f"Catering: unknown field \"{k}\" in {label}. Ask your developer.")
            name = it.get("name")
            if not isinstance(name, str) or not name.strip():
                self.bad(f, f"{p}.name", "every dish needs a name", f"Catering: a dish in {label} has no name. Please add its name.")
                dish = f"A dish in {label}"
            else:
                dish = f"\"{name.strip()}\" ({label})"
                low = name.strip().lower()
                if low in seen:
                    self.bad(f, f"{p}.name", f"dish name {name!r} is used twice in this group (also {seen[low]})",
                             f"Catering: \"{name.strip()}\" is listed twice in {label}. Please remove one.")
                else:
                    seen[low] = p
            if "note" in it:
                self.need(f, it, "note", "str", p, allow_empty=True)
            plain = (f"Catering: {dish}: the price must be a number like 75 or 2.49 "
                     f"(more than 0, less than {CATERING_PRICE_MAX}, at most 2 decimals).")
            if unit is not None:      # one price per item ("By Piece")
                if "prices" in it:
                    self.bad(f, f"{p}.prices", "this group has one price per item (\"price\"), not tray prices",
                             f"Catering: {dish} needs one price, not tray prices. Ask your developer.")
                if "price" not in it:
                    self.bad(f, f"{p}.price", "price is missing", f"Catering: {dish} has no price. Add a price or ask your developer.")
                else:
                    why = self.catering_price_problem(it["price"])
                    if why:
                        self.bad(f, f"{p}.price", f"{why}; found {it['price']!r}", plain)
                continue
            if "price" in it:
                self.bad(f, f"{p}.price", "this group has tray prices (\"prices\"), not one price",
                         f"Catering: {dish} needs a price for each tray size. Ask your developer.")
            prices = it.get("prices")
            if not isinstance(prices, dict):
                self.bad(f, f"{p}.prices", "tray prices are missing (one per size)",
                         f"Catering: {dish} has no tray prices. Add a price for each tray size or ask your developer.")
                continue
            if size_keys and set(prices) != set(size_keys):
                self.bad(f, f"{p}.prices", f"needs exactly one price for each size {', '.join(size_keys)}; found {', '.join(prices)}",
                         f"Catering: {dish} needs a price for each tray size.")
            for k, v in prices.items():
                why = self.catering_price_problem(v)
                if why:
                    self.bad(f, f"{p}.prices.{k}", f"{why}; found {v!r}", plain)

    def photo_keys(self, doc):
        if doc is None:
            return None
        entries = doc.get("photos") if isinstance(doc, dict) and isinstance(doc.get("photos"), list) else doc
        if isinstance(entries, list):
            return {e.get("key") for e in entries if isinstance(e, dict)}
        if isinstance(entries, dict):
            return {k for k in entries if not k.startswith("_")}
        self.bad("photos.json", "", "must be a list of photo entries")
        return set()

    def run(self):
        if not self.dir.is_dir():
            self.bad(str(self.dir), "", "data folder does not exist")
            raise DataError(self.problems)
        site = self.read("site.json")
        locations = self.read("locations.json")
        hours = self.read("hours.json")
        photos = self.read("photos.json", required=False)
        catering = self.read("catering.json")
        locs = self.check_locations(locations) if locations is not None else {}
        locs = locs if isinstance(locs, dict) else {}
        if site is not None:
            self.check_site(site, locs)
        if hours is not None:
            self.check_hours(hours, locs)
        keys = self.photo_keys(photos)
        menus = {}
        menu_files = sorted(p.name for p in self.dir.glob("menu-*.json"))
        for loc in locs:
            if f"menu-{loc}.json" not in menu_files:
                self.bad(f"menu-{loc}.json", "", "file is missing", "This menu file is missing. Ask your developer.")
        for name in menu_files:
            loc = name[len("menu-"):-len(".json")]
            doc = self.read(name)
            if doc is None:
                continue
            if locs and loc not in locs:
                self.bad(name, "", f"no location {loc!r} in locations.json")
            self.check_menu(name, doc, loc, keys)
            menus[loc] = doc
        if catering is not None:
            self.check_catering(catering)
        for name, doc in self.docs.items():
            self.scan_text(name, doc)
        if self.problems:
            raise DataError(self.problems)
        # signature ids that point at hidden or missing dishes: warning only (BUILD-PLAN 5.2)
        self.warnings += signature_warnings(site["home"]["signature_ids"], menus, locs,
                                            site["home"].get("signature_pairs") or ())
        menus = copy.deepcopy(menus)
        for m in menus.values():
            for c in m["categories"]:
                c.setdefault("note", "")
                c.setdefault("bar", False)
                for it in c["items"]:
                    for k, v in ITEM_DEFAULTS.items():
                        it.setdefault(k, copy.deepcopy(v))
        catering = copy.deepcopy(catering)
        for g in catering["groups"]:          # optional keys defaulted in memory only
            g.setdefault("note", "")
            g.setdefault("unit", None)
            g.setdefault("subgroups", [])
            for it in g["items"] + [i for s in g["subgroups"] for i in s["items"]]:
                it.setdefault("note", "")
        return {"site": copy.deepcopy(site), "locations": copy.deepcopy(locs), "hours": copy.deepcopy(hours),
                "menus": menus, "photos": copy.deepcopy(photos), "catering": catering,
                "warnings": list(self.warnings)}


SIG_FEWER = "{label} is shown on the home page. It is now {state}, so the home page shows one dish fewer."
SIG_STAYS = "{label} is shown on the home page. It is now hidden, so its plate stays on the home page{rest}."
SIG_UNSURE = ("{label} is shown on the home page. It is now deleted, so the home page shows one dish fewer, "
              "or, if it shared a plate with the other restaurant, that plate stays{rest}.")


def signature_group(loc, item, pairs=()):
    """The plate a home signature dish belongs to: the pair it is listed in (site.json home.signature_pairs),
    else its item id (the same id at both restaurants shares a plate). Never the photo key, so a photo
    that is removed or added does not change how many plates the home page shows."""
    sid = f"{loc}:{item['id']}"
    for pr in pairs or ():
        if isinstance(pr, (list, tuple)) and sid in pr:
            return "pair:" + pr[0]
    return "id:" + item["id"]


def signature_warnings(ids, menus, locations, pairs=()):
    """Plain warnings for home signature ids whose item is hidden or deleted (BUILD-PLAN 5.2).
    The one source of this text: kk/pages.py uses it too, so the build prints each warning once.

    The home page groups visible dishes of both restaurants into one plate by `signature_group`
    (listed pair, else same item id). A hidden dish whose group still has a visible dish keeps its
    plate, which then shows "Not on the (short name) menu". A deleted dish has no category left to
    read: if some plate lacks that restaurant's price it may have been that plate, so the warning
    names both outcomes; otherwise the home page certainly shows one dish fewer. Cocktails never
    share a plate."""
    def find(loc, iid):
        for c in (menus.get(loc) or {}).get("categories", []):
            for it in c.get("items", []):
                if it.get("id") == iid:
                    return it, c
        return None, None

    resolved = []
    for sid in ids:
        loc, iid = sid.split(":", 1)
        item, cat = find(loc, iid)
        resolved.append((sid, loc, item, cat))
    groups = {}                                     # group key -> locations with a visible dish
    for _sid, loc, item, cat in resolved:
        if item is not None and not item.get("hidden") and not cat.get("bar"):
            groups.setdefault(signature_group(loc, item, pairs), set()).add(loc)
    plate_locs = set().union(*groups.values()) if groups else set()

    def short(loc):
        L = locations.get(loc)
        return L.get("short", loc) if isinstance(L, dict) else loc

    def rest(loc, group_locs):
        if loc in group_locs:                       # another dish of the same restaurant fills it
            return ""
        if loc in plate_locs:
            return f" and shows \"Not on the {short(loc)} menu\""
        return f" with no {short(loc)} price"

    out = []
    for sid, loc, item, cat in resolved:
        if item is not None and not item.get("hidden"):
            continue
        if item is None:
            if any(loc not in g for g in groups.values()):
                out.append(SIG_UNSURE.format(label=sid, rest=rest(loc, set())))
            else:
                out.append(SIG_FEWER.format(label=sid, state="deleted"))
            continue
        group = groups.get(signature_group(loc, item, pairs)) if not cat.get("bar") else None
        if group:
            out.append(SIG_STAYS.format(label=item["name"], rest=rest(loc, group)))
        else:
            out.append(SIG_FEWER.format(label=item["name"], state="hidden"))
    return list(dict.fromkeys(out))


def load_all(data_dir, rules_path=RULES_PATH):
    """Return one validated data object, or raise DataError listing every problem."""
    return Validator(data_dir, load_rules(rules_path)).run()


def unconfirmed_counts(data):
    """Visible items with confirmed: false, per location (for placeholders.json price_marks)."""
    return {loc: sum(1 for c in m["categories"] for i in c["items"] if not i["hidden"] and i["confirmed"] is not True)
            for loc, m in data["menus"].items()}


if __name__ == "__main__":
    import sys
    try:
        d = load_all(sys.argv[1] if len(sys.argv) > 1 else TOOLS.parent / "src" / "data")
    except DataError as exc:
        print(exc, file=sys.stderr)
        print("\nIn plain words:\n" + exc.plain_text(), file=sys.stderr)
        sys.exit(1)
    for w in d["warnings"]:
        print("WARNING:", w)
    print("Data OK.", ", ".join(f"{k}: {v} unconfirmed visible items" for k, v in unconfirmed_counts(d).items()))
