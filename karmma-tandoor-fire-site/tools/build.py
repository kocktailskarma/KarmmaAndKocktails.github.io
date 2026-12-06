#!/usr/bin/env python3
"""Build the Karmma & Kocktails site from src/ into public/ (BUILD-PLAN section 7).

    site/.venv/Scripts/python.exe site/tools/build.py --mode preview|production
        [--host none|cloudflare|hostinger] [--out site/public] [--register ../project/placeholders.json]

Steps: 1 load and validate the data, 2 fresh temporary folder next to --out, 3 render pages,
4 kk-data.js, 5 structured data / robots / redirect stubs, 6 copy assets (CSS bundles and scripts
under content-hash names, W7), 7 host files,
8 production gates and the static check, 9 swap the temporary folder in for --out.
A failed step leaves the previous public/ untouched. --out must be the folder `public` inside site/.
"""
import argparse
import io
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
SITE = TOOLS.parent
sys.path.insert(0, str(TOOLS))

from kk import assets, hostfiles, hours, jsonld, marks as marks_mod, pages, photos, redirects, render, sitemap  # noqa: E402
from kk.data import DataError, load_all  # noqa: E402


class BuildError(Exception):
    pass


def say(msg, stream=None):
    (stream or sys.stdout).write(msg + "\n")


def resolve_out(site, out):
    """The output folder; refuses anything but <site>/public."""
    site = Path(site).resolve()
    target = Path(out).resolve() if out else site / "public"
    if target.name != "public" or target.parent != site:
        raise BuildError(f"--out {out}: refused. The output must be the folder \"public\" inside {site}.")
    return target


def production_gates(data, marks, photo_table):
    """Plain reasons why a production build may not go out (BUILD-PLAN 7, SCOPE F2)."""
    out = list(hours.gate_problems(data))
    for loc, L in data["locations"].items():
        if L["enquiry_email_confirmed"] is not True:
            out.append(f"Enquiry email of {L['short']} ({L['enquiry_email']}) is not confirmed "
                       f"(locations.json {loc}.enquiry_email_confirmed is false; client question 9).")
    if data["site"]["release"]["story_approved"] is not True:
        out.append("The story is not approved (site.json release.story_approved is false; client question 11d).")
    for text, gate in marks.blocking():
        if gate != "story":
            out.append(f"Launch-blocking placeholder still open: {text}")

    def walk(o, path):
        if isinstance(o, dict):
            if "placeholder" in o and o.get("blocks_launch") is True:
                out.append(f"Launch-blocking placeholder in the data: {path}: {o['placeholder']}")
            for k, v in o.items():
                walk(v, f"{path}.{k}")
        elif isinstance(o, list):
            for i, v in enumerate(o):
                walk(v, f"{path}[{i}]")
    for name in ("site", "locations", "hours", "menus"):
        walk(data[name], name)
    keys = photo_table.unregistered_rendered()
    if keys:
        out.append("Photos not through photo intake (register_id null in photos.json): " + ", ".join(keys) +
                   " (W2p).")
    return out


def render_pages(site_dir, data, pages_doc, mode, tmp, amap=None):
    """W7c: `amap` is the build's fresh asset map (run() makes it first); without one a fresh map is
    made here, as before. Every environment below gets this map explicitly."""
    templates = Path(site_dir) / "src" / "templates"
    if amap is None:
        amap = assets.asset_map(Path(site_dir) / "src" / "static", data, fresh=True)   # W7 content-hash names
    marks = marks_mod.Marks(mode)
    hrs = hours.HoursRenderer(data, mode, marks)
    table = photos.PhotoTable(data.get("photos") or {"photos": []})
    env = render.make_env(templates, {
        "marks": marks, "mark": marks.mark, "placeholder": marks.placeholder, "bracket": marks_mod.bracket,
        "hours_block": hrs.block, "status_text": hrs.status, "photos": table,
        "jsonld": lambda pg: jsonld.page_jsonld(data, pg, mode),
        # W6: meta CSP with the hash of the one inline script, and the optional counter
        "early_js": render.early_js(), "csp": render.csp(data["site"]),
        "analytics_token": render.analytics_token(data["site"]), "analytics_src": render.ANALYTICS_SCRIPT,
    }, amap=amap)
    built, warnings = [], []
    for pg in pages.buildable(pages_doc, templates):
        ctx = pages.page_context(data, pages_doc, mode, pg, render.money, hours.fmt_short)
        warnings += ctx.get("signature_warnings", []) + ctx.get("menu_warnings", [])
        html = env.get_template("pages/" + pg["template"]).render(**ctx)
        dest = Path(tmp) / pages.out_path(pg["url"])
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(html, encoding="utf-8")
        built.append(pg)
    return built, marks, table, hrs, warnings


def static_check(mode, root, data_dir, register):
    import check_static
    argv = ["--mode", mode, "--root", str(root), "--data", str(data_dir)]
    if register:
        argv += ["--register", str(register)]
    buf = io.StringIO()
    code = check_static.run(argv, out=buf)
    return code, buf.getvalue()


RETRY_DELAYS = (0.1, 0.2, 0.4, 0.8, 1.0, 1.0, 1.5, 2.0)  # about 7 s in all
IN_USE = ("Another program (OneDrive sync, an antivirus scan, an open editor or a preview server) "
          "is holding files in {what}. Close it or wait a moment, then run the build again.")


def _retry(fn, delays=RETRY_DELAYS, sleep=time.sleep):
    """Run fn(); on OSError wait and try again. Windows/OneDrive lock folders for a few seconds
    after files in them were written or read (WinError 5 / 32). Raises the last OSError."""
    for delay in tuple(delays) + (None,):
        try:
            return fn()
        except OSError:
            if delay is None:
                raise
            sleep(delay)


def _remove_tree(path, sleep=time.sleep):
    """Delete a folder; retried, because the same locks apply to deleting. True when it is gone."""
    def rm():
        shutil.rmtree(path)
    try:
        if Path(path).exists():
            _retry(rm, sleep=sleep)
    except OSError:
        pass
    return not Path(path).exists()


def swap(tmp, out, sleep=time.sleep):
    """Replace out with tmp, keeping the old folder until the new one is complete.

    1 move out aside (retried). 2 install the new folder: rename it (retried); if the rename stays
    blocked, copy it instead. A copy only reads the new files and writes a brand-new folder, so a
    lock on the freshly written build folder cannot stop it; the build folder is then deleted
    (retried). 3 delete the old folder. A folder that stays locked in 2 (after the copy) or 3 is
    named in a plain WARNING; the new public/ is complete, so the build still succeeds.
    Any failure in 2 restores the old out and raises BuildError with a plain message.
    """
    tmp, out = Path(tmp), Path(out)
    old = None
    copied = False
    if out.exists():
        old = out.with_name(f".public-old-{os.getpid()}-{int(time.time() * 1000)}")
        try:
            _retry(lambda: out.rename(old), sleep=sleep)
        except OSError as exc:
            raise BuildError(IN_USE.format(what=f"{out}") + f" public/ was not changed. ({exc})")
    try:
        try:
            _retry(lambda: tmp.rename(out), delays=RETRY_DELAYS[:5], sleep=sleep)
        except OSError:
            if out.exists():
                _remove_tree(out, sleep=sleep)
            shutil.copytree(tmp, out)
            copied = True
    except OSError as exc:
        _remove_tree(out, sleep=sleep)
        restored = old is None
        if old is not None:
            try:
                _retry(lambda: old.rename(out), sleep=sleep)
                restored = True
            except OSError:
                pass
        if restored:
            raise BuildError(IN_USE.format(what=f"{out.parent}") + f" public/ was not changed. ({exc})")
        raise BuildError(IN_USE.format(what=f"{out.parent}") +
                         f" The previous public/ is kept in {old}; rename it back to public. ({exc})")
    if copied and not _remove_tree(tmp, sleep=sleep):
        say(f"WARNING: the temporary build folder {tmp.name} (in {tmp.parent}) could not be deleted yet "
            "(in use); delete it later. The new public/ is complete.", sys.stderr)
    if old is not None and not _remove_tree(old, sleep=sleep):
        say(f"WARNING: the old build folder {old.name} (in {old.parent}) could not be deleted yet (in use); "
            "delete it later. The new public/ is complete.", sys.stderr)


def run(argv=None, site=None, stream=None):
    site_dir = Path(site).resolve() if site else SITE
    ap = argparse.ArgumentParser(description="Build the site from src/ into public/.")
    ap.add_argument("--mode", choices=["preview", "production"])
    ap.add_argument("--host", default="none",
                    help="none (default): no host files; cloudflare: also write _redirects for Cloudflare Pages; "
                         "hostinger: also write .htaccess for Hostinger shared hosting")
    ap.add_argument("--out")
    ap.add_argument("--register", help="placeholder register (default ../project/placeholders.json when it exists)")
    args = ap.parse_args(argv)
    data_dir = site_dir / "src" / "data"
    tmp = None
    try:
        out = resolve_out(site_dir, args.out)
        # 1 load and validate
        try:
            data = load_all(data_dir)
        except DataError as exc:
            raise BuildError("The data files have problems:\n" + str(exc) + "\n\nIn plain words:\n" + exc.plain_text())
        mode = args.mode or data["site"]["release"]["mode"]
        pages_doc = pages.load_pages(data_dir / "pages.json")
        # W7c (G1 follow-up): a happy hour grid id with no menu item: warning in preview, refused in production
        grid = pages.grid_problems(data, pages_doc)
        if grid and mode == "production":
            raise BuildError("Production build refused:\n" + "\n".join("- " + p for p in grid))
        # 2 fresh folder next to --out
        tmp = Path(tempfile.mkdtemp(prefix=".public-build-", dir=str(out.parent)))
        # 3 pages. W7c: first a fresh map of content-hash asset names, then every environment gets it
        # (pages and redirect stubs), so no map of an earlier build in this process is ever used.
        amap = assets.asset_map(site_dir / "src" / "static", data, fresh=True)
        built, marks, table, hrs, warnings = render_pages(site_dir, data, pages_doc, mode, tmp, amap=amap)
        for w in dict.fromkeys(list(data["warnings"]) + grid + warnings):
            say("WARNING: " + w, stream)
        # 4 data for scripts
        assets.write_js_data(data, tmp, amap)
        # 5 structured data (in pages), robots, redirect stubs
        sitemap.write(tmp, built, data, mode)
        redirects.write(tmp, data_dir, mode, data=data, amap=amap)
        # 6 assets
        assets.copy_static(site_dir / "src" / "static", tmp, table)
        amap.write(tmp)
        # 7 host files
        for name in hostfiles.write(tmp, args.host, data_dir=data_dir):   # R1: --host cloudflare writes _redirects
            say(f"Host file: {name} (--host {args.host})", stream)
        # 8 gates and static check
        if mode == "production":
            problems = production_gates(data, marks, table)
            if problems:
                raise BuildError("Production build refused:\n" + "\n".join("- " + p for p in problems))
        register = Path(args.register).resolve() if args.register else site_dir.parent / "project" / "placeholders.json"
        if args.register == "":
            register = None
        elif register is not None and not register.is_file():
            if args.register:
                raise BuildError(f"--register {args.register}: file not found")
            register = None
        code, report = static_check(mode, tmp, data_dir, register)
        say(report.rstrip(), stream)
        if code != 0:
            raise BuildError("The static check failed (see FAIL lines above). public/ was not changed.")
        # 9 swap
        swap(tmp, out)
        if not tmp.exists():
            tmp = None      # renamed in, or copied and deleted; a locked leftover was named by swap()
        say(f"Built {len(built)} pages ({mode}) into {out}: " + ", ".join(p["url"] for p in built), stream)
        return 0
    except (BuildError, pages.PagesError, photos.PhotoError, assets.AssetError, hostfiles.HostError,
            render.RenderError, ValueError) as exc:
        say(f"BUILD FAILED: {exc}", stream or sys.stderr)
        return 1
    except Exception as exc:  # template or developer error (StrictUndefined and friends)
        say(f"BUILD FAILED ({type(exc).__name__}): {exc}", stream or sys.stderr)
        return 1
    finally:
        # W7c: a temporary folder left after an error is deleted (retried); one that stays locked is named
        # in a plain WARNING instead of being hidden
        if tmp is not None and not _remove_tree(tmp):
            say(f"WARNING: the temporary build folder {Path(tmp).name} (in {Path(tmp).parent}) could not be "
                "deleted yet (in use); delete it later.", stream or sys.stderr)


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except AttributeError:
        pass
    sys.exit(run())
