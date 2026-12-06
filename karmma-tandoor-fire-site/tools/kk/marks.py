"""Confirm marks, placeholders and production guest notes (BUILD-PLAN 5.3).

Preview: a mark is an element with class `kk-mark` plus one kind class (`kk-mark--price-menu`,
`kk-mark--hours`, `kk-mark--placeholder`, `kk-mark--email`). It also carries the design's `ph`
class so it keeps the approved placeholder look.
Production: no `kk-mark` ever. A mark is left out, or replaced by a guest note with class `kk-note`.

There is no per-item price mark and no conflict mark. Any other kind raises ValueError.
Every placeholder asked for is recorded (text, blocks_launch, gate) so the production gate can
fail on launch-blocking ones even though production never prints them.
"""
from markupsafe import Markup

KINDS = ("price-menu", "hours", "placeholder", "email")
PRICE_MENU_TEXT = "[Prices to confirm with the client]"
PRICE_NOTE_TEXT = "Prices can change. Toast shows the current price when you order."
HOURS_TEXT = "[hours to confirm]"
EMAIL_TEXT = "[email to confirm]"


def bracket(text):
    """'Grapevine happy hour times' -> '[Grapevine happy hour times: client to supply]'."""
    t = str(text).strip()
    if t.startswith("[") and t.endswith("]"):
        return t
    if ":" not in t:
        t += ": client to supply"
    return f"[{t}]"


class Marks:
    def __init__(self, mode):
        if mode not in ("preview", "production"):
            raise ValueError(f"unknown mode {mode!r}")
        self.mode = mode
        self.placeholders = []   # (text, blocks_launch, gate)

    @property
    def preview(self):
        return self.mode == "preview"

    @staticmethod
    def check_kind(kind):
        if kind not in KINDS:
            raise ValueError(f"mark kind {kind!r} is not allowed (only {', '.join(KINDS)})")
        return kind

    def _attrs(self, kind, loc, extra_class=""):
        cls = f"kk-mark kk-mark--{kind} ph" + (f" {extra_class}" if extra_class else "")
        loc_attr = Markup(' data-loc="{}"').format(loc) if loc else Markup("")
        return Markup('class="{}"').format(cls) + loc_attr

    def mark(self, kind, text, loc=None, note=None, blocks_launch=False, gate=None):
        """Inline mark: <span class="kk-mark kk-mark--KIND ph">text</span> in preview.
        Production: '' (or <span class="kk-note">note</span> when a note is given)."""
        self.check_kind(kind)
        if kind == "placeholder":
            self.placeholders.append((str(text), bool(blocks_launch), gate))
        if not self.preview:
            if note:
                loc_attr = Markup(' data-loc="{}"').format(loc) if loc else Markup("")
                return Markup('<span class="kk-note"{}>{}</span>').format(loc_attr, note)
            return Markup("")
        return Markup("<span {}>{}</span>").format(self._attrs(kind, loc), text)

    def block(self, kind, label, content=None, loc=None, note=None, blocks_launch=False, gate=None):
        """Block mark: a div with a label <p> and an optional content <p> (W3a uses it)."""
        self.check_kind(kind)
        if kind == "placeholder":
            self.placeholders.append((str(label), bool(blocks_launch), gate))
        if not self.preview:
            if note:
                loc_attr = Markup(' data-loc="{}"').format(loc) if loc else Markup("")
                return Markup('<p class="kk-note"{}>{}</p>').format(loc_attr, note)
            return Markup("")
        inner = Markup('<p class="kk-mark__label">{}</p>').format(label)
        if content:
            inner += Markup('<p class="kk-mark__content">{}</p>').format(content)
        cls = f"kk-mark kk-mark--{kind} kk-mark--block"
        loc_attr = Markup(' data-loc="{}"').format(loc) if loc else Markup("")
        return Markup('<div class="{}"{}>{}</div>').format(cls, loc_attr, inner)

    def placeholder(self, text, loc=None, blocks_launch=False, gate=None):
        return self.mark("placeholder", bracket(text), loc=loc, blocks_launch=blocks_launch, gate=gate)

    def hours(self, loc):
        return self.mark("hours", HOURS_TEXT, loc=loc)

    def email(self, loc=None):
        return self.mark("email", EMAIL_TEXT, loc=loc)

    def price_menu(self, loc, unconfirmed):
        """The ONE menu-level price mark (preview) or guest note (production) for a location menu.
        Nothing when no visible item of that location is unconfirmed. W2c places it."""
        if unconfirmed <= 0:
            return Markup("")
        if self.preview:
            return Markup('<p class="kk-price-menu"><span {}>{}</span></p>').format(
                self._attrs("price-menu", loc), PRICE_MENU_TEXT)
        return Markup('<p class="kk-note" data-loc="{}">{}</p>').format(loc, PRICE_NOTE_TEXT)

    def prices_note(self, placeholder_text="Prices: client to confirm", loc=None):
        """Price note next to prices outside the menus (home signature dishes): the placeholder in
        preview, the guest note "Prices can change. Toast shows ..." in production."""
        return self.mark("placeholder", bracket(placeholder_text), loc=loc, note=PRICE_NOTE_TEXT)

    def blocking(self):
        """Launch-blocking placeholders asked for while rendering: [(text, gate)]."""
        seen, out = set(), []
        for text, blocks, gate in self.placeholders:
            if blocks and (text, gate) not in seen:
                seen.add((text, gate))
                out.append((text, gate))
        return out
