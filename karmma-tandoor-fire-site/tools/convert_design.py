"""One-off converter: the approved design's config.js + menu-data.js -> src/data/*.json (W2a).

Kept for audit (BUILD-PLAN 4, 5.4). It is NOT part of the normal build: after the first run the
JSON files are the source of every fact, and item ids written here are data from then on.

    site/.venv/Scripts/python.exe site/tools/convert_design.py [--design <folder>] [--force]

It reads the design files read-only, applies the client's answers (CLIENT-ANSWERS.md and
HANDOVER-2026-12-01.md, as fixed values below), writes the five data files and
docs/CONVERSION-LOG.md, then runs the validator (kk.data.load_all) on the result.
It refuses to overwrite existing data files unless --force is given (ids must stay stable).
"""
import argparse
import json
import re
import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
SITE = TOOLS.parent
DEFAULT_DESIGN = SITE.parent.parent / "karmma-kocktails-designs" / "tandoor-fire"
DATA = SITE / "src" / "data"
LOG = SITE / "docs" / "CONVERSION-LOG.md"

# ---- values from CLIENT-ANSWERS.md / HANDOVER-2026-12-01.md / SCOPE (BUILD-PLAN 5.4) ----
ORDER_URL = {
    # CLIENT-ANSWERS "Dallas Toast link" (11-30), used exactly as sent.
    "dallas": "https://order.toasttab.com/online/karma-kocktails-dallas-3011-gulden-ln-unit-102",
    # Bare link (BUILD-PLAN 5.4, OI-1): CLIENT-ANSWERS records no tested Grapevine string.
    "grapevine": "https://order.toasttab.com/online/teatro-karma-kocktails-120-s-main-st-suite-50",
}
DELIVERY_ON_TOAST = {"dallas": True, "grapevine": False}  # CLIENT-ANSWERS "Dallas delivery"; SCOPE F1 / OI-2
ENQUIRY_EMAIL = {"dallas": "kocktailskarma@gmail.com", "grapevine": "kocktailskarma0@gmail.com"}
LEGAL = {
    "hookah": "Hookah available at Dallas for guests 21 and older. Ask our staff.",
    "alcohol_to_go": "Alcohol to go: 21 and older, valid photo ID required, must be ordered with food.",
    "allergen": "Tell your server or note it in your Toast order if you have a food allergy.",
}
DOMAIN = "https://www.karmmankocktails.com"
HIDE = {("dallas", "Karma Fusion"): "A6: until TABC check"}
DROP_CATEGORY = {("dallas", "hookah"): "A5"}
PRICE_NOTE = " [price: client to confirm]"
# Home page (design index.html "Signature plates" and "From the Dallas cocktail list"), by design name.
SIGNATURE = [
    [("grapevine", "Himalayan Thakali Set"), ("dallas", "Himalayan Thakali Set")],
    [("grapevine", "Steam Momo"), ("dallas", "Steam Momo")],
    [("grapevine", "Sekuwa Set"), ("dallas", "Sekuwa Set")],
    [("grapevine", "Karma's Delight"), ("dallas", "Karma's Delight")],
    [("grapevine", "Butter Chicken"), ("dallas", "Butter Chicken / Shrimp")],
    [("grapevine", "Chicken 65"), ("dallas", "Chicken 65")],
]
SIGNATURE_COCKTAILS = [("dallas", "cocktails", n) for n in
                       ("Himalayan Mule", "Gurkha's Old Fashioned", "Karma Sutra", "Karma Colada")]
DAYS = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"]


class ConvertError(Exception):
    pass


# ------------------------------------------------------------------ tiny JS literal reader
TOKEN_RE = re.compile(r"""
    (?P<ws>\s+)
  | (?P<lcom>//[^\n]*)
  | (?P<bcom>/\*.*?\*/)
  | (?P<str>'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*")
  | (?P<num>-?\d+(?:\.\d+)?)
  | (?P<name>[A-Za-z_$][\w$]*)
  | (?P<punct>[\[\]{}(),:])
  | (?P<other>.)
""", re.S | re.X)


def tokenize(src, line0=1):
    out, i, line = [], 0, line0
    while i < len(src):
        m = TOKEN_RE.match(src, i)
        if not m:
            raise ConvertError(f"Cannot read design text at line {line}: {src[i:i + 30]!r}")
        kind, text = m.lastgroup, m.group(0)
        if kind not in ("ws", "lcom", "bcom"):
            out.append((kind, text, line))
        line += text.count("\n")
        i = m.end()
    return out


def unquote(s):
    body = s[1:-1]
    return re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t"}.get(m.group(1), m.group(1)), body)


class Reader:
    """Reads JS literals: objects, arrays, strings, numbers, true/false/null and I(...) item calls."""

    def __init__(self, tokens):
        self.t, self.i = tokens, 0

    def peek(self):
        return self.t[self.i] if self.i < len(self.t) else (None, None, None)

    def take(self, text=None):
        tok = self.peek()
        if text is not None and tok[1] != text:
            raise ConvertError(f"Expected {text!r} at line {tok[2]}, found {tok[1]!r}")
        self.i += 1
        return tok

    def value(self):
        kind, text, line = self.peek()
        if text == "{":
            self.take("{")
            obj = {"_line": line}
            while self.peek()[1] != "}":
                k = self.take()
                key = unquote(k[1]) if k[0] == "str" else k[1]
                self.take(":")
                obj[key] = self.value()
                if self.peek()[1] == ",":
                    self.take(",")
            self.take("}")
            return obj
        if text == "[":
            self.take("[")
            arr = []
            while self.peek()[1] != "]":
                arr.append(self.value())
                if self.peek()[1] == ",":
                    self.take(",")
            self.take("]")
            return arr
        if kind == "str":
            self.take()
            return unquote(text)
        if kind == "num":
            self.take()
            return float(text) if "." in text else int(text)
        if kind == "name" and text in ("true", "false", "null"):
            self.take()
            return {"true": True, "false": False, "null": None}[text]
        if kind == "name" and text == "I":
            self.take()
            self.take("(")
            args = []
            while self.peek()[1] != ")":
                args.append(self.value())
                if self.peek()[1] == ",":
                    self.take(",")
            self.take(")")
            n, p, d, v, img = (args + [None] * 5)[:5]
            item = {"n": n, "p": p, "_line": line}
            if d:
                item["d"] = d
            if v:
                item["v"] = True
            if img:
                item["img"] = img
            return item
        raise ConvertError(f"Unexpected {text!r} at line {line}")


def read_assignment(src, start_pattern):
    """The literal that follows `start_pattern` (a regex) in src, with its starting line number."""
    m = re.search(start_pattern, src)
    if not m:
        raise ConvertError(f"Design file has no {start_pattern!r}")
    line0 = src.count("\n", 0, m.end()) + 1
    return Reader(tokenize(src[m.end():], line0)).value()


# ------------------------------------------------------------------ helpers
def slug(name):
    s = name.lower().replace("&", " and ").replace("'", "").replace("’", "")
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


def convert_time(t, row):
    h, m = map(int, t.split(":"))
    if h >= 24:
        return f"{h - 24:02d}:{m:02d}", True
    return f"{h:02d}:{m:02d}", False


class Log:
    def __init__(self):
        self.sections = {}

    def add(self, section, line):
        self.sections.setdefault(section, []).append(line)


# ------------------------------------------------------------------ conversion
def convert_menu(loc, cats, log):
    out, ids, null_prices = [], {}, 0
    for cat in cats:
        cid = cat["id"]
        if (loc, cid) in DROP_CATEGORY:
            n_ph = len(re.findall(r"\[[^\]]+\]", cat.get("empty", "")))
            log.add("Dropped", f"Dallas hookah category (id `{cid}`, {len(cat['items'])} items, {n_ph} placeholders): "
                               f"dropped under {DROP_CATEGORY[(loc, cid)]} (design `menu-data.js` lines {cat['_line'] - 1}-{cat['_line']}; "
                               "the comment line above it and the category line).")
            continue
        note = cat.get("note", "")
        if loc == "dallas" and cid == "happy-hour":
            new = "Please drink responsibly."
            log.add("Changed", f"{loc} category `{cid}` note: \"{note}\" -> \"{new}\". The time (4 PM to 7 PM) now lives only in "
                               "`hours.json dallas.happy_hour` (from/to); the days placeholder is `happy_hour.days: []` "
                               "with `confirmed: false` (one source per fact).")
            note = new
        c = {"id": cid, "name": cat["t"], "note": note, "bar": bool(cat.get("bar"))}
        if cat.get("empty"):
            text = cat["empty"].strip()
            if not (text.startswith("[") and text.endswith("]")):
                raise ConvertError(f"{loc} category {cid}: unexpected empty text {text!r}")
            c["placeholder"] = {"placeholder": text[1:-1], "blocks_launch": False}
            log.add("Changed", f"{loc} category `{cid}`: empty-category text {text} kept as a placeholder object "
                               "(`placeholder`, `blocks_launch: false`).")
        items = []
        for it in cat["items"]:
            name = it["n"]
            base = slug(name)
            ids[base] = ids.get(base, 0) + 1
            iid = base if ids[base] == 1 else f"{base}-{ids[base]}"
            if ids[base] > 1:
                log.add("Ids", f"{loc}: \"{name}\" in `{cid}` repeats an earlier id: stored as `{iid}`.")
            desc = it.get("d", "")
            if PRICE_NOTE.strip() in desc:
                new = desc.replace(PRICE_NOTE, "").replace(PRICE_NOTE.strip(), "").strip()
                log.add("Changed", f"{loc} `{iid}` ({name}, design line {it['_line']}): removed \"{PRICE_NOTE.strip()}\" from the "
                                   f"description; the menu-level price mark covers it. Description now \"{new}\".")
                desc = new
            p = it["p"]
            item = {"id": iid, "name": name, "description": desc}
            if isinstance(p, list):
                item["price"] = None
                item["variants"] = [{"label": lab, "price": pr} for lab, pr in p]
                item["price_on_request"] = False
            elif p is None:
                item["price"] = None
                item["variants"] = []
                item["price_on_request"] = True
                null_prices += 1
                log.add("Price on request", f"{loc} `{iid}` ({name}): design price null -> `price_on_request: true`.")
            else:
                item["price"] = p
                item["variants"] = []
                item["price_on_request"] = False
            item.update({"vegetarian": bool(it.get("v")), "photo": it.get("img", ""), "photo_alt": "",
                         "photo_rights_ok": False, "hidden": False, "confirmed": False})
            if (loc, name) in HIDE:
                item["hidden"] = True
                item["hidden_reason"] = HIDE[(loc, name)]
                log.add("Hidden", f"{loc} `{iid}` ({name}): `hidden: true`, `hidden_reason: \"{HIDE[(loc, name)]}\"` (SCOPE A6).")
            items.append(item)
        c["items"] = items
        out.append(c)
    if null_prices == 0:
        log.add("Price on request", f"{loc}: 0 design `null` prices, so 0 items with `price_on_request: true`.")
    return {"location": loc, "categories": out}


def find_id(menu, name, category=None):
    hits = [i["id"] for c in menu["categories"] if category in (None, c["id"]) for i in c["items"] if i["name"] == name]
    if not hits:
        raise ConvertError(f"Signature dish {name!r} not found in {menu['location']}")
    return hits[0]


def convert(design, log):
    cfg = read_assignment((design / "config.js").read_text(encoding="utf-8"), r"window\.KK\s*=\s*")
    menu_src = (design / "menu-data.js").read_text(encoding="utf-8")
    menus_raw = {loc: read_assignment(menu_src, rf"var\s+{loc}\s*=\s*") for loc in ("grapevine", "dallas")}
    menus = {loc: convert_menu(loc, cats, log) for loc, cats in menus_raw.items()}

    locations, hours = {}, {}
    for loc in ("grapevine", "dallas"):
        L = cfg["locations"][loc]
        o = L["order"]
        log.add("Changed", f"{loc} order links: design pickup `{o['pickup']}` / delivery `{o['delivery']}` (provider {o['provider']}) "
                           f"-> one `order_url` `{ORDER_URL[loc]}` (no parameter).")
        log.add("Changed", f"{loc} `delivery_on_toast: {str(DELIVERY_ON_TOAST[loc]).lower()}` (design `deliveryConfirmed: "
                           f"{str(L['deliveryConfirmed']).lower()}`).")
        links = {"reserve": L["reserveUrl"], "directions": L["directionsUrl"], "instagram": L["instagram"],
                 "instagram_handle": L["instagramHandle"]}
        if "facebook" in L:
            links["facebook_name"] = L.get("facebookName", "")
            links["facebook"] = L["facebook"]
        links["gift_card"] = ""
        links["loyalty"] = ""
        locations[loc] = {
            "name": L["name"], "short": L["short"], "area": L["area"], "street": L["street"], "city": L["city"],
            "region": L["region"], "zip": L["zip"], "phone": L["phone"], "tel": "tel:" + L["tel"],
            "order_url": ORDER_URL[loc], "delivery_on_toast": DELIVERY_ON_TOAST[loc],
            "alcohol_to_go_confirmed": False, "alcohol_delivery_confirmed": False,
            "enquiry_email": ENQUIRY_EMAIL[loc], "enquiry_email_confirmed": False,
            "links": links,
        }
        week = []
        for di, (op, cl) in enumerate(L["hours"]):
            o_t, o_next = convert_time(op, di)
            c_t, c_next = convert_time(cl, di)
            if o_next:
                raise ConvertError(f"{loc} {DAYS[di]}: opening time past midnight ({op})")
            week.append({"day": DAYS[di], "closed": False, "open": o_t, "close": c_t, "closes_next_day": c_next})
            if c_next:
                log.add("Times", f"{loc} {DAYS[di]}: close `{cl}` -> `close: \"{c_t}\"`, `closes_next_day: true`.")
        hh = L.get("happyHour")
        if hh:
            happy = {"days": [], "from": hh["from"], "to": hh["to"], "confirmed": False}
            log.add("Times", f"{loc} happy hour {hh['from']} to {hh['to']}: `days: []` (days not printed, HANDOVER), `confirmed: false`.")
        else:
            happy = {"placeholder": "Grapevine happy hour times", "blocks_launch": False}
            log.add("Changed", f"{loc} happy hour: design `null` -> placeholder object (times not received).")
        hours[loc] = {"confirmed": False, "week": week, "special_days": [], "happy_hour": happy}
    log.add("Removed", "Clover: the Dallas `cloveronline.com` order link and the provider word Clover are not carried over "
                       "(Dallas now orders on Toast).")
    log.add("Removed", "`?diningOption=takeout` on the Grapevine pickup link and the separate pickup/delivery links "
                       "(one `order_url` per location; BUILD-PLAN 5.4, 8).")
    log.add("Removed", "Not carried over: `deliveryParam`, `deliveryApps` (all empty), `instagramVerify`, `page`, `key`, the empty "
                       "site-level `email` (replaced by per-location `enquiry_email`), `analytics.endpoint` (now `site.json "
                       "analytics`/`enquiry`), `menuPdf` links (PDFs are W6's job, OI-6), and the `KK_PHOTOS` table "
                       "(photo files and alt text come in `photos.json`, W2b/W2p; items keep only the photo key).")
    log.add("Changed", "Every item: `confirmed: false`, `photo_alt: \"\"`, `photo_rights_ok: false` (W2p approves photos). "
                       "Prices are the design's values unchanged (HANDOVER: Toast dine-in export matches). No conflict fields.")
    log.add("Changed", "Both locations: hours `confirmed: false`, `alcohol_to_go_confirmed: false`, "
                       "`alcohol_delivery_confirmed: false`, `enquiry_email_confirmed: false`; `gift_card`/`loyalty` links empty.")

    sig = []
    for pair in SIGNATURE:
        for loc, name in pair:
            sig.append(f"{loc}:{find_id(menus[loc], name)}")
    for loc, cat, name in SIGNATURE_COCKTAILS:
        sig.append(f"{loc}:{find_id(menus[loc], name, cat)}")

    site = {
        "brand": {"name": cfg["brand"], "alternate_name": cfg["alternateName"], "tagline": cfg["tagline"]},
        "domain": DOMAIN,
        "time_zone": cfg["timeZone"],
        "social": {"instagram": cfg["instagram"], "youtube": cfg["youtube"]},
        "release": {"mode": "preview", "hours_launch_gate": True, "accept_unconfirmed_hours": False,
                    "story_approved": False},
        "legal": dict(LEGAL),
        "analytics": {"enabled": False, "token": ""},
        "enquiry": {"endpoint": ""},
        "home": {"signature_ids": sig},
    }
    return {"site.json": site, "locations.json": locations, "hours.json": hours,
            "menu-grapevine.json": menus["grapevine"], "menu-dallas.json": menus["dallas"]}


def check_kept_text(files):
    """Stop if any kept text contains halal or gluten (BUILD-PLAN 5.4)."""
    bad = []

    def walk(o, path):
        if isinstance(o, dict):
            for k, v in o.items():
                walk(v, f"{path}.{k}")
        elif isinstance(o, list):
            for i, v in enumerate(o):
                walk(v, f"{path}[{i}]")
        elif isinstance(o, str) and re.search(r"halal|gluten", o, re.I):
            bad.append(f"{path}: {o!r}")
    for name, doc in files.items():
        walk(doc, name)
    if bad:
        raise ConvertError("Kept text contains a banned word (halal/gluten):\n  " + "\n  ".join(bad))


def write_log(log, files, design):
    counts = []
    for loc in ("grapevine", "dallas"):
        m = files[f"menu-{loc}.json"]
        n = sum(len(c["items"]) for c in m["categories"])
        hid = sum(1 for c in m["categories"] for i in c["items"] if i["hidden"])
        counts.append(f"- {loc}: {len(m['categories'])} categories, {n} items ({hid} hidden, {n - hid} visible).")
    lines = ["# Conversion log (W2a)", "",
             "Written by `tools/convert_design.py` from the approved Tandoor Fire design (`config.js`, `menu-data.js`, read-only).",
             "Every change the converter made to the design data, and why. Run once; the JSON files are the source from then on.", "",
             "## Result", *counts, ""]
    order = ["Dropped", "Removed", "Changed", "Hidden", "Times", "Price on request", "Ids"]
    for sec in order:
        if sec in log.sections:
            lines += [f"## {sec}", *[f"- {l}" for l in log.sections[sec]], ""]
    LOG.parent.mkdir(parents=True, exist_ok=True)
    LOG.write_text("\n".join(lines), encoding="utf-8")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--design", default=str(DEFAULT_DESIGN))
    ap.add_argument("--force", action="store_true",
                    help="overwrite the existing data files with a fresh conversion of the design. WARNING: every "
                         "later edit of site.json, locations.json, hours.json and the menu files (prices, flags, "
                         "photos, confirmed answers) is lost; only redo the first conversion")
    args = ap.parse_args(argv)
    design = Path(args.design)
    try:
        existing = [n for n in ("site.json", "locations.json", "hours.json", "menu-grapevine.json", "menu-dallas.json")
                    if (DATA / n).exists()]
        if existing and not args.force:
            raise ConvertError(f"Data files already exist ({', '.join(existing)}). The converter runs once; "
                               "use --force only to redo the first conversion.")
        log = Log()
        files = convert(design, log)
        check_kept_text(files)
        DATA.mkdir(parents=True, exist_ok=True)
        for name, doc in files.items():
            (DATA / name).write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        write_log(log, files, design)
        sys.path.insert(0, str(TOOLS))
        from kk.data import load_all, DataError
        try:
            load_all(DATA)
        except DataError as exc:
            raise ConvertError("Converted data does not pass the validator:\n" + str(exc))
    except ConvertError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(f"Wrote {', '.join(files)} to {DATA} and {LOG.name}; validator passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
