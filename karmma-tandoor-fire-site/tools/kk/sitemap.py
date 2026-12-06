"""Sitemap and robots.txt (W6, SCOPE F7, check 48).

sitemap.xml lists only the built pages that pages.json marks indexable and that have a folder URL
(no redirect stubs, no print page, no 404 page, no .html names), with the domain from site.json.
robots.txt per mode: preview disallows everything (BUILD-PLAN 6); production allows all and names the
sitemap. The sitemap is written in both modes (preview pages carry noindex and robots blocks them).
"""
from pathlib import Path
from xml.sax.saxutils import escape


def sitemap_urls(pages, data):
    dom = data["site"]["domain"].rstrip("/")
    return [dom + pg["url"] for pg in pages if pg.get("indexable") is True and pg["url"].endswith("/")]


def sitemap_xml(pages, data):
    rows = "".join(f"  <url><loc>{escape(u)}</loc></url>\n" for u in sitemap_urls(pages, data))
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + rows + "</urlset>\n")


def robots_txt(data, mode):
    if mode == "preview":
        return "# Preview build: not for search engines.\nUser-agent: *\nDisallow: /\n"
    dom = data["site"]["domain"].rstrip("/")
    return f"User-agent: *\nDisallow:\n\nSitemap: {dom}/sitemap.xml\n"


def write(out_dir, pages, data, mode):
    Path(out_dir, "robots.txt").write_text(robots_txt(data, mode), encoding="utf-8")
    Path(out_dir, "sitemap.xml").write_text(sitemap_xml(pages, data), encoding="utf-8")
