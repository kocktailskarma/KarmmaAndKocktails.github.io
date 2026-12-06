"""Jinja2 environment and the link helpers (BUILD-PLAN ADR-1, section 6).

Safety settings (required): autoescape=True, StrictUndefined (a missing developer field fails the
build, it is never printed as blank). Templates may not use the `|safe` filter or `Markup(`; only
build-side helpers return Markup. Every link from data passes kk.data.safe_url().
"""
import re
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from .assets import asset_map
from .data import safe_url

BANNED = (("|safe", re.compile(r"\|\s*safe\b")), ("Markup(", re.compile(r"Markup\s*\(")))


class RenderError(Exception):
    pass


def banned_problems(templates_dir):
    """['file:line: uses |safe', ...] for every template that uses a banned construct."""
    out = []
    for p in sorted(Path(templates_dir).rglob("*.html")):
        for ln, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            for name, rx in BANNED:
                if rx.search(line):
                    out.append(f"{p.relative_to(templates_dir).as_posix()}:{ln}: uses {name} (not allowed in templates)")
    return out


def order_link(loc):
    """The location's one Toast link (https only, never a parameter)."""
    url = safe_url(loc["order_url"], schemes=("https:",), allow_relative=False)
    if "?" in url or "#" in url:
        raise ValueError(f"order link may not carry ? or #: {url}")
    return url


def tel_link(loc):
    tel = loc["tel"] if isinstance(loc, dict) else loc
    url = safe_url(tel, schemes=("tel:",), allow_relative=False)
    return url


def mailto_link(email):
    return safe_url("mailto:" + email, schemes=("mailto:",), allow_relative=False)


def link(url):
    """Any data link: https:, tel:, mailto: or a site-relative path."""
    return safe_url(url)


def money(n):
    """12 -> '$12', 24.99 -> '$24.99'."""
    if float(n).is_integer():
        return f"${int(n)}"
    return f"${n:.2f}"


# ------------------------------------------------------------------ meta CSP (W6, BUILD-PLAN section 8)
# The one inline script of every page: it adds the "js" class before the first paint. The CSP allows
# it by its hash, so it is written from this constant only (partials/head.html) and hashed here.
# G3: it also sets html[data-kk-loc] from the page's own restaurant (meta kk-page-loc), ?loc= or the stored
# choice (sessionStorage kk-loc: this tab only, cleared on reload), or adds class kk-ask (the gateway dialog shows). Storage may be blocked.
EARLY_JS = (
    "(function(d){var h=d.documentElement,c=h.classList,v=null,k='kk-loc',ok={grapevine:1,dallas:1};"
    "c.add('js');try{var n=performance.getEntriesByType('navigation')[0];"
    "if(n&&n.type==='reload'){try{sessionStorage.removeItem(k)}catch(e){}v=null}else{"
    "var p=d.querySelector('meta[name=\"kk-page-loc\"]'),"
    "m=/[?&]loc=(grapevine|dallas)(?:&|$)/.exec(location.search);"
    "v=p&&ok[p.content]===1?p.content:m?m[1]:null;"
    "if(v){try{sessionStorage.setItem(k,v)}catch(e){}}"
    "else{try{v=sessionStorage.getItem(k)}catch(e){}if(ok[v]!==1)v=null}}}catch(e){v=null}"
    "if(v)h.setAttribute('data-kk-loc',v);else c.add('kk-ask')})(document)"
)

# Cookieless visitor counter (SCOPE A4, F11): Cloudflare Web Analytics. Used only while
# site.json analytics.enabled is true (off by default).
ANALYTICS_SCRIPT = "https://static.cloudflareinsights.com/beacon.min.js"
ANALYTICS_SCRIPT_ORIGIN = "https://static.cloudflareinsights.com"
ANALYTICS_REPORT_ORIGIN = "https://cloudflareinsights.com"


def script_hash(text):
    """'sha256-<base64>' of an inline script's exact text (UTF-8), as CSP expects it."""
    import base64
    import hashlib
    return "sha256-" + base64.b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode("ascii")


def early_js():
    """The inline script text for the template (Markup: inside <script> nothing may be escaped)."""
    from markupsafe import Markup
    return Markup(EARLY_JS)


def origin(url):
    """'https://host[:port]' of an https link (checked by safe_url)."""
    url = safe_url(url, schemes=("https:",), allow_relative=False)
    m = re.match(r"^(https://[A-Za-z0-9.-]+(?::\d+)?)", url)
    return m.group(1).lower()


def csp(site):
    """The meta Content-Security-Policy of every page. Never upgrade-insecure-requests (SCOPE F8: every
    test serves from http://localhost; that directive is for host headers only, phase 2)."""
    script = ["'self'", f"'{script_hash(EARLY_JS)}'"]
    connect = ["'self'"]
    endpoint = (site.get("enquiry") or {}).get("endpoint") or ""
    if endpoint:
        connect.append(origin(endpoint))
    if (site.get("analytics") or {}).get("enabled"):
        script.append(ANALYTICS_SCRIPT_ORIGIN)
        connect.append(ANALYTICS_REPORT_ORIGIN)
    return "; ".join([
        "default-src 'self'",
        "script-src " + " ".join(script),
        "style-src 'self'",
        "img-src 'self' data:",
        "connect-src " + " ".join(dict.fromkeys(connect)),
        "form-action 'self' mailto:",
        "base-uri 'none'",
        "object-src 'none'",
    ])


def analytics_token(site):
    """The counter token (letters and digits only) or '' when the counter is off."""
    an = site.get("analytics") or {}
    if not an.get("enabled"):
        return ""
    token = an.get("token") or ""
    if not re.fullmatch(r"[A-Za-z0-9]{8,64}", token):
        raise ValueError("site.json analytics.token must be the counter's token (8 to 64 letters and digits) "
                         "when analytics.enabled is true")
    return token


def make_env(templates_dir, extra_globals=None, amap=None):
    problems = banned_problems(templates_dir)
    if problems:
        raise RenderError("\n".join(problems))
    env = Environment(loader=FileSystemLoader(str(templates_dir)), autoescape=True,
                      undefined=StrictUndefined, trim_blocks=True, lstrip_blocks=True,
                      keep_trailing_newline=True)
    env.globals.update(order_link=order_link, tel_link=tel_link, mailto_link=mailto_link,
                       link=link, money=money)
    # W7: content-hash asset names. W7c: the build passes its own fresh map (`amap`), made before any
    # environment, so the order "fresh map, then environment" is explicit; without one, the shared map of
    # src/static next to the templates (kk/assets.py) is used, as before.
    if amap is None:
        amap = asset_map(Path(templates_dir).parent / "static")
    env.globals.update(css_href=amap.css_href, js_href=amap.js_href)
    if extra_globals:
        env.globals.update(extra_globals)
    return env
