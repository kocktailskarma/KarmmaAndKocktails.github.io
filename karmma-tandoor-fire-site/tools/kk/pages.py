"""Page list and page context (BUILD-PLAN 5.1, 5.2, section 6).

Pages come from `src/data/pages.json` (url, template, title, description, indexable). A page is
built only when `src/templates/pages/<template>` exists. Everything an owner can delete or hide
(menu items used on the home page, happy-hour items) is resolved here in Python, so a template
only ever receives resolved values, never a raw id.
"""
import datetime
import json
import re
from html.parser import HTMLParser
from pathlib import Path

from . import menu as menu_mod
from .data import safe_url, signature_group, signature_warnings

# R1: the production guest note next to happy hour prices (grids and the location FAQ). Bar drinks are not sold
# on Toast (no alcohol to go), so unlike the menu pages' note (kk/marks.PRICE_NOTE_TEXT) it does not name Toast.
HH_PRICE_NOTE = "Prices can change."

NUMBER_WORDS = ["No", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten",
                "Eleven", "Twelve"]


class PagesError(Exception):
    pass


# ------------------------------------------------------------------ page list
SHEET_NAME = re.compile(r"^[a-z0-9][a-z0-9-]*\.css$")


def load_pages(path):
    p = Path(path)
    try:
        doc = json.loads(p.read_text(encoding="utf-8-sig"))   # W7c: a UTF-8 BOM is accepted
    except (OSError, ValueError) as exc:
        raise PagesError(f"pages.json: cannot read ({exc})")
    pages = doc.get("pages") if isinstance(doc, dict) else None
    if not isinstance(pages, list) or not pages:
        raise PagesError("pages.json: needs a non-empty \"pages\" list")
    css_dir = p.resolve().parent.parent / "static" / "css"   # src/data/pages.json -> src/static/css
    seen = set()
    for i, pg in enumerate(pages):
        where = f"pages.json > pages[{i}]"
        if not isinstance(pg, dict):
            raise PagesError(f"{where}: must be a group of fields")
        for k in ("url", "template", "title", "description"):
            if not isinstance(pg.get(k), str) or not pg[k].strip():
                raise PagesError(f"{where}: \"{k}\" must be non-empty text")
        if not isinstance(pg.get("indexable"), bool):
            raise PagesError(f"{where}: \"indexable\" must be true or false")
        url = pg["url"]
        if not re.fullmatch(r"/(?:[a-z0-9-]+/)*(?:[a-z0-9-]+\.html)?", url):
            raise PagesError(f"{where}: url {url!r} must be a folder URL like /dallas/ (or /404.html)")
        if url in seen:
            raise PagesError(f"{where}: url {url!r} is listed twice")
        seen.add(url)
        if "<" in pg["title"] + pg["description"] or ">" in pg["title"] + pg["description"]:
            raise PagesError(f"{where}: title and description are plain text (no < or >)")
        if "css" in pg:
            # W7c: the page's own style sheets: a list of file names that exist in src/static/css
            css = pg["css"]
            if not isinstance(css, list):
                raise PagesError(f"{where}: \"css\" must be a list of style sheet file names")
            for name in css:
                if not isinstance(name, str) or not SHEET_NAME.match(name):
                    raise PagesError(f"{where}: \"css\" entry {name!r} must be a lower-case file name like menu.css")
                if not (css_dir / name).is_file():
                    raise PagesError(f"{where}: \"css\" entry {name!r} is not a file in src/static/css")
    doc["_templates_dir"] = str(p.resolve().parent.parent / "templates")   # for built_url()
    return doc


def out_path(url):
    """'/' -> index.html, '/dallas/' -> dallas/index.html, '/404.html' -> 404.html."""
    if url.endswith("/"):
        return (url.strip("/") + "/index.html").lstrip("/")
    return url.lstrip("/")


def buildable(pages_doc, templates_dir):
    return [pg for pg in pages_doc["pages"] if (Path(templates_dir) / "pages" / pg["template"]).is_file()]


# ------------------------------------------------------------------ menu lookups
def find_item(data, loc, iid):
    for cat in data["menus"].get(loc, {}).get("categories", []):
        for it in cat["items"]:
            if it.get("id") == iid:
                return it, cat
    return None, None


def price_parts(item, money):
    """{'from': bool, 'main': '$24.99', 'opts': 'Chicken $24.99 · Lamb $24.99'} from the data."""
    if item.get("variants"):
        prices = [v["price"] for v in item["variants"]]
        same = len(set(prices)) == 1
        return {"from": not same, "main": money(min(prices)),
                "opts": " · ".join(f"{v['label']} {money(v['price'])}" for v in item["variants"])}
    if item.get("price") is not None:
        return {"from": False, "main": money(item["price"]), "opts": ""}
    return {"from": False, "main": "Ask for price", "opts": ""}


def resolve_signature(data, money):
    """Home signature dishes and cocktails from site.json home.signature_ids.
    Missing or hidden ids are skipped; the plain warnings come from data.signature_warnings (the
    same text kk/data.py reports, so build.py prints each once). Plates of both locations in the same
    group (data.signature_group: a pair listed in home.signature_pairs, else the same item id; never
    the photo key) become one card with a price per location. Items of bar categories become the
    cocktail list. Returns (plates, cocktails, warnings, unconfirmed); W7b: `unconfirmed` is the set of
    location keys with an unconfirmed shown item (empty = all confirmed), so the home price note shows only
    with that location's prices."""
    ids = data["site"]["home"]["signature_ids"]
    pairs = data["site"]["home"].get("signature_pairs") or ()
    warnings = signature_warnings(ids, data["menus"], data["locations"], pairs)
    plates, cocktails, by_group = [], [], {}
    unconfirmed = set()
    for sid in ids:
        loc, iid = sid.split(":", 1)
        item, cat = find_item(data, loc, iid)
        if item is None or item.get("hidden"):
            continue
        if item.get("confirmed") is not True:
            unconfirmed.add(loc)
        if cat.get("bar"):
            cocktails.append({"loc": loc, "name": item["name"], "description": item.get("description", ""),
                              "price": price_parts(item, money)})
            continue
        group = signature_group(loc, item, pairs)
        card = by_group.get(group)
        if card is None:
            card = {"name": item["name"], "kicker": cat["name"], "description": item.get("description", ""),
                    "photo_item": None, "prices": {}}
            by_group[group] = card
            plates.append(card)
        if not card["description"] and item.get("description"):
            card["description"] = item["description"]
        if card["photo_item"] is None and item.get("photo"):
            card["photo_item"] = item
        card["prices"][loc] = price_parts(item, money)
    for n, card in enumerate(plates, 1):
        card["number"] = f"{n:02d}"
    return plates, cocktails, warnings, unconfirmed


def happy_hour(data, loc, grid_conf, money, fmt_short):
    """Happy hour box for one location: placeholder, or times + days + price grid from the menu."""
    hh = data["hours"][loc]["happy_hour"]
    if "placeholder" in hh:
        return {"placeholder": hh["placeholder"], "blocks_launch": hh["blocks_launch"]}
    names = {"sun": "Sunday", "mon": "Monday", "tue": "Tuesday", "wed": "Wednesday", "thu": "Thursday",
             "fri": "Friday", "sat": "Saturday"}
    grid = []
    for g in grid_conf.get(loc, []):
        prices = []
        for iid in g["items"]:
            item, _ = find_item(data, loc, iid)
            if item is None or item.get("hidden"):
                continue
            if g.get("variant"):
                prices += [v["price"] for v in item.get("variants", []) if v["label"] == g["variant"]]
            elif item.get("price") is not None:
                prices.append(item["price"])
            else:
                prices += [v["price"] for v in item.get("variants", [])]
        if prices:
            low = min(prices)
            grid.append({"label": g["label"], "price": money(low), "from": len(set(prices)) > 1})
    # D2: all seven days read "every day" (lower case inside a sentence; days_cap starts a line).
    if hh["days"] and set(hh["days"]) == set(names):
        days, days_cap = "every day", "Every day"
    elif set(hh["days"]) == {"mon", "tue", "wed", "thu"}:
        days = days_cap = "Monday to Thursday"     # 12-03 owner: happy hour is Monday to Thursday at both restaurants
    else:
        days = days_cap = ", ".join(names[d] for d in hh["days"])
    note = (hh.get("note") or "").strip()
    # W7b: `days` holds the days only; `menu_line` is the menu's in-sentence wording ("Happy hour 4 PM to
    # 7 PM, {{ menu_line }}."), the days plus the note with its end punctuation (. ! ?) trimmed, because the
    # line adds its own full stop: "every day. In December: Friday and Saturday only". Every box and FAQ
    # prints `days_cap` + `note`.
    menu_line = f"{days}. {note.rstrip('.!?').rstrip()}" if days and note else days
    return {"placeholder": None, "time": f"{fmt_short(hh['from'])} to {fmt_short(hh['to'])}",
            "days": days, "days_cap": days_cap, "note": note, "menu_line": menu_line, "grid": grid,
            # W7b (G1): False while any visible item behind the grid is unconfirmed: the price mark shows with it
            "grid_confirmed": grid_confirmed(data, loc, grid_conf)}


def bar_menu_locs(data):
    """W7b: location keys (locations.json order) whose online menu has a bar category with a visible item."""
    out = []
    for loc in data["locations"]:
        cats = data["menus"].get(loc, {}).get("categories", [])
        if any(c.get("bar") and any(not it.get("hidden") for it in c.get("items", [])) for c in cats):
            out.append(loc)
    return out


def location_copy(pages_doc, loc):
    c = (pages_doc.get("location_copy") or {}).get(loc)
    if not isinstance(c, dict):
        raise PagesError(f"pages.json > location_copy.{loc} is missing")
    park = c.get("parking") or {}
    if park.get("link"):
        safe_url(park["link"], schemes=("https:",), allow_relative=False)
    for k, v in list(c.items()) + list(park.items()):
        if isinstance(v, str) and ("<" in v or ">" in v):
            raise PagesError(f"pages.json > location_copy.{loc}.{k}: plain text only")
    return c


def hh_sentence(hh):
    """'with $9 bites, $8 cocktails, ... and $5 imported beer' from the resolved grid."""
    parts = [f"{'from ' if g['from'] else ''}{g['price']} {g['label'].lower()}" for g in hh["grid"]]
    if not parts:
        return ""
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


def number_word(n):
    return NUMBER_WORDS[n] if 0 <= n < len(NUMBER_WORDS) else str(n)


def nav_items():
    return [("/menu/", "Menu", ""), ("/#locations", "Locations", ""), ("/#bar", "Happy Hour", ""),
            ("/catering/", "Catering and Events", ""), ("/#story", "About", "nav-wide"),
            ("/#contact", "Contact", "nav-wide")]


def page_context(data, pages_doc, mode, page, money, fmt_short):
    """Everything one page template receives (all owner-editable values already resolved)."""
    site = data["site"]
    locs = data["locations"]
    grid_conf = pages_doc.get("happy_hour_grid") or {}
    # W4b: the locations whose own links.gift_card is set (one gift card button each; no loyalty link)
    gift_locs = [k for k, L in locs.items() if (L.get("links") or {}).get("gift_card")]
    ctx = {
        "site": site, "locations": locs, "loc_keys": list(locs), "mode": mode,
        "preview": mode == "preview", "page": page, "nav": nav_items(),
        "year": datetime.date.today().year,
        "noindex": mode == "preview" or not page["indexable"],
        "gift_locs": gift_locs, "gift_shown": bool(gift_locs),
        "happy": {loc: happy_hour(data, loc, grid_conf, money, fmt_short) for loc in locs},
        "emails": [(k, L) for k, L in locs.items() if L.get("enquiry_email")],
        "page_loc": page.get("loc", ""),
        "hh_price_note": HH_PRICE_NOTE,
    }
    # W7b: per location, does an hours block print the times (same rule as kk/hours.HoursRenderer.show_times)?
    ctx["hours_times_shown"] = {loc: data["hours"][loc]["confirmed"] is True or mode == "preview"
                                or site["release"]["accept_unconfirmed_hours"] is True for loc in locs}
    ctx["hh_sentence"] = {loc: (hh_sentence(h) if not h["placeholder"] else "") for loc, h in ctx["happy"].items()}
    if page.get("loc"):
        loc = page["loc"]
        if loc not in locs:
            raise PagesError(f"pages.json: page {page['url']} names unknown location {loc!r}")
        ctx.update(loc_key=loc, loc=locs[loc], copy=location_copy(pages_doc, loc),
                   other=[(k, L) for k, L in locs.items() if k != loc],
                   hookah_loc=HOOKAH_LOCATION)   # legal-notes.html: the A5 hookah line, Dallas only
    # W3c: /about/ link (header "About" and the home teaser), '' until about.html exists
    ctx["about_url"] = built_url(pages_doc, ABOUT)
    if page["template"] == ABOUT or (page["template"] == "home.html" and ctx["about_url"]):
        ctx["story"] = load_story(story_path(pages_doc))
    if page["template"] == "home.html":
        plates, cocktails, warnings, unconfirmed = resolve_signature(data, money)
        ctx.update(plates=plates, cocktails=cocktails, signature_warnings=warnings,
                   signature_unconfirmed=unconfirmed, plates_word=number_word(len(plates)),
                   cocktail_loc=(locs[cocktails[0]["loc"]]["short"] if cocktails else ""),
                   bar_menu_locs=bar_menu_locs(data),
                   plates_locs=[k for k in locs if any(k in c["prices"] for c in plates)])
    if page["template"] == MENU_LOCATION:
        if not page.get("loc"):
            raise PagesError(f"pages.json: menu page {page['url']} needs a \"loc\"")
        m = menu_mod.menu_context(data, page["loc"], money, preview=ctx["preview"])
        # W7c: no `canonical` value here (head.html writes the canonical link from site.domain + page.url)
        ctx.update(menu=m, menu_warnings=m["warnings"], menu_pages=menu_pages(pages_doc),
                   copy=dict(ctx["copy"], hero_photo=""))   # no location hero photo (or its preload) on a menu
    elif page["template"] in (MENU_CHOOSER, MENU_PRINT):
        ctx.update(menu_pages=menu_pages(pages_doc))
    if page["template"] == CATERING:
        ctx["catering"] = catering_context(data, money)
    # W3b: links to the new pages, each '' until its template exists (footer, contact, 404, ...)
    ctx["page_links"] = {k: built_url(pages_doc, tpl) for k, tpl in NEW_PAGES.items()}
    if page["template"] == HAPPY_HOUR:
        ctx["hh_grid_ok"] = {loc: grid_confirmed(data, loc, grid_conf) for loc in locs}
    if page["template"] == PRIVACY:
        ctx["entities"] = legal_entities(site, locs)
    return ctx


ABOUT = "about.html"


def story_path(pages_doc):
    """src/content/story.html, next to src/templates/ (where pages.json found the templates)."""
    tdir = pages_doc.get("_templates_dir")
    if not tdir:
        raise PagesError("pages.json: templates folder unknown, cannot find src/content/story.html")
    return Path(tdir).parent / "content" / "story.html"


class _StoryParser(HTMLParser):
    """Reads story.html: one <h2>, then <p> paragraphs; only <em> inside them; no attributes.
    Text is kept as plain text and escaped again when written, so nothing in the file is trusted."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks = []        # [(tag, [(is_em, text), ...])]
        self.cur = None
        self.em = False
        self.problems = []

    def handle_starttag(self, tag, attrs):
        line = self.getpos()[0]
        if attrs:
            self.problems.append(f"line {line}: <{tag}> may not carry attributes")
        if tag in ("h2", "p"):
            if self.cur is not None:
                self.problems.append(f"line {line}: <{tag}> inside another block")
                return
            self.cur = (tag, [])
        elif tag == "em":
            if self.cur is None or self.em:
                self.problems.append(f"line {line}: <em> only inside a heading or paragraph")
            self.em = True
        else:
            self.problems.append(f"line {line}: <{tag}> is not allowed (only h2, p, em)")

    def handle_endtag(self, tag):
        line = self.getpos()[0]
        if tag == "em":
            if not self.em:
                self.problems.append(f"line {line}: </em> without an open <em>")   # W7c: stray closing tag
            self.em = False
        elif tag in ("h2", "p") and self.cur is not None and self.cur[0] == tag:
            if self.em:                       # W7c: italics never run on into the next block
                self.problems.append(f"line {line}: <em> is not closed before </{tag}>")
                self.em = False
            if not "".join(s for _, s in self.cur[1]).strip():
                self.problems.append(f"line {line}: empty <{tag}>")              # W7c: no empty heading or paragraph
            self.blocks.append(self.cur)
            self.cur = None
        elif tag in ("h2", "p"):
            self.problems.append(f"line {line}: </{tag}> without an open <{tag}>")   # W7c: stray closing tag
        else:
            self.problems.append(f"line {line}: </{tag}> is not allowed (only h2, p, em)")

    def handle_data(self, data):
        if self.cur is None:
            if data.strip():
                self.problems.append(f"line {self.getpos()[0]}: text outside a heading or paragraph")
            return
        self.cur[1].append((self.em, data))


def load_story(path):
    """{'heading': Markup, 'paras': [Markup, ...], 'lede': Markup, 'words': n} from story.html.
    Fails the build (PagesError) on a missing file or anything outside the allowed format."""
    from markupsafe import Markup, escape
    p = Path(path)
    try:
        text = p.read_text(encoding="utf-8")
    except OSError as exc:
        raise PagesError(f"src/content/story.html: cannot read ({exc})")
    parser = _StoryParser()
    parser.feed(text)
    parser.close()
    if parser.cur is not None:
        parser.problems.append(f"<{parser.cur[0]}> is not closed")
    tags = [t for t, _ in parser.blocks]
    if not tags or tags[0] != "h2" or tags.count("h2") != 1 or len(tags) < 2:
        parser.problems.append("needs exactly one <h2> first, then at least one <p>")
    if parser.problems:
        raise PagesError("src/content/story.html: " + "; ".join(parser.problems))

    def html(parts):
        out = Markup("")
        for is_em, s in parts:
            s = re.sub(r"\s+", " ", s)
            out += Markup("<em>{}</em>").format(s) if is_em else escape(s)
        return Markup(str(out).strip())
    heading = html(parser.blocks[0][1])
    paras = [html(parts) for _, parts in parser.blocks[1:]]
    words = sum(len("".join(s for _, s in parts).split()) for _, parts in parser.blocks[1:])
    return {"heading": heading, "paras": paras, "lede": paras[0], "words": words}


HAPPY_HOUR = "happy-hour.html"
PRIVACY = "privacy.html"
NEW_PAGES = {"happy_hour": HAPPY_HOUR, "private_events": "private-events.html", "contact": "contact.html",
             "reserve": "reserve.html", "privacy": PRIVACY, "accessibility": "accessibility.html"}


def grid_confirmed(data, loc, grid_conf):
    """True when every visible menu item behind a location's happy-hour price grid is confirmed, so
    the /happy-hour/ page may print the grid; otherwise it shows the time, days and menu link only."""
    found = False
    for g in grid_conf.get(loc, []):
        for iid in g["items"]:
            item, _ = find_item(data, loc, iid)
            if item is None or item.get("hidden"):
                continue
            found = True
            if item.get("confirmed") is not True:
                return False
    return found


def grid_problems(data, pages_doc):
    """W7c (G1 follow-up): plain messages for happy-hour grid entries (pages.json happy_hour_grid) that point at
    no menu item of their location, or at a price option the item does not have. Such an entry is left out of
    the grid without a word, so build.py prints these as warnings in preview and refuses a production build."""
    out = []
    for loc, rows in (pages_doc.get("happy_hour_grid") or {}).items():
        L = data["locations"].get(loc)
        if not isinstance(L, dict):
            out.append(f"pages.json happy_hour_grid: {loc!r} is not a location in locations.json.")
            continue
        for g in rows if isinstance(rows, list) else []:
            for iid in g.get("items", []) if isinstance(g, dict) else []:
                item, _ = find_item(data, loc, iid)
                if item is None:
                    out.append(f"Happy hour grid ({L['short']}, \"{g.get('label')}\"): no dish or drink with id "
                               f"{iid!r} on the {L['short']} menu, so it is left out of the happy hour prices "
                               "(pages.json happy_hour_grid).")
                elif g.get("variant") and not any(v.get("label") == g["variant"] for v in item.get("variants") or []):
                    out.append(f"Happy hour grid ({L['short']}, \"{g.get('label')}\"): {item.get('name') or iid} has no "
                               f"price option {g['variant']!r}, so it is left out of the happy hour prices "
                               "(pages.json happy_hour_grid).")
    return out


def legal_entities(site, locs):
    """[(loc key, location short name, legal name or '')] in locations.json order, from site.json
    legal.entities (validated in kk/data.py). '' means the privacy page shows the placeholder."""
    names = {e["location"]: e["name"] for e in (site["legal"].get("entities") or [])}
    return [(k, L["short"], names.get(k, "")) for k, L in locs.items()]


CATERING = "catering.html"


def catering_context(data, money):
    """The catering tray menu (W5b) resolved from src/data/catering.json, so the template holds no
    dish name and no price. Prices are written with the menus' money helper.

    Returns {"sizes": [{"label", "serves"}], "terms": [...], "groups": [group]}.
    Group: {"anchor", "name", "note", "unit" (None for tray prices, else the printed word such as
    "By Piece"), "rows": [row], "parts": [{"name", "rows"}]}. Row: {"name", "note", "prices": one
    text per size (tray groups) or one text (unit groups)}. "rows", not "items": in a template
    `group.items` would be the dict method.
    """
    cat = data["catering"]
    keys = [s["key"] for s in cat["sizes"]]

    def rows(items, unit):
        return [{"name": it["name"], "note": it.get("note", ""),
                 "prices": [money(it["price"])] if unit is not None else [money(it["prices"][k]) for k in keys]}
                for it in items]
    groups = []
    for n, g in enumerate(cat["groups"], 1):
        unit = g.get("unit")
        groups.append({"anchor": f"trays-{n:02d}", "name": g["name"], "note": g.get("note", ""), "unit": unit,
                       "rows": rows(g["items"], unit),
                       "parts": [{"name": s["name"], "rows": rows(s["items"], unit)} for s in g.get("subgroups", [])]})
    return {"sizes": [{"label": s["label"], "serves": s.get("serves", "")} for s in cat["sizes"]],
            "terms": list(cat["terms"]), "groups": groups}


HOOKAH_LOCATION = "dallas"   # SCOPE A5: the one hookah line appears on Dallas content only


def built_url(pages_doc, template):
    """URL of the listed page that uses `template`, when that template exists next to pages.json
    (src/data/pages.json -> src/templates/pages/); '' otherwise, so no link points to a page that
    is not built yet."""
    tdir = pages_doc.get("_templates_dir")
    for pg in pages_doc["pages"]:
        if pg["template"] == template and tdir and (Path(tdir) / "pages" / template).is_file():
            return pg["url"]
    return ""


MENU_LOCATION = "menu-location.html"
MENU_CHOOSER = "menu-chooser.html"
MENU_PRINT = "menu-print.html"


def menu_pages(pages_doc):
    """[(loc, url)] of the location menu pages listed in pages.json, in their listed order."""
    return [(pg["loc"], pg["url"]) for pg in pages_doc["pages"] if pg["template"] == MENU_LOCATION and pg.get("loc")]
