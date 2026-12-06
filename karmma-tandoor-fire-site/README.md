# Karmma & Kocktails website

The source of the restaurant website. One command turns the data files and templates in `src/`
into plain HTML in `public/`, which any static host can serve. Never edit `public/` by hand.

## Build

From this folder (`site/`):

```
.venv/Scripts/python.exe tools/build.py --mode preview       # noindex, PREVIEW banner, marks
.venv/Scripts/python.exe tools/build.py --mode production    # refuses while facts are unconfirmed
```

Options: `--out public` (only `public` inside this folder is accepted), `--host none`,
`--register <placeholders.json>` (default `../project/placeholders.json` when it exists).

The build validates the data, renders into a temporary folder, runs `tools/check_static.py` on it
and only then replaces `public/`. A failed build leaves the old `public/` as it was.

Serve locally: `cd public` then `../.venv/Scripts/python.exe -m http.server 8000`.

Tests: `.venv/Scripts/python.exe -m unittest discover -s tools/tests`

## Where things live

| What | Where |
|---|---|
| Facts (one place each) | `src/data/*.json`: `site.json`, `locations.json`, `hours.json`, `menu-<loc>.json`, `pages.json`, `photos.json` |
| Page layout | `src/templates/layout.html`, `src/templates/pages/*.html`, `src/templates/partials/*.html` |
| Order buttons and the word Toast | only `src/templates/partials/order-buttons.html` |
| Images (`<img>`) | only `src/templates/partials/photo.html`, files listed in `src/data/photos.json` |
| CSS, JS, icons, photos | `src/static/` (copied to `public/assets/`) |
| Build code | `tools/build.py`, `tools/kk/` |

Rules: templates escape everything (no `|safe`); a missing value fails the build; unknown facts are
marked placeholders in preview and left out in production.
