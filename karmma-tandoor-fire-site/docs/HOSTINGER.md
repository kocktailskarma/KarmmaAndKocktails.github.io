# Launch on Hostinger (domain stays at Cloudflare)

The site is plain static files. Hostinger only stores and serves them; Cloudflare keeps the domain and DNS.
Cloudflare Pages (docs/LAUNCH-CHECKLIST.md) is still the free alternative; this page is the Hostinger route.

## 1 Build (done by the developer)

    site/.venv/Scripts/python.exe site/tools/build.py --mode production --host hostinger --register project/placeholders.json

Writes `site/public/` with a `.htaccess` (301 rules from `src/data/redirects.json`, HTTPS and bare domain to
`https://www.karmmankocktails.com/`, long cache for hashed files, compression, 404 page, 3 security headers).
A copy and a zip are in `project/release/hostinger/` (`public_html/` and `karmma-site-hostinger.zip`).
The build refuses to run if a launch gate is open (unconfirmed enquiry email, story not approved, blocking
placeholder), see LAUNCH-CHECKLIST.md. The folder must be uploaded to the ROOT of the domain.

## 2 Hostinger

1. Buy a plan with Premium or better, 12 months or longer. Do not claim the free domain (the domain is at Cloudflare).
2. hPanel > Websites > add the domain as an existing domain (no website builder, no WordPress).
3. hPanel > Files > File Manager > `public_html`: delete the default files, upload `karmma-site-hostinger.zip`,
   extract it there. `index.html` and `.htaccess` must sit directly inside `public_html` (show hidden files to see it).
4. hPanel > Hosting > Dashboard shows the server IP address. Write it down.

## 3 Cloudflare DNS (domain stays at Cloudflare)

1. DNS > Records: `A` name `@` points to the Hostinger IP, `CNAME` name `www` points to `karmmankocktails.com`.
   Keep any `MX`/`TXT` mail records as they are.
2. Set both records to "DNS only" (grey cloud) until the certificate is issued.
3. hPanel > Security > SSL: install the free SSL for the domain (a few minutes after DNS points to Hostinger).
4. Then turn the proxy on (orange cloud) and set Cloudflare SSL/TLS mode to Full (strict).
   Never use Flexible: it makes a redirect loop with the HTTPS rule.
5. The old domain karmaandkocktails.com: see OLD-DOMAIN-REDIRECTS.md (Cloudflare redirect rules).

## 4 Check

- `https://karmmankocktails.com/` and `http://www.karmmankocktails.com/` end on `https://www.karmmankocktails.com/` in one hop.
- `https://www.karmmankocktails.com/assets/menus/dallas-menu.pdf` goes to `/menu/dallas/` (301).
- Reload the home page: it asks for the restaurant again. Run `project/release/publish/crawl.py` and `crawl_gate.py`
  against the live address (both must print `problems 0`).

## 5 Updates and rollback

Every change: rebuild, upload the new zip over `public_html`. Keep the previous zip; re-uploading it is the rollback.
