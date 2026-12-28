"""Static site generator. Usage: python site/build.py [--out site/dist]

Reads site/site.json and site/content/*.html (fragments with {{key}} placeholders),
wraps them in a shared layout, and writes plain HTML/CSS. Standard library only.
"""
import argparse
import html
import json
import shutil
import sys
import urllib.parse
from pathlib import Path

HERE = Path(__file__).parent

CSS = """
body{font:17px/1.65 Georgia,serif;margin:0;color:#1d2b24;background:#fbfaf6}
header,main,footer{max-width:820px;margin:0 auto;padding:0 20px}
header{padding-top:20px;padding-bottom:12px;border-bottom:1px solid #e0dccf}
.brand{font:700 1.4rem system-ui,sans-serif;color:#1f6b45;text-decoration:none}
nav a{font:.95rem system-ui,sans-serif;margin-right:14px;color:#345}
.tag{color:#5a6b61;margin:.2rem 0 .6rem}
h1,h2,h3{font-family:system-ui,sans-serif;line-height:1.25}
.notice{background:#fff8e1;border:1px solid #f0dc9b;border-radius:8px;padding:8px 14px;font:.9rem system-ui,sans-serif}
.card{border:1px solid #e0dccf;background:#fff;border-radius:10px;padding:14px 18px;margin:14px 0}
footer{padding:28px 20px;color:#667;font:.85rem system-ui,sans-serif;border-top:1px solid #e0dccf;margin-top:40px}
a{color:#1f6b45}
"""

PAGES = [("about", "About"), ("contact", "Contact"), ("affiliate-disclosure", "Affiliate Disclosure"),
         ("privacy", "Privacy Policy"), ("terms", "Terms of Use")]


def load_config() -> dict:
    cfg = json.loads((HERE / "site.json").read_text(encoding="utf-8"))
    cfg["base_url"] = cfg["base_url"].rstrip("/")
    return cfg


def placeholders(cfg: dict, prefix: str = "") -> list:
    out = []
    for k, v in cfg.items():
        if isinstance(v, dict):
            out += placeholders(v, f"{prefix}{k}.")
        elif isinstance(v, str) and v.startswith("REPLACE"):
            out.append(f"{prefix}{k}")
    return out


def amazon_search_link(cfg: dict, term: str) -> str:
    q = {"k": term}
    if not cfg["amazon_tag"].startswith("REPLACE"):
        q["tag"] = cfg["amazon_tag"]
    return f"https://{cfg['amazon_store_domain']}/s?" + urllib.parse.urlencode(q)


def fill(text: str, cfg: dict) -> str:
    for k, v in cfg.items():
        if isinstance(v, str):
            text = text.replace("{{" + k + "}}", html.escape(v))
    return text


def layout(cfg: dict, title: str, body: str, path: str, desc: str) -> str:
    nav = '<a href="/">Home</a>' + "".join(f'<a href="/{s}.html">{t}</a>' for s, t in PAGES[:2])
    base = cfg["base_url"]
    socials = " &middot; ".join(f'<a rel="me noopener" href="{html.escape(u)}">{n.title()}</a>'
                                for n, u in cfg["social"].items() if u)
    foot = " &middot; ".join(f'<a href="/{s}.html">{t}</a>' for s, t in PAGES[2:])
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)} | {html.escape(cfg['site_name'])}</title>
<meta name="description" content="{html.escape(desc)}">
<link rel="canonical" href="{base}/{path}">
<meta property="og:title" content="{html.escape(title)}"><meta property="og:type" content="website">
<link rel="stylesheet" href="/style.css"></head><body>
<header><a class="brand" href="/">{html.escape(cfg['site_name'])}</a>
<p class="tag">{html.escape(cfg['tagline'])}</p><nav>{nav}</nav></header>
<main>{body}</main>
<footer><p>As an Amazon Associate I earn from qualifying purchases.</p>
<p>{foot}</p>{'<p>' + socials + '</p>' if socials else ''}
<p>&copy; {cfg['updated'][:4]} {html.escape(cfg['site_name'])}</p></footer></body></html>
"""


def rel_links(cfg: dict) -> str:
    # Site is served from a sub-path on GitHub Pages; keep links relative to base_url.
    return urllib.parse.urlparse(cfg["base_url"]).path.rstrip("/")


def build(out: Path) -> list:
    cfg = load_config()
    prefix = rel_links(cfg)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    (out / "style.css").write_text(CSS, encoding="utf-8")
    (out / ".nojekyll").write_text("", encoding="utf-8")

    def write(path: str, title: str, body: str, desc: str):
        page = layout(cfg, title, body, path, desc)
        if prefix:
            page = page.replace('href="/', f'href="{prefix}/')
        target = out / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(page, encoding="utf-8")

    for slug, title in PAGES:
        body = fill((HERE / "content" / f"{slug}.html").read_text(encoding="utf-8"), cfg)
        write(f"{slug}.html", title, body, f"{title} for {cfg['site_name']}")

    cards = ""
    for c in cfg["categories"]:
        frag = fill((HERE / "content" / "guides" / f"{c['slug']}.html").read_text(encoding="utf-8"), cfg)
        links = "".join(f'<li><a rel="sponsored nofollow noopener" href="{html.escape(amazon_search_link(cfg, t))}">'
                        f"Browse: {html.escape(t)}</a></li>" for t in c["search_terms"])
        body = (f"<h1>{html.escape(c['title'])}</h1>"
                '<p class="notice">As an Amazon Associate I earn from qualifying purchases. '
                'Links below are affiliate links; see the <a href="/affiliate-disclosure.html">disclosure</a>.</p>'
                f"{frag}<h2>Where to start looking</h2>"
                "<p>These links open Amazon search results. Check the listing against the buying checklist above, "
                f"and read recent reviews before you buy.</p><ul>{links}</ul>"
                f"<p><em>Last reviewed {html.escape(cfg['updated'])}. Prices and availability change; "
                "we do not list prices.</em></p>")
        write(f"guides/{c['slug']}.html", c["title"], body, c["summary"])
        cards += (f'<div class="card"><h3><a href="/guides/{c["slug"]}.html">{html.escape(c["title"])}</a></h3>'
                  f"<p>{html.escape(c['summary'])}</p></div>")

    home = fill((HERE / "content" / "index.html").read_text(encoding="utf-8"), cfg)
    write("index.html", cfg["tagline"], home.replace("{{guide_cards}}", cards), cfg["tagline"])

    urls = ["index.html"] + [f"{s}.html" for s, _ in PAGES] + [f"guides/{c['slug']}.html" for c in cfg["categories"]]
    (out / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "".join(f"<url><loc>{cfg['base_url']}/{u}</loc></url>\n" for u in urls) + "</urlset>\n", encoding="utf-8")
    (out / "robots.txt").write_text(f"User-agent: *\nAllow: /\nSitemap: {cfg['base_url']}/sitemap.xml\n", encoding="utf-8")
    return placeholders(cfg)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(HERE / "dist"))
    args = ap.parse_args()
    missing = build(Path(args.out))
    print(f"built {args.out}")
    if missing:
        print("placeholders still to fill in site/site.json: " + ", ".join(missing), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
