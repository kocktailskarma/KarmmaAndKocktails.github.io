"""Static menus (W2c, BUILD-PLAN 5.2, 5.3; SCOPE F3, F9).

`menu_context(data, loc, money, preview)` resolves one location's menu in Python, so the template
only gets plain values: the visible categories (hidden items are left out completely), each item's
price parts, the number of visible unconfirmed items (for the ONE menu-level price mark or guest
note, kk.marks.Marks.price_menu) and which sections `?type=drinks` / `?type=happy-hour` scroll to.

Defence in depth (SCOPE A5): a category whose id or name contains "hookah" is never rendered,
even if the data validator ever let one through; the build prints a warning instead.
"""

HOOKAH = "hookah"
TYPE_HAPPY_HOUR = "happy-hour"
TYPE_DRINKS = "drinks"
# G2: only the Dallas menu shows the client-confirmed tag (the data validator allows the field only there)
GLUTEN_FREE_LOC = "dallas"


def is_hookah(cat):
    return any(HOOKAH in str(cat.get(k, "")).lower() for k in ("id", "name"))


def price_view(item, money):
    """How an item's price is shown.

    single:   {"kind": "single", "main": "$10.99"}
    variants: {"kind": "variants", "main": lowest price, "from": True when the prices differ,
               "variants": [{"label": "Chicken", "price": "$19.99"}, ...]}
    ask:      {"kind": "ask", "main": "Ask for price"}  (price_on_request: true)
    """
    variants = item.get("variants") or []
    if variants:
        prices = [v["price"] for v in variants]
        return {"kind": "variants", "main": money(min(prices)), "from": len(set(prices)) > 1,
                "variants": [{"label": v["label"], "price": money(v["price"])} for v in variants]}
    if item.get("price") is not None:
        return {"kind": "single", "main": money(item["price"])}
    return {"kind": "ask", "main": "Ask for price"}


def menu_context(data, loc, money, preview=True):
    """Everything menu-location.html needs for one location.

    Returns {"categories": [...], "count": visible item count, "unconfirmed": visible unconfirmed
    item count, "types": {"drinks": category id, "happy-hour": category id}, "warnings": [...]}.
    Category: {"id", "anchor" ("menu-<id>"), "name", "note", "bar", "number" ("01"), "type"
    ("", "drinks", "happy-hour"), "placeholder" (None or {"placeholder", "blocks_launch"}), "dishes"}.
    ("dishes", not "items": in a template `cat.items` would be the dict method.)
    Item: {"id", "name", "description", "vegetarian", "gluten_free" (Dallas only, G2), "price": price_view(),
    "raw": the data item}. "gluten_free" at the top level: the number of visible tagged items (the legend
    is shown only when it is above 0).
    A category with no visible items shows its placeholder in preview; in production (where a
    placeholder is never printed), and whenever it has no placeholder, it is left out.
    """
    menu = data["menus"][loc]
    short = data["locations"][loc]["short"]
    cats, warnings = [], []
    total = unconfirmed = gf_count = 0
    for cat in menu["categories"]:
        if is_hookah(cat):
            warnings.append(f"The {short} menu has a category \"{cat.get('name') or cat.get('id')}\" about hookah. "
                            "It is not shown: the menu may not have a hookah section (SCOPE A5).")
            continue
        items = []
        for it in cat.get("items", []):
            if it.get("hidden"):
                continue
            if it.get("confirmed") is not True:
                unconfirmed += 1
            gf = loc == GLUTEN_FREE_LOC and it.get("gluten_free") is True
            gf_count += gf
            items.append({"id": it["id"], "name": it["name"], "description": it.get("description", ""),
                          "vegetarian": it.get("vegetarian") is True, "gluten_free": gf,
                          "price": price_view(it, money), "raw": it})
        placeholder = None if items else cat.get("placeholder")
        if not items and not (placeholder and preview):
            continue
        total += len(items)
        cats.append({"id": cat["id"], "anchor": "menu-" + cat["id"], "name": cat["name"],
                     "note": cat.get("note", ""), "bar": cat.get("bar") is True,
                     "number": f"{len(cats) + 1:02d}", "type": "",
                     "placeholder": placeholder, "dishes": items})
    types = {}
    hh = next((c for c in cats if c["id"] == TYPE_HAPPY_HOUR), None)
    if hh:
        types[TYPE_HAPPY_HOUR] = hh
    # drinks: the first bar section that is not happy hour (Dallas: Cocktails), else the section
    # with the id "drinks" (non-alcoholic drinks)
    drinks = next((c for c in cats if c["bar"] and c["id"] != TYPE_HAPPY_HOUR), None) \
        or next((c for c in cats if c["id"] == TYPE_DRINKS), None)
    if drinks:
        types[TYPE_DRINKS] = drinks
    for t, c in types.items():
        c["type"] = (c["type"] + " " + t).strip()
    return {"categories": cats, "count": total, "unconfirmed": unconfirmed, "gluten_free": gf_count,
            "types": {t: c["id"] for t, c in types.items()}, "warnings": warnings}
