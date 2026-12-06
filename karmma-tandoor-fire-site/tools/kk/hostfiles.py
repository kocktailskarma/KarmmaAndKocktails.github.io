"""Optional host rule files.

--host none (the default): nothing is written; any static host serves the folder as it is (the redirect
stub pages work everywhere).
--host cloudflare (R1, Cloudflare Pages): writes `_redirects` in the output folder with one permanent (301)
rule per row of src/data/redirects.json, in table order: "<from> <to> 301". Today that is the two old PDF
menus and /services/. The table is the only source, so a new row needs no code change. Domain-level rules
(bare domain to www, the old domain) are not path rules; they live in the client's Cloudflare account
(docs/LAUNCH-CHECKLIST.md, docs/OLD-DOMAIN-REDIRECTS.md).
--host hostinger (Hostinger shared hosting, Apache/LiteSpeed): writes `.htaccess` in the output folder with
the same 301 rules (mod_alias "Redirect 301"), bare domain to www on HTTPS, a forced HTTPS redirect that also
works behind the Cloudflare proxy (X-Forwarded-Proto), long cache for the content-hashed /assets/ files, no
cache for pages, compression, three plain security headers and the 404 page. The domain comes from
src/data/site.json ("domain"). Upload the whole folder into public_html.
Any other host fails with a plain message.
"""
import json
import re
from pathlib import Path
from urllib.parse import urlparse

from . import redirects

HOSTS = ("none", "cloudflare", "hostinger")


class HostError(Exception):
    pass


def cloudflare_rules(data_dir):
    """['/old /new 301', ...] from redirects.json (validated by kk/redirects.load)."""
    return [f"{r['from']} {r['to']} 301" for r in redirects.load(data_dir)]


def htaccess_text(data_dir):
    """The .htaccess for Hostinger: redirects from redirects.json, host from site.json."""
    rules = redirects.load(data_dir)
    if not rules:
        raise HostError("--host hostinger: src/data/redirects.json has no rows, so there are no 301 rules to "
                        "write. Use --host none.")
    site = json.loads((Path(data_dir) / "site.json").read_text(encoding="utf-8-sig"))
    host = (urlparse(site.get("domain") or "").hostname or "").lower()
    if not host:
        raise HostError("--host hostinger: src/data/site.json has no domain, so the bare-domain rule cannot be written.")
    bare = host[4:] if host.startswith("www.") else host
    lines = [
        "# Karmma & Kocktails: written by build.py --host hostinger. Do not edit by hand; rebuild instead.",
        "# Hostinger shared hosting (Apache/LiteSpeed). Upload this whole folder into public_html.",
        "Options -Indexes",
        "ErrorDocument 404 /404.html",
        "",
        "# 1 One permanent redirect per row of src/data/redirects.json",
    ]
    lines += [f"Redirect 301 {r['from']} {r['to']}" for r in rules]
    lines += [
        "",
        "# 2 HTTPS and www: one hop. Also right behind the Cloudflare proxy (Full strict) via X-Forwarded-Proto.",
        "<IfModule mod_rewrite.c>",
        "RewriteEngine On",
        "RewriteCond %{HTTPS} !=on",
        "RewriteCond %{HTTP:X-Forwarded-Proto} !https [NC]",
        f"RewriteCond %{{HTTP_HOST}} ^(www\\.)?{re.escape(bare)}$ [NC]",
        f"RewriteRule ^(.*)$ https://{host}/$1 [R=301,L]",
        f"RewriteCond %{{HTTP_HOST}} ^{re.escape(bare)}$ [NC]",
        f"RewriteRule ^(.*)$ https://{host}/$1 [R=301,L]",
        "</IfModule>",
        "",
        "# 3 Cache: hashed files for a year, pages always checked",
        "<IfModule mod_headers.c>",
        '<FilesMatch "\\.(css|js|webp|svg|ico|woff2?)$">',
        'Header set Cache-Control "public, max-age=31536000, immutable"',
        "</FilesMatch>",
        '<FilesMatch "\\.(html|xml|txt|json|webmanifest)$">',
        'Header set Cache-Control "public, max-age=0, must-revalidate"',
        "</FilesMatch>",
        "Header always set X-Content-Type-Options nosniff",
        "Header always set Referrer-Policy strict-origin-when-cross-origin",
        "Header always set X-Frame-Options SAMEORIGIN",
        "</IfModule>",
        "",
        "# 4 Compression",
        "<IfModule mod_deflate.c>",
        "AddOutputFilterByType DEFLATE text/html text/css application/javascript text/javascript "
        "application/json application/xml image/svg+xml text/plain",
        "</IfModule>",
        "",
        "# 5 Never serve hidden files (except .well-known for the SSL check)",
        '<FilesMatch "^\\.(?!well-known)">',
        "Require all denied",
        "</FilesMatch>",
        "",
    ]
    return "\n".join(lines)


def write(out_dir, host, data_dir=None):
    """Write the host rule files for `host`; returns the written file names."""
    if host in (None, "", "none"):
        return []
    if host == "cloudflare":
        if data_dir is None:
            raise HostError("--host cloudflare: the build passes the data folder (redirects.json)")
        rules = cloudflare_rules(data_dir)
        if not rules:
            raise HostError("--host cloudflare: src/data/redirects.json has no rows, so there is no _redirects "
                            "file to write. Use --host none.")
        (Path(out_dir) / "_redirects").write_text("\n".join(rules) + "\n", encoding="utf-8", newline="\n")
        return ["_redirects"]
    if host == "hostinger":
        if data_dir is None:
            raise HostError("--host hostinger: the build passes the data folder (redirects.json, site.json)")
        (Path(out_dir) / ".htaccess").write_text(htaccess_text(data_dir), encoding="utf-8", newline="\n")
        return [".htaccess"]
    raise HostError(f"--host {host}: unknown host. Use --host none (any static host), --host cloudflare "
                    "(Cloudflare Pages: also writes _redirects) or --host hostinger (also writes .htaccess).")
