"""Static site generator. Usage: python site/build.py [--out site/dist]

Reads site/site.json plus HTML fragments under site/content/ and writes plain HTML/CSS.
Standard library only.

Content types
  content/<page>.html            static pages (about, privacy, ...), {{key}} placeholders from site.json
  content/guides/<category>.html category checklist, shown on the category hub page
  content/articles/<slug>.html   buying guides / comparisons with a front-matter header:
        ---
        title: ...
        description: ... (meta description, <= ~160 chars)
        category: <category slug from site.json>
        kind: guide | comparison
        terms: search term one; search term two
        updated: YYYY-MM-DD (optional)
        ---
Body tokens
  [[amazon:search term|link text]]  affiliate search link using amazon_tag/amazon_store_domain
  [[ebay:search term|link text]]    eBay Partner Network search link (plain link until ebay_campaign_id is set)
  [[guide:slug|link text]]          internal link to an article or category hub
"""
import argparse
import html
import json
import re
import shutil
import sys
import urllib.parse
from pathlib import Path

HERE = Path(__file__).parent

CSS = (HERE / "style.css").read_text(encoding="utf-8")

PAGES = [("about", "About"), ("how-we-choose", "How we choose products"), ("contact", "Contact"),
         ("affiliate-disclosure", "Affiliate Disclosure"), ("privacy", "Privacy Policy"), ("terms", "Terms of Use")]
NAV = [("", "Home"), ("guides/", "All guides"), ("how-we-choose.html", "How we choose"), ("about.html", "About")]
DISCLOSURE = ("As an Amazon Associate I earn from qualifying purchases. Links marked as affiliate links may earn "
              'a commission at no extra cost to you. See the <a href="/affiliate-disclosure.html">disclosure</a>.')
TOKEN = re.compile(r"\[\[(amazon|ebay|guide|product):([^|\]]+)\|([^\]]+)\]\]")


def load_config() -> dict:
    cfg = json.loads((HERE / "site.json").read_text(encoding="utf-8-sig"))
    cfg["base_url"] = cfg["base_url"].rstrip("/")
    return cfg


def placeholders(cfg: dict, prefix: str = "") -> list:
    out = []
    for k, v in cfg.items():
        # contact_form and newsletter are optional: the blocks stay hidden/mailto until a real action is set
        if k.startswith("_") or (not prefix and k in ("contact_form", "newsletter")):
            continue
        if isinstance(v, dict):
            out += placeholders(v, f"{prefix}{k}.")
        elif isinstance(v, str) and "REPLACE" in v:
            out.append(f"{prefix}{k}")
    return out


def is_placeholder(v: str) -> bool:
    return not v or "REPLACE" in v


def contact_parts(cfg: dict) -> tuple:
    """Returns (contact_block, contact_ref) HTML: mailto when a real email is set, else a swappable form."""
    form = cfg.get("contact_form", {})
    if not is_placeholder(cfg["contact_email"]):
        e = esc(cfg["contact_email"])
        return f'<p>Email: <a href="mailto:{e}">{e}</a></p>', f'<a href="mailto:{e}">{e}</a>'
    if not is_placeholder(form.get("action", "")):
        hidden = "".join(f'<input type="hidden" name="{esc(k)}" value="{esc(v)}">'
                         for k, v in form.get("hidden_fields", {}).items())
        block = (f'<form action="{esc(form["action"])}" method="{esc(form.get("method", "post"))}">'
                 f'<p><label for="cf-name">Name</label><br><input id="cf-name" name="{esc(form.get("name_field", "name"))}" '
                 'autocomplete="name"></p>'
                 f'<p><label for="cf-email">Your email</label><br><input id="cf-email" type="email" '
                 f'name="{esc(form.get("email_field", "email"))}" autocomplete="email" required></p>'
                 f'<p><label for="cf-msg">Message</label><br><textarea id="cf-msg" rows="6" '
                 f'name="{esc(form.get("message_field", "message"))}" required></textarea></p>{hidden}'
                 '<button type="submit">Send message</button></form>')
        return block, 'the <a href="/contact.html">contact form</a>'
    return ('<p>Our contact form is being set up. Please check back soon.</p>',
            'the <a href="/contact.html">contact page</a>')


def esc(s: str) -> str:
    return html.escape(s, quote=True)


def amazon_search_link(cfg: dict, term: str) -> str:
    hit = {k.lower(): v for k, v in cfg.get("asins", {}).items()}.get(term.lower())
    if hit:
        tag = f"?tag={cfg['amazon_tag']}" if not cfg["amazon_tag"].startswith("REPLACE") else ""
        return f"https://{cfg['amazon_store_domain']}/dp/{hit['asin']}{tag}"
    q = {"k": term}
    if not cfg["amazon_tag"].startswith("REPLACE"):
        q["tag"] = cfg["amazon_tag"]
    return f"https://{cfg['amazon_store_domain']}/s?" + urllib.parse.urlencode(q)


def ebay_search_link(cfg: dict, term: str) -> str:
    q = {"_nkw": term}
    cid = cfg.get("ebay_campaign_id", "")
    if cid and not cid.startswith("REPLACE"):
        q.update({"mkcid": "1", "mkrid": "711-53200-19255-0", "siteid": "0", "campid": cid, "toolid": "10001",
                  "mkevt": "1"})
    return "https://www.ebay.com/sch/i.html?" + urllib.parse.urlencode(q)


def affiliate_a(cfg: dict, network: str, term: str, label: str) -> str:
    url = amazon_search_link(cfg, term) if network == "amazon" else ebay_search_link(cfg, term)
    cls = ' class="btn"' if label.startswith("Check") else ""
    return f'<a{cls} rel="sponsored nofollow noopener" href="{esc(url)}">{label}</a>'


def fill(text: str, cfg: dict) -> str:
    for k, v in cfg.items():
        if isinstance(v, str):
            text = text.replace("{{" + k + "}}", esc(v))
    return text


IMAGE_HOSTS = ("amazon-adsystem.com", "media-amazon.com", "ssl-images-amazon.com")


def check_image_url(img: str, where: str) -> str:
    host = urllib.parse.urlparse(img).hostname or ""
    if not img.startswith("https://") or not any(host == h or host.endswith("." + h) for h in IMAGE_HOSTS):
        raise SystemExit(f"{where}: image must be an https Amazon-provided URL on {', '.join(IMAGE_HOSTS)}")
    return img


def asin_image(cfg: dict, term: str):
    """Optional per-ASIN SiteStripe 'Image only' URL from site.json asins[term].image (hotlinked, never rehosted)."""
    hit = {k.lower(): (k, v) for k, v in cfg.get("asins", {}).items()}.get(term.lower())
    if not hit or not hit[1].get("image", "").strip():
        return "", ""
    key, v = hit
    img = check_image_url(v["image"].strip(), f"asins['{key}'].image")
    return img, v.get("alt") or v.get("title", key)


def product_card(cfg: dict, term: str, name: str) -> str:
    """Product thumbnail + tracked button. Uses an Amazon-provided (SiteStripe) image URL from
    site.json product_images when set; otherwise an original illustrative SVG. Never hotlinks other hosts."""
    entry = cfg.get("product_images", {}).get(term, {})
    img = entry.get("image", "").strip()
    url = entry.get("url", "").strip()
    if img:
        host = urllib.parse.urlparse(img).hostname or ""
        if not img.startswith("https://") or not host.endswith(IMAGE_HOSTS):
            raise SystemExit(f"product_images['{term}'].image must be an https Amazon-provided image URL (SiteStripe)")
    link = url or amazon_search_link(cfg, term)
    if url and "tag=" not in url and cfg["amazon_tag"] and "REPLACE" not in cfg["amazon_tag"]:
        link += ("&" if "?" in url else "?") + "tag=" + cfg["amazon_tag"]
    alt = entry.get("alt") or f"{name} product photo"
    if not img:
        img, a2 = asin_image(cfg, term)
        alt = a2 or alt
    if img:
        pic = f'<img src="{esc(img)}" alt="{esc(alt)}" loading="lazy" decoding="async" width="132" height="132">'
    else:
        words = [w for w in re.findall(r"[A-Za-z0-9]+", name) if w.lower() not in ("the", "and", "for", "with")]
        mark = "".join(w[0] for w in words[:2]).upper() or "GB"
        pic = ('<svg viewBox="0 0 132 132" width="132" height="132" aria-hidden="true" focusable="false">'
               '<rect width="132" height="132" fill="#efe6cf"/><circle cx="66" cy="62" r="40" fill="none" stroke="#c8381a" stroke-width="3"/>'
               f'<text x="66" y="74" text-anchor="middle" font-family="Georgia,serif" font-size="34" font-weight="700" fill="#1b1a17">{esc(mark)}</text></svg>')
    return (f'<span class="prod"><a rel="sponsored nofollow noopener" href="{esc(link)}" class="prodimg" '
            f'aria-label="{esc(name)} on Amazon">{pic}</a>'
            f'<a class="btn" rel="sponsored nofollow noopener" href="{esc(link)}">Check price</a></span>')


def render_tokens(text: str, cfg: dict, known_slugs: set, src: str) -> str:
    def sub(m):
        kind, arg, label = m.group(1), m.group(2).strip(), m.group(3).strip()
        if kind == "guide":
            if arg not in known_slugs:
                raise SystemExit(f"{src}: unknown guide slug '{arg}'")
            return f'<a href="/guides/{arg}.html">{label}</a>'
        if kind == "product":
            return product_card(cfg, arg, label)
        return affiliate_a(cfg, kind, arg, label)
    return TOKEN.sub(sub, text)


def parse_front(text: str, src: str):
    m = re.match(r"---\s*\n(.*?)\n---\s*\n", text, re.S)
    if not m:
        raise SystemExit(f"{src}: missing front matter")
    meta = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip()
    for req in ("title", "description", "category", "kind", "terms"):
        if not meta.get(req):
            raise SystemExit(f"{src}: front matter missing '{req}'")
    return meta, text[m.end():]


def jsonld(obj) -> str:
    data = json.dumps(obj, ensure_ascii=False).replace("</", "<\\/")
    return f'<script type="application/ld+json">{data}</script>'


def pick_block(cfg: dict, picks: list, heading: str) -> str:
    """Text-only product cards linking verified ASINs. Disclosure sits directly above the block."""
    if not picks:
        return ""
    cards = ""
    for p in picks:
        url = amazon_search_link(cfg, p["term"])
        if "/dp/" not in url:
            raise SystemExit(f"pick '{p['term']}' has no verified ASIN in site.json asins")
        img, alt = asin_image(cfg, p["term"])
        pic = (f'<a rel="sponsored nofollow noopener" target="_blank" href="{esc(url)}" class="pickimg" tabindex="-1">'
               f'<img src="{esc(img)}" alt="{esc(alt)}" loading="lazy" decoding="async" width="160" height="160"></a>') if img else ""
        cards += (f'<div class="card pick">{pic}<h3>{esc(p["name"])}</h3><p>{esc(p["reason"])}</p>'
                  f'<a class="btn" rel="sponsored nofollow noopener" target="_blank" href="{esc(url)}">View on Amazon</a></div>')
    return (f'<section class="picks" aria-label="{esc(heading)}"><h2>{esc(heading)}</h2>'
            f'<p class="notice">{DISCLOSURE}</p><div class="grid">{cards}</div>'
            '<p class="meta">We list no prices or ratings because they change; check the current listing on Amazon.</p></section>')


def mailerlite(cfg: dict) -> dict:
    m = cfg.get("newsletter", {}).get("mailerlite", {})
    return m if m.get("account_id") and m.get("form_id") else {}


def mailerlite_script(cfg: dict) -> str:
    m = mailerlite(cfg)
    if not m:
        return ""
    return ("<script>(function(w,d,e,u,f,l,n){w[f]=w[f]||function(){(w[f].q=w[f].q||[]).push(arguments);},"
            "l=d.createElement(e),l.async=1,l.src=u,n=d.getElementsByTagName(e)[0],n.parentNode.insertBefore(l,n);})"
            "(window,document,'script','https://assets.mailerlite.com/js/universal.js','ml');"
            f"ml('account','{esc(m['account_id'])}');</script>")


def signup_block(cfg: dict) -> str:
    n = cfg.get("newsletter", {})
    m = mailerlite(cfg)
    if m:
        return (f'<section class="signup" aria-labelledby="signup-h"><h2 id="signup-h" style="margin-top:0">'
                f'{esc(n.get("heading", "Get new guides by email"))}</h2>'
                '<p>Free monthly buying tips, no spam; unsubscribe anytime. We use double opt-in: you confirm by email.</p>'
                f'<div class="ml-embedded" data-form="{esc(m["form_id"])}"></div>'
                '<p class="meta">See the <a href="/privacy.html">privacy policy</a>.</p></section>')
    action = n.get("form_action", "")
    if not action or action.startswith("REPLACE"):
        return ""
    hidden = "".join(f'<input type="hidden" name="{esc(k)}" value="{esc(v)}">'
                     for k, v in n.get("hidden_fields", {}).items())
    return (f'<section class="signup" aria-labelledby="signup-h"><h2 id="signup-h" style="margin-top:0">'
            f'{esc(n.get("heading", "Get new guides by email"))}</h2><p>{esc(n.get("blurb", ""))}</p>'
            f'<form action="{esc(action)}" method="{esc(n.get("method", "post"))}">'
            f'<label for="signup-email" class="sr">Email address</label>'
            f'<input id="signup-email" type="email" name="{esc(n.get("email_field", "email"))}" '
            f'placeholder="you@example.com" autocomplete="email" required>{hidden}'
            f'<button type="submit">{esc(n.get("button", "Subscribe"))}</button></form>'
            f'<p class="meta">Occasional emails, unsubscribe any time. See the '
            f'<a href="/privacy.html">privacy policy</a>.</p></section>')


HERO = """<section class="hero"><svg class="hero-art" viewBox="0 0 400 400" aria-hidden="true" focusable="false"><g fill="none" stroke="#c8381a" stroke-width="3"><circle cx="230" cy="200" r="150"/><circle cx="230" cy="200" r="104"/><circle cx="230" cy="200" r="58"/></g><path d="M150 205l55 55 105-120" fill="none" stroke="#f6f1e7" stroke-width="22" stroke-linecap="square"/></svg>
<div class="wrap"><p class="kicker">Independent buying guides</p><h1>Buy it once. Buy it right.</h1>
<p>Plain-language checklists and honest comparisons for the things you use every day: what to look for, what to skip, and which trade-offs matter.</p>
<a class="cta" href="/guides/">Browse all guides</a>
<p class="notice">As an Amazon Associate I earn from qualifying purchases. Some links are affiliate links; they cost you nothing extra. <a href="/affiliate-disclosure.html">How this works</a>.</p></div></section>
"""


def tile(n, href, title, desc, meta=""):
    return (f'<a class="tile" href="/{href}"><span class="num">{n:02d}</span><h3>{esc(title)}</h3>'
            f'<p>{esc(desc)}</p><p class="num">{esc(meta)}</p></a>')


def layout(cfg: dict, title: str, body: str, path: str, desc: str, ld=None, kind: str = "website",
           brand_title: bool = True) -> str:
    base = cfg["base_url"]
    cur = "" if path == "index.html" else ("guides/" if path == "guides/index.html" else path)
    nav = "".join('<a href="/{}"{}>{}</a>'.format(h, ' aria-current="page"' if h == cur else "", t) for h, t in NAV)
    socials = " &middot; ".join(f'<a rel="me noopener" href="{esc(u)}">{n.title()}</a>'
                                for n, u in cfg["social"].items() if u)
    foot = " &middot; ".join(f'<a href="/{s}.html">{t}</a>' for s, t in PAGES)
    full_title = f"{title} | {cfg['site_name']}" if brand_title else title
    url = f"{base}/{'' if path == 'index.html' else path}"
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(full_title)}</title>
<meta name="description" content="{esc(desc)}">
<meta name="theme-color" content="#14302a">
{('<meta name="p:domain_verify" content="' + esc(cfg['pinterest_verify']) + '"/>') if cfg.get('pinterest_verify') else ''}
<link rel="canonical" href="{url}">
<meta property="og:title" content="{esc(title)}"><meta property="og:description" content="{esc(desc)}">
<meta property="og:type" content="{kind}"><meta property="og:url" content="{url}">
<meta property="og:site_name" content="{esc(cfg['site_name'])}"><meta property="og:locale" content="en_US">
<meta property="og:image" content="{base}/og-default.png"><meta property="og:image:width" content="1200"><meta property="og:image:height" content="630">
<meta property="og:image:alt" content="Good Buy Guide: Buy it once. Buy it right."><meta name="twitter:card" content="summary_large_image"><meta name="twitter:image" content="{base}/og-default.png"><meta name="twitter:title" content="{esc(title)}">
<meta name="twitter:description" content="{esc(desc)}">
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='6' fill='%23c8381a'/%3E%3Cpath d='M8 17l5 5 11-12' stroke='white' stroke-width='3' fill='none'/%3E%3C/svg%3E">
<link rel="stylesheet" href="/style.css">
{mailerlite_script(cfg)}
{jsonld(ld) if ld else ''}</head><body>
<a class="skip" href="#main">Skip to content</a>
<div class="topbar"><header><a class="brand" href="/">Good Buy<span>.</span>Guide</a>
<nav aria-label="Primary">{nav}</nav></header></div>
{HERO if path == "index.html" else ""}<main id="main">{body}</main>
<footer><p><strong>As an Amazon Associate I earn from qualifying purchases.</strong></p>
<p>{foot}</p>{'<p>' + socials + '</p>' if socials else ''}
<p>&copy; {cfg['updated'][:4]} {esc(cfg['site_name'])}</p></footer></body></html>
"""


def crumbs(cfg: dict, trail: list) -> tuple:
    items = [("Home", "")] + trail
    parts = []
    for i, (n, p) in enumerate(items):
        parts.append(esc(n) if i == len(items) - 1 else f'<a href="/{p}">{esc(n)}</a>')
    ld = {"@type": "BreadcrumbList", "itemListElement": [
        {"@type": "ListItem", "position": i + 1, "name": n, "item": f"{cfg['base_url']}/{p}"}
        for i, (n, p) in enumerate(items)]}
    return f'<nav class="crumbs" aria-label="Breadcrumb">{" &rsaquo; ".join(parts)}</nav>', ld


def card(href, title, desc, extra=""):
    return f'<div class="card"><h3><a href="/{href}">{esc(title)}</a></h3>{extra}<p>{esc(desc)}</p></div>'


def write_pins_feed(out: Path, base: str, cfg: dict) -> None:
    """RSS 2.0 feed for Pinterest auto-publish, from site/pins_feed.csv. Items link to guide pages only (no Amazon links)."""
    import csv
    from datetime import datetime, timezone
    from email.utils import format_datetime
    src = HERE / "pins_feed.csv"
    if not src.exists():
        return
    items = ""
    for n, r in enumerate(csv.DictReader(open(src, encoding="utf-8")), 1):
        link, media = r["Link"], r["Media URL"]
        if "amazon." in link or not link.startswith(base + "/"):
            raise SystemExit(f"pins_feed.csv row {n}: link must be a {base} guide page, not Amazon")
        if not media.startswith(base + "/pins/"):
            raise SystemExit(f"pins_feed.csv row {n}: media must be hosted under {base}/pins/")
        img = HERE / "static" / "pins" / media.rsplit("/", 1)[1]
        if not img.exists():
            raise SystemExit(f"pins_feed.csv row {n}: missing image {img.name}")
        when = format_datetime(datetime.fromisoformat(r["Publish date"]).replace(tzinfo=timezone.utc))
        title, desc = esc(r["Title"]), esc(r["Description"])
        items += (f"<item><title>{title}</title><link>{esc(link)}</link>"
                  f'<guid isPermaLink="false">{base}/pins/{n:02d}-{img.stem}</guid><pubDate>{when}</pubDate>'
                  f"<description>{desc}</description>"
                  f'<enclosure url="{esc(media)}" length="{img.stat().st_size}" type="image/jpeg"/>'
                  f'<media:content url="{esc(media)}" medium="image" type="image/jpeg"/></item>\n')
    feed = ('<?xml version="1.0" encoding="UTF-8"?>\n<rss version="2.0" xmlns:media="http://search.yahoo.com/mrss/" '
            'xmlns:atom="http://www.w3.org/2005/Atom"><channel>'
            f"<title>{esc(cfg['site_name'])}</title><link>{base}/</link>"
            f"<description>Plain-language buying guides. Affiliate site: we may earn commissions from qualifying purchases.</description>"
            f'<language>en-us</language><atom:link href="{base}/pins.xml" rel="self" type="application/rss+xml"/>\n{items}</channel></rss>\n')
    (out / "pins.xml").write_text(feed, encoding="utf-8")


def build(out: Path) -> list:
    cfg = load_config()
    base = cfg["base_url"]
    prefix = urllib.parse.urlparse(base).path.rstrip("/")
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    (out / "style.css").write_text(CSS.strip() + "\n", encoding="utf-8")
    (out / ".nojekyll").write_text("", encoding="utf-8")
    for f in (HERE / "static").glob("*"):
        if f.is_dir():
            shutil.copytree(f, out / f.name)
        else:
            shutil.copy(f, out / f.name)
    host = urllib.parse.urlparse(base).hostname
    if not host.endswith(".github.io"):
        (out / "CNAME").write_text(host + "\n", encoding="utf-8")

    cats = {c["slug"]: c for c in cfg["categories"]}
    arts = []
    for f in sorted((HERE / "content" / "articles").glob("*.html")):
        meta, body = parse_front(f.read_text(encoding="utf-8"), str(f))
        if meta["category"] not in cats:
            raise SystemExit(f"{f}: unknown category {meta['category']}")
        meta.update(slug=f.stem, body=body)
        arts.append(meta)
    slugs = set(cats) | {a["slug"] for a in arts}
    if len(slugs) != len(cats) + len(arts):
        raise SystemExit("article slug collides with a category slug")
    sitemap = []

    def write(path, title, body, desc, ld=None, kind="website", brand_title=True, lastmod=None, index=True):
        page = layout(cfg, title, body, path, desc, ld, kind, brand_title)
        if prefix:
            page = page.replace('href="/', f'href="{prefix}/')
        target = out / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(page, encoding="utf-8")
        if index:
            sitemap.append((path, lastmod or cfg["updated"]))

    notice = f'<p class="notice">{DISCLOSURE}</p>'
    signup = signup_block(cfg)

    for slug, title in PAGES:
        body = fill((HERE / "content" / f"{slug}.html").read_text(encoding="utf-8"), cfg)
        block, ref = contact_parts(cfg)
        body = body.replace("{{contact_block}}", block).replace("{{contact_ref}}", ref)
        body = render_tokens(body, cfg, slugs, slug)
        if slug in ("about", "how-we-choose"):
            body += signup
        write(f"{slug}.html", title, body,
              f"{title} for {cfg['site_name']}: how the site is run and how affiliate links work.")

    for a in arts:
        cat = cats[a["category"]]
        kind_label = {"comparison": "Comparison", "roundup": "Product roundup"}.get(a["kind"], "Buying guide")
        updated = a.get("updated", cfg["updated"])
        a["updated"] = updated
        links = "".join(f"<li>{affiliate_a(cfg, 'amazon', t.strip(), 'Browse: ' + esc(t.strip()))}</li>"
                        for t in a["terms"].split(";") if t.strip())
        related = [r for r in arts if r["category"] == a["category"] and r["slug"] != a["slug"]]
        rel_html = ("<h2>Related guides</h2>" + "".join(
            card(f"guides/{r['slug']}.html", r["title"], r["description"]) for r in related)) if related else ""
        cr, cr_ld = crumbs(cfg, [("Guides", "guides/"), (cat["title"], f"guides/{cat['slug']}.html"),
                                 (a["title"], f"guides/{a['slug']}.html")])
        body_html = render_tokens(a["body"], cfg, slugs, a["slug"])
        pin = ("https://www.pinterest.com/pin/create/button/?" + urllib.parse.urlencode({
            "url": f"{base}/guides/{a['slug']}.html", "media": f"{base}/pin-default.png",
            "description": f"{a['title']} | {cfg['site_name']}"}))
        page_body = (f"{cr}<h1>{esc(a['title'])}</h1>"
                     f'<p class="meta">{kind_label} &middot; {esc(cat["title"])} &middot; Updated {esc(updated)} '
                     f'&middot; <a class="save" rel="noopener" target="_blank" href="{esc(pin)}">Save to Pinterest</a></p>'
                     f"{notice}{body_html}<h2>Where to browse options</h2>"
                     "<p>These open Amazon search results. Check each listing against the criteria above and read "
                     "recent, specific reviews before buying. We do not list prices, because they change.</p>"
                     f"<ul>{links}</ul>{signup}{rel_html}"
                     f'<p><a href="/guides/{cat["slug"]}.html">&larr; More in {esc(cat["title"])}</a> &middot; '
                     '<a href="/how-we-choose.html">How we choose products</a></p>')
        ld = {"@context": "https://schema.org", "@graph": [
            {"@type": "Article", "headline": a["title"], "description": a["description"],
             "datePublished": updated, "dateModified": updated, "inLanguage": "en", "image": f"{base}/og-default.png",
             "mainEntityOfPage": f"{base}/guides/{a['slug']}.html", "articleSection": cat["title"],
             "author": {"@type": "Organization", "name": cfg["site_name"], "url": base + "/"},
             "publisher": {"@type": "Organization", "name": cfg["site_name"], "url": base + "/"}}, cr_ld]}
        write(f"guides/{a['slug']}.html", a["title"], page_body, a["description"], ld, "article", lastmod=updated)

    cat_cards = ""
    for c in cfg["categories"]:
        frag = fill((HERE / "content" / "guides" / f"{c['slug']}.html").read_text(encoding="utf-8"), cfg)
        frag = render_tokens(frag, cfg, slugs, c["slug"])
        mine = [a for a in arts if a["category"] == c["slug"]]
        links = "".join(f"<li>{affiliate_a(cfg, 'amazon', t, 'Browse: ' + esc(t))}</li>" for t in c["search_terms"])
        cr, cr_ld = crumbs(cfg, [("Guides", "guides/"), (c["title"], f"guides/{c['slug']}.html")])
        art_html = ("<h2>Guides and comparisons</h2>" + "".join(
            card(f"guides/{a['slug']}.html", a["title"], a["description"]) for a in mine)) if mine else ""
        picks_html = pick_block(cfg, [p for p in cfg.get("picks", []) if p["category"] == c["slug"]],
                                f"Products we would shortlist: {c['title']}")
        body = (f"{cr}<h1>{esc(c['title'])}</h1><p>{esc(c['summary'])}</p>{notice}{picks_html}{art_html}{frag}"
                "<h2>Where to start looking</h2><p>These links open Amazon search results. Check the listing against "
                f"the buying checklist above, and read recent reviews before you buy.</p><ul>{links}</ul>{signup}"
                f"<p><em>Last reviewed {esc(cfg['updated'])}. Prices and availability change; we do not list prices.</em></p>")
        ld = {"@context": "https://schema.org", "@graph": [
            {"@type": "CollectionPage", "name": c["title"], "description": c["summary"],
             "url": f"{base}/guides/{c['slug']}.html",
             "hasPart": [{"@type": "Article", "headline": a["title"], "url": f"{base}/guides/{a['slug']}.html"}
                         for a in mine]}, cr_ld]}
        write(f"guides/{c['slug']}.html", c["title"], body, c["summary"], ld)
        cat_cards += tile(cat_cards.count('class="tile"') + 1, f"guides/{c['slug']}.html", c["title"], c["summary"],
                          f'{len(mine)} guide{"s" if len(mine) != 1 else ""} + checklist')

    cr, cr_ld = crumbs(cfg, [("Guides", "guides/")])
    all_html = ""
    for c in cfg["categories"]:
        mine = [a for a in arts if a["category"] == c["slug"]]
        all_html += (f'<h2><a href="/guides/{c["slug"]}.html">{esc(c["title"])}</a></h2><ul>' + "".join(
            f'<li><a href="/guides/{a["slug"]}.html">{esc(a["title"])}</a></li>' for a in mine) + "</ul>")
    desc = f"All {len(arts)} buying guides and comparisons across {len(cats)} categories, with plain-language criteria."
    write("guides/index.html", "All buying guides", f"{cr}<h1>All buying guides</h1>{notice}{all_html}{signup}", desc,
          {"@context": "https://schema.org", "@graph": [cr_ld]})

    best = [a for a in arts if a["kind"] in ("roundup", "comparison")]
    best.sort(key=lambda a: (a["kind"] != "roundup", a["title"]))
    cr_b, cr_b_ld = crumbs(cfg, [("Best of", "best/")])
    best_html = "".join(card(f"guides/{a['slug']}.html", a["title"], a["description"],
                             f'<p class="meta">{"Product roundup" if a["kind"] == "roundup" else "Comparison"}</p>')
                        for a in best)
    write("best/index.html", "Best of: product roundups and comparisons",
          f"{cr_b}<h1>Best of: roundups and comparisons</h1><p>Our product roundups name specific, established products. "
          "Our comparisons help you pick between two types. We quote no prices or ratings; check current price on each listing.</p>"
          f'{notice}{pick_block(cfg, cfg.get("picks", []), "Product picks")}<h2>Roundups and comparisons</h2><div class="grid">{best_html}</div>{signup}',
          f"{len(best)} product roundups and head-to-head comparisons, with plain criteria and no invented ratings.",
          {"@context": "https://schema.org", "@graph": [
              {"@type": "CollectionPage", "name": "Best of", "url": f"{base}/best/",
               "hasPart": [{"@type": "Article", "headline": a["title"], "url": f"{base}/guides/{a['slug']}.html"}
                           for a in best]}, cr_b_ld]})

    home = fill((HERE / "content" / "index.html").read_text(encoding="utf-8"), cfg)
    latest = sorted(arts, key=lambda a: (a["updated"], a["slug"]), reverse=True)[:6]
    latest_html = "".join(card(f"guides/{a['slug']}.html", a["title"], a["description"]) for a in latest)
    home = (home.replace("{{guide_cards}}", f'<div class="tiles">{cat_cards}</div>')
                .replace("{{latest_guides}}", f'<div class="grid">{latest_html}</div>').replace("{{signup}}", signup))
    ld = {"@context": "https://schema.org", "@graph": [
        {"@type": "WebSite", "name": cfg["site_name"], "url": base + "/", "description": cfg["tagline"],
         "inLanguage": "en"},
        {"@type": "Organization", "name": cfg["site_name"], "url": base + "/"}]}
    write("index.html", cfg["site_name"] + ": " + cfg["tagline"].rstrip("."), render_tokens(home, cfg, slugs, "index"),
          cfg["tagline"], ld, brand_title=False)

    write("404.html", "Page not found", '<h1>Page not found</h1><p>That page does not exist. Try the '
          '<a href="/guides/">list of all guides</a> or go back to the <a href="/">home page</a>.</p>' + signup + notice,
          "Page not found.", index=False)

    sitemap.sort()
    (out / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "".join(f"<url><loc>{base}/{'' if p == 'index.html' else p}</loc><lastmod>{m}</lastmod></url>\n"
                  for p, m in sitemap) + "</urlset>\n", encoding="utf-8")
    (out / "robots.txt").write_text(f"User-agent: *\nAllow: /\nSitemap: {base}/sitemap.xml\n", encoding="utf-8")
    write_pins_feed(out, base, cfg)
    return placeholders(cfg)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(HERE / "dist"))
    ap.add_argument("--strict", action="store_true", help="exit non-zero if any REPLACE placeholder remains")
    args = ap.parse_args()
    missing = build(Path(args.out))
    print(f"built {args.out}")
    if missing:
        print("placeholders still to fill in site/site.json: " + ", ".join(missing), file=sys.stderr)
        if args.strict:
            print("ERROR: --strict and placeholders remain", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
