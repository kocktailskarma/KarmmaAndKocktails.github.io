"""Opening hours: static text, past-midnight closing and the hours rule (SCOPE F2, BUILD-PLAN 5.3).

One helper, `HoursRenderer.block(loc, style)`, writes every hours block on every page (location,
home, contact, order, footer), so later cards inherit the rule:
- preview: the times, plus the "[hours to confirm]" mark while `hours.<loc>.confirmed` is false;
- production, unconfirmed: the neutral line "Hours being confirmed. Call (phone)." with the
  location's tel: link in place of the times (times only when `release.accept_unconfirmed_hours`
  is true), and never a mark;
- confirmed: the times, no mark.
Times are HH:MM, 24 hours, Central Time; `closes_next_day` marks a close after midnight.
"""
from datetime import timedelta

from markupsafe import Markup

from .data import safe_url

DAYS = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"]
SHOW_ORDER = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
SHORT = {"sun": "Sun", "mon": "Mon", "tue": "Tue", "wed": "Wed", "thu": "Thu", "fri": "Fri", "sat": "Sat"}
LONG = {"sun": "Sunday", "mon": "Monday", "tue": "Tuesday", "wed": "Wednesday", "thu": "Thursday",
        "fri": "Friday", "sat": "Saturday"}
NEUTRAL = "Hours being confirmed. Call {phone}."


def minutes(hhmm):
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def fmt_short(hhmm):
    """'11:00' -> '11 AM', '00:00' -> '12 AM', '16:30' -> '4:30 PM'."""
    m = minutes(hhmm) % 1440
    h, mm = divmod(m, 60)
    ap = "PM" if h >= 12 else "AM"
    h12 = 12 if h % 12 == 0 else h % 12
    return f"{h12} {ap}" if mm == 0 else f"{h12}:{mm:02d} {ap}"


def fmt_long(hhmm):
    """'11:00' -> '11:00 AM' (the design's per-day rows)."""
    m = minutes(hhmm) % 1440
    h, mm = divmod(m, 60)
    ap = "PM" if h >= 12 else "AM"
    h12 = 12 if h % 12 == 0 else h % 12
    return f"{h12}:{mm:02d} {ap}"


def span(row):
    """(open_min, close_min) with close past 1440 when it closes the next day; None when closed."""
    if row.get("closed"):
        return None
    o, c = minutes(row["open"]), minutes(row["close"])
    if row.get("closes_next_day"):
        c += 1440
    return o, c


def day_short(row):
    if row.get("closed"):
        return "Closed"
    return f"{fmt_short(row['open'])}–{fmt_short(row['close'])}"


def day_long(row):
    if row.get("closed"):
        return "Closed"
    return f"{fmt_long(row['open'])} to {fmt_long(row['close'])}"


def by_day(week):
    return {r["day"]: r for r in week}


def grouped(week):
    """[('Mon–Thu', '11 AM–12 AM'), ('Fri–Sat', ...), ('Sun', ...)], Monday first."""
    rows, out = by_day(week), []
    for d in SHOW_ORDER:
        t = day_short(rows[d])
        if out and out[-1][2] == t:
            out[-1][1] = d
        else:
            out.append([d, None, t])
    return [(SHORT[a] + (f"–{SHORT[b]}" if b else ""), t) for a, b, t in out]


def per_day(week):
    rows = by_day(week)
    return [(LONG[d], day_long(rows[d])) for d in SHOW_ORDER]


def js_week(week):
    """Rows for kk-data.js, Sunday first: {open, close} in minutes (close may pass 1440) or null."""
    rows = by_day(week)
    out = []
    for d in DAYS:
        s = span(rows[d])
        out.append(None if s is None else {"open": s[0], "close": s[1]})
    return out


def gate_problems(data):
    """Production launch gate for hours (SCOPE F2): only while release.hours_launch_gate is true
    and the owner has not accepted unconfirmed hours."""
    rel = data["site"]["release"]
    if not rel["hours_launch_gate"] or rel["accept_unconfirmed_hours"]:
        return []
    out = []
    for loc, L in data["locations"].items():
        if data["hours"][loc]["confirmed"] is not True:
            out.append(f"Hours of {L['short']} are not confirmed (hours.json {loc}.confirmed is false; "
                       "the launch gate release.hours_launch_gate is on).")
    return out


def fmt_min(m):
    """Minutes (may pass 1440) -> '2:00 AM', the same text as status.js fmtMin."""
    m %= 1440
    h, mm = divmod(m, 60)
    ap = "PM" if h >= 12 else "AM"
    h12 = 12 if h % 12 == 0 else h % 12
    return f"{h12}:{mm:02d} {ap}"


def hours_on(H, day):
    """(open, close) minutes for one calendar date (a special day wins over the weekly row), or None."""
    iso = day.isoformat()
    for s in H.get("special_days") or []:
        if s.get("date") == iso:
            return span(s)
    return span(by_day(H["week"])[DAYS[(day.weekday() + 1) % 7]])


def live_status(data, loc, central):
    """The status line that status.js shows (W1a, SCOPE F2); shared cases in tests/test_status_cases.json.

    `central` is a datetime already in Central Time (only its date, hour and minute are read).
    Unconfirmed hours give the neutral line in every mode, whatever release.accept_unconfirmed_hours or
    release.hours_launch_gate say. Returns {"state", "text"} (+ "tel" for the neutral line)."""
    L, H = data["locations"][loc], data["hours"][loc]
    if H["confirmed"] is not True:
        return {"state": "neutral", "text": NEUTRAL.format(phone=L["phone"]), "tel": safe_url(L["tel"])}
    d, now = central.date(), central.hour * 60 + central.minute

    def opened(left, close):
        if left <= 60:
            return {"state": "soon", "text": f"Closing soon · closes at {fmt_min(close)}"}
        return {"state": "open", "text": f"Open now · until {fmt_min(close)}"}

    prev, today = hours_on(H, d - timedelta(days=1)), hours_on(H, d)
    if prev and prev[1] > 1440 and now < prev[1] - 1440:
        return opened(prev[1] - 1440 - now, prev[1])
    if today and today[0] <= now < today[1]:
        return opened(today[1] - now, today[1])
    if today and now < today[0]:
        return {"state": "closed", "text": f"Closed now · opens today at {fmt_min(today[0])}"}
    for i in range(1, 8):
        day = d + timedelta(days=i)
        h = hours_on(H, day)
        if h:
            when = "tomorrow" if i == 1 else LONG[DAYS[(day.weekday() + 1) % 7]]
            return {"state": "closed", "text": f"Closed now · opens {when} at {fmt_min(h[0])}"}
    return {"state": "closed", "text": "Closed"}


class HoursRenderer:
    def __init__(self, data, mode, marks):
        self.data, self.mode, self.marks = data, mode, marks
        self.rendered = []   # (loc, style) of every block written

    def confirmed(self, loc):
        return self.data["hours"][loc]["confirmed"] is True

    def show_times(self, loc):
        if self.confirmed(loc) or self.mode == "preview":
            return True
        return self.data["site"]["release"]["accept_unconfirmed_hours"] is True

    def neutral(self, loc, cls="hours-neutral", tag="p"):
        L = self.data["locations"][loc]
        tel = safe_url(L["tel"])
        return Markup('<{tag} class="{cls}" data-loc="{loc}">Hours being confirmed. Call '
                      '<a href="{tel}">{phone}</a>.</{tag}>').format(
            tag=Markup(tag), cls=cls, loc=loc, tel=tel, phone=L["phone"])

    def mark(self, loc):
        if self.mode == "preview" and not self.confirmed(loc):
            return self.marks.hours(loc)
        return Markup("")

    def block(self, loc, style="list"):
        """Every hours block on every page. style: 'list' (compact footer list), 'table' (home
        location cards), 'rows' (location page, one row per day)."""
        if style not in ("list", "table", "rows"):
            raise ValueError(f"unknown hours style {style!r}")
        self.rendered.append((loc, style))
        if not self.show_times(loc):
            return self.neutral(loc)
        H = self.data["hours"][loc]
        L = self.data["locations"][loc]
        mark = self.mark(loc)
        if style == "list":
            items = Markup("").join(Markup("<li><span>{}</span> {}</li>").format(a, b) for a, b in grouped(H["week"]))
            if mark:
                items += Markup('<li class="hours-mark">{}</li>').format(mark)
            return Markup('<ul class="footer__hours">{}</ul>').format(items)
        if style == "table":
            body = Markup("").join(Markup('<tr><th scope="row">{}</th><td>{}</td></tr>').format(a, b)
                                   for a, b in per_day(H["week"]))
            cap = Markup("Opening hours, {}").format(L["short"])
            if mark:
                cap += Markup(" ") + mark
            return Markup('<table class="hours"><caption>{}</caption><tbody>{}</tbody></table>').format(cap, body)
        rows = Markup("").join(
            Markup('<li><span class="hrows__d">{}</span><i aria-hidden="true"></i><span class="hrows__t">{}</span></li>').format(a, b)
            for a, b in per_day(H["week"]))
        cap = Markup("Opening hours, {}").format(L["short"])
        if mark:
            cap += Markup(" ") + mark
        return Markup('<p class="hrows__cap">{}</p><ul class="hrows__list" role="list">{}</ul>').format(cap, rows)

    def status(self, loc):
        """Static status text (SCOPE F2): always the neutral line, never a computed open/closed text."""
        L = self.data["locations"][loc]
        return Markup('Hours being confirmed. Call <a href="{}">{}</a>.').format(safe_url(L["tel"]), L["phone"])
