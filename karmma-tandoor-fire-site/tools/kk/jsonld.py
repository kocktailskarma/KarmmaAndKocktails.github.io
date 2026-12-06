"""Structured data (W6, SCOPE F7, research seo-5).

Home: one Organization that points to the two restaurants by @id (never two full restaurant copies).
Home Organization sameAs: the brand-wide site.json social links only (R1).
Location page: one Restaurant with @id <domain>/<loc>/#restaurant, alternateName (site.json brand.alternate_name,
R1), url, menu and hasMenu (/menu/<loc>/),
servesCuisine ["Nepali", "Indian"], telephone, address, hasMap (directions link), sameAs (the confirmed
social links of that location), potentialAction OrderAction to its one Toast link, and
openingHoursSpecification only when hours.<loc>.confirmed is true (an owner acceptance of unconfirmed
hours never puts them in search data). Never written: geo, priceRange, ratings, reviews, diet markup.
Every value comes from the data files; nothing is typed here except the fixed cuisine list.
"""
import json

from markupsafe import Markup

from .data import safe_url

CUISINE = ["Nepali", "Indian"]
DAY_NAMES = {"mon": "Monday", "tue": "Tuesday", "wed": "Wednesday", "thu": "Thursday", "fri": "Friday",
             "sat": "Saturday", "sun": "Sunday"}
DAY_ORDER = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def to_markup(obj):
    """JSON for a <script type="application/ld+json"> block: <, > and & escaped as \\u sequences, so
    no data text can close the script element."""
    text = json.dumps(obj, ensure_ascii=False, indent=None, separators=(",", ":"))
    text = text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    return Markup(text)


def domain(data):
    return data["site"]["domain"].rstrip("/")


def org_id(data):
    return domain(data) + "/#organization"


def restaurant_id(data, loc):
    return f"{domain(data)}/{loc}/#restaurant"


def _https(url):
    return safe_url(url, schemes=("https:",), allow_relative=False)


def _phone(L):
    tel = L["tel"]
    return tel[4:] if tel.startswith("tel:") else tel


def opening_hours(H):
    """openingHoursSpecification list from one location's confirmed hours: days with the same times
    share one entry (Google: a closing time after midnight goes in the same entry). Closed days are
    left out. Dated special days become entries valid on that date only."""
    groups = {}
    order = []
    rows = {r["day"]: r for r in H["week"]}
    for d in DAY_ORDER:
        r = rows.get(d)
        if r is None or r.get("closed"):
            continue
        key = (r["open"], r["close"])
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(DAY_NAMES[d])
    out = [{"@type": "OpeningHoursSpecification", "dayOfWeek": groups[k], "opens": k[0], "closes": k[1]}
           for k in order]
    for s in H.get("special_days") or []:
        entry = {"@type": "OpeningHoursSpecification", "validFrom": s["date"], "validThrough": s["date"]}
        if s.get("closed"):
            entry.update(opens="00:00", closes="00:00")
        else:
            entry.update(opens=s["open"], closes=s["close"])
        out.append(entry)
    return out


def restaurant(data, loc):
    L = data["locations"][loc]
    dom = domain(data)
    links = L.get("links") or {}
    menu_url = f"{dom}/menu/{loc}/"
    block = {
        "@context": "https://schema.org",
        "@type": "Restaurant",
        "@id": restaurant_id(data, loc),
        "name": L["name"],
        "url": f"{dom}/{loc}/",
        "menu": menu_url,
        "hasMenu": menu_url,
        "servesCuisine": list(CUISINE),
        "telephone": _phone(L),
        "address": {
            "@type": "PostalAddress",
            "streetAddress": L["street"],
            "addressLocality": L["city"],
            "addressRegion": L["region"],
            "postalCode": L["zip"],
            "addressCountry": "US",
        },
        "parentOrganization": {"@id": org_id(data)},
    }
    # R1 (S4): the Google profiles use the "Karma" spelling; site.json brand.alternate_name holds it
    alt = data["site"]["brand"].get("alternate_name")
    if alt:
        block["alternateName"] = alt
    if links.get("directions"):
        block["hasMap"] = _https(links["directions"])
    same = [_https(links[k]) for k in ("instagram", "facebook") if links.get(k)]
    if same:
        block["sameAs"] = same
    order = _https(L["order_url"])
    block["potentialAction"] = {
        "@type": "OrderAction",
        "target": {
            "@type": "EntryPoint",
            "urlTemplate": order,
            "inLanguage": "en-US",
            "actionPlatform": ["https://schema.org/DesktopWebPlatform", "https://schema.org/MobileWebPlatform"],
        },
    }
    H = data["hours"].get(loc) or {}
    if H.get("confirmed") is True:
        spec = opening_hours(H)
        if spec:
            block["openingHoursSpecification"] = spec
    return block


def organization(data):
    site = data["site"]
    brand = site["brand"]
    dom = domain(data)
    same = []
    # R1 (S4): only the brand-wide links of site.json social; a location's own Instagram or Facebook stays on
    # that location's Restaurant block (sameAs there), never on the Organization
    for url in (site.get("social") or {}).values():
        if url and isinstance(url, str) and url.startswith("https://"):
            u = _https(url)
            if u not in same:
                same.append(u)
    block = {
        "@context": "https://schema.org",
        "@type": "Organization",
        "@id": org_id(data),
        "name": brand["name"],
        "url": dom + "/",
        "subOrganization": [{"@id": restaurant_id(data, loc)} for loc in data["locations"]],
    }
    if brand.get("alternate_name"):
        block["alternateName"] = brand["alternate_name"]
    if same:
        block["sameAs"] = same
    return block


def page_blocks(data, page):
    """Plain dicts for one page (tests read these)."""
    if page.get("template") == "home.html":
        return [organization(data)]
    if page.get("template") == "location.html" and page.get("loc") in data["locations"]:
        return [restaurant(data, page["loc"])]
    return []


def page_jsonld(data, page, mode):
    """JSON-LD blocks for one page, each a markupsafe.Markup of JSON with <, > and & escaped
    (partials/head.html writes them inside <script type="application/ld+json">). The same data in
    both modes; the domain comes from site.json (production refuses a "[domain]" token)."""
    return [to_markup(b) for b in page_blocks(data, page)]
