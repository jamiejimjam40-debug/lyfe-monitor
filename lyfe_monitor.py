#!/usr/bin/env python3
"""
2016LYFE / Smokedope2016 resale monitor -> Discord webhook.

Searches every term below on every site below (like a normal browser would),
keeps only real 2016LYFE / Smokedope2016 clothing, drops striped and Nokia Angel
items, and posts NEW listings and real price changes to your Discord channel.

  python lyfe_monitor.py --setup        save your webhook URL (asked once, hidden)
  python lyfe_monitor.py --test         send a test message to Discord
  python lyfe_monitor.py                full run: every term on every site
  python lyfe_monitor.py --quick        brand-name terms only (much faster)
  python lyfe_monitor.py --dry-run      search and print, post nothing, save nothing
  python lyfe_monitor.py --no-backfill  first run: remember current listings without posting them
  python lyfe_monitor.py --list         post every listing currently for sale (no searching)

Needs: pip install playwright  &&  python -m playwright install chromium
Edit the SETTINGS section to change terms, sites or filters.
"""

import argparse
import asyncio
import getpass
import json
import os
import random
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote_plus, urlsplit, unquote

HERE = Path(__file__).resolve().parent
CONFIG_FILE = HERE / "config.json"
SEEN_FILE = HERE / "seen.json"
HEALTH_FILE = HERE / "health.json"
PROFILE_DIR = HERE / "browser-profile"

# ============================== SETTINGS ===================================

# Brand-name searches (always run, including --quick).
BRAND_TERMS = [
    "2016lyfe", "2016 lyfe", "2016-lyfe", "smokedope2016", "smokedope 2016",
    "smoke dope 2016", "smokedope", "smokedope2k16", "smokedope 2k16",
    # common misspellings sellers use
    "2016lyf", "2016lfye", "2016lyfee", "2016 life smokedope", "smokedope2015",
    "smokdope2016", "smokedop2016", "2016lyfe merch", "smokedope2016 merch",
]

# Product / collection searches (full runs only).
PRODUCT_TERMS = [
    # zip-ups, hoodies, outerwear
    "2016lyfe zip", "2016lyfe zip up", "2016lyfe zipup", "smokedope2016 zip up",
    "smokedope2016 zip", "2016lyfe full zip", "2016lyfe hoodie", "smokedope2016 hoodie",
    "2016lyfe camo", "2016lyfe leaf camo", "smokedope2016 camo", "smokedope2016 leaf camo",
    "2016lyfe waffle", "2016lyfe thermal", "2016lyfe uav", "smokedope2016 uav",
    "smokedope2016 uav aop", "2016lyfe aop", "2016lyfe windbreaker", "smokedope2016 windbreaker",
    "2016lyfe 3m", "2016lyfe jacket", "smokedope2016 jacket", "smokedope2016 plaid",
    "2016lyfe sweater", "2016lyfe crewneck", "2016lyfe jersey",
    # tees and long sleeves
    "2016lyfe tee", "2016lyfe t shirt", "2016lyfe shirt", "smokedope2016 tee",
    "smokedope2016 shirt", "smokedope2016 t shirt", "2016lyfe long sleeve",
    "2016lyfe quiksilver", "2016lyfe quicksilver", "2016lyfe black friday",
    "2016lyfe thc", "2016lyfe physical education", "2016lyfe halloween",
    "smokedope2016 halloween", "2016lyfe foamposite", "2016lyfe mountains",
    "2016lyfe streaks", "2016lyfe hands tee", "2016lyfe snowglobe",
    # tours and drops
    "2016lyfe tour", "smokedope2016 tour", "smokedope2016 tour merch",
    "2016lyfe the peak", "smokedope2016 the peak", "the peak tour 2016lyfe",
    "smokedope2016 comedown", "2016lyfe comedown", "comedown tour smokedope",
    "2016lyfe europe tour", "2016lyfe eu tour", "2016lyfe australia",
    "2016lyfe orlando", "rollup records 2016lyfe", "ghostfacekush 2016lyfe",
    # other clothing
    "2016lyfe pants", "2016lyfe shorts", "2016lyfe hat", "2016lyfe cap",
    "2016lyfe beanie", "2016lyfe ski mask", "2016lyfe balaclava", "2016lyfe socks",
]

# Sites. "url" gets the search term; "item" must match a listing link.
# Sites marked experimental were not checked when this was written; if they
# fail they're skipped quietly.
SITES = [
    {"name": "Depop", "url": "https://www.depop.com/search/?q={q}&sort=newlyListed",
     "item": r"depop\.com/products/[^/?#]+/?$", "proxy": True},
    {"name": "eBay US", "url": "https://www.ebay.com/sch/i.html?_nkw={q}&_sop=10&_ipg=120",
     "item": r"ebay\.com/itm/\d{9,}", "ebay_api": "EBAY_US"},
    {"name": "eBay AU", "url": "https://www.ebay.com.au/sch/i.html?_nkw={q}&_sop=10&_ipg=120",
     "item": r"ebay\.com\.au/itm/\d{9,}", "ebay_api": "EBAY_AU"},
    {"name": "eBay UK", "url": "https://www.ebay.co.uk/sch/i.html?_nkw={q}&_sop=10&_ipg=120",
     "item": r"ebay\.co\.uk/itm/\d{9,}", "ebay_api": "EBAY_GB"},
    {"name": "eBay CA", "url": "https://www.ebay.ca/sch/i.html?_nkw={q}&_sop=10&_ipg=120",
     "item": r"ebay\.ca/itm/\d{9,}", "ebay_api": "EBAY_CA"},
    {"name": "Vinted US", "url": "https://www.vinted.com/catalog?search_text={q}&order=newest_first",
     "item": r"vinted\.com/items/\d+"},
    {"name": "Vinted UK", "url": "https://www.vinted.co.uk/catalog?search_text={q}&order=newest_first",
     "item": r"vinted\.co\.uk/items/\d+"},
    {"name": "Vinted EU", "url": "https://www.vinted.fr/catalog?search_text={q}&order=newest_first",
     "item": r"vinted\.fr/items/\d+"},
    {"name": "Grailed", "url": "https://www.grailed.com/shop?query={q}",
     "item": r"grailed\.com/listings/\d+"},
    {"name": "Poshmark US", "url": "https://poshmark.com/search?query={q}&sort_by=added_desc",
     "item": r"poshmark\.com/listing/"},
    {"name": "Mercari", "url": "https://www.mercari.com/search/?keyword={q}&sortBy=2&itemStatuses=1",
     "item": r"mercari\.com/us/item/m\d+", "proxy": True},
    # These three block cloud servers even through a residential proxy (tested Dec 2026),
    # so they only run on a home PC. (Poshmark AU closed down in 2023.)
    {"name": "Gumtree AU", "url": "https://www.gumtree.com.au/s-{qdash}/k0?sort=date",
     "item": r"gumtree\.com\.au/s-ad/", "home_only": True},
    {"name": "Carousell AU", "url": "https://www.carousell.com.au/search/{qpath}?sort_by=3",
     "item": r"carousell\.com\.au/p/", "home_only": True, "experimental": True},
    {"name": "Etsy", "url": "https://www.etsy.com/search?q={q}&order=date_desc",
     "item": r"etsy\.com/[a-z-]*/?listing/\d+", "home_only": True, "experimental": True},
]

# Depop and Mercari only let US home internet through, so the proxy asks for US addresses.
PROXY_COUNTRY = "us"

# Sites marked "proxy" block cloud servers (GitHub). When PROXY_SERVER is set they
# go through the residential proxy, which is billed per GB, so they only search
# these terms. At home (no proxy set) they go direct like every other site.
PROXY_EVERY_HOURS = 3  # Depop/Mercari cost proxy data, so they're searched less often than the rest

PROXY_TERMS = [
    "2016lyfe", "smokedope2016", "smokedope", "smokedope2k16", "2016lyfe merch",
    "2016lyfe zip", "2016lyfe tee", "2016lyfe uav", "2016lyfe camo", "smokedope2016 uav",
]

# The official Shopify store: alerts when products appear or come back in stock.
OFFICIAL_STORE_JSON = "https://2016lyfe.com/products.json"

# A listing must mention the brand in its title/link.
BRAND_RE = re.compile(
    r"2016\s*[-_]?\s*l[yi]fe|2016\s*lyf|2016lfye|smoke\s*[-_]?\s*dope|smokedop|smokdope|2016\s*lyfee",
    re.I,
)

# Always dropped.
EXCLUDE_RE = re.compile(
    r"\bstrip|nokia|\biso\b|in search of|looking for|\bwtb\b|want to buy|"
    r"reprint|bootleg|fan[\s-]?made|\bcustom\b|inspired|replica|\bfake\b|not official|unofficial|"
    # print-on-demand / knock-off wording
    r"\by2k\b|\bstyle\b|\btype\b|\bvibes?\b|aesthetic|tribute|homage|parody|\bfan\s?art\b|for (all )?fans|gifts? for|music lovers|for underground|"
    r"\bhot\s?(item|iteam|trending)|trending|high quality print|print on demand|\bdtg\b|"
    r"\ball\s?sizes?\b|\bs\s?-\s?[2-6]xl\b|multiple sizes|\ball colou?rs\b",
    re.I,
)

ONLY_CLOTHING = True  # set False to also get CDs, posters, air fresheners, etc.
NON_CLOTHING_RE = re.compile(
    r"\bcds?\b|vinyl|\blp\b|cassette|setlist|poster|sticker|freshener|lighter|ashtray|"
    r"rolling tray|keychain|key chain|keyring|biodegradable|\bticket|flyer|lanyard|\bbag\b|"
    r"\bpins?\b|\bbadges?\b|\bbuttons? pin|\bpatch(es)?\b|magnet|\bmugs?\b|\bcups?\b|phone case|"
    r"necklace|pendant|\bchain\b|bracelet|\brings?\b|jewel|grinder|rolling paper|\bpapers\b|\btray\b|"
    r"candle|tapestry|blanket|\bplush|figure|\bfigurine|art print|canvas|\bframed?\b|mouse\s?pad|"
    r"\bcards?\b|polaroid|\bphoto|\bdiscs?\b",
    re.I,
)

# Categories (checked in this order) and which ones you want posted.
CATEGORIES = [
    ("Zip-up / jacket", re.compile(r"zip|windbreaker|jacket|coat|anorak|track\s?top|shell", re.I), 0x2ECC71),
    ("Hoodie / sweater", re.compile(r"hood|pullover|sweat|crew\s?neck|sweater|jumper|thermal|waffle", re.I), 0x9B59B6),
    ("Tee / long sleeve", re.compile(r"\btees?\b|t[\s-]?shirt|\bshirt|long\s?sleeve|longsleeve|\bls\b|jersey|tank", re.I), 0x5865F2),
    ("Bottoms", re.compile(r"pants|shorts|jeans|sweatpants|joggers|trousers", re.I), 0xE67E22),
    ("Headwear / acc.", re.compile(r"\bhat\b|\bcap\b|beanie|balaclava|ski\s?mask|socks|bandana|durag", re.I), 0xF1C40F),
]
OTHER_CATEGORY = ("Other clothing", 0x95A5A6)
WANTED_CATEGORIES = None  # None = all. Example: {"Zip-up / jacket", "Tee / long sleeve"}

MAX_PRICE = None          # e.g. 400 to ignore anything listed above 400 (any currency)
PARALLEL_PAGES = int(os.environ.get("PARALLEL_PAGES", "4"))  # pages loaded at once
BLOCKED_AFTER_RUNS = 3    # warn in Discord after a site returns nothing this many runs in a row
PAGE_TIMEOUT_S = 45
SCROLLS = 3               # scrolls per page to load more results

# ============================ END SETTINGS =================================

USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

EXTRACT_JS = r"""
(pat) => {
  const re = new RegExp(pat, 'i');
  const clean = (u) => u.split('#')[0].split('?')[0];
  const items = new Map();
  for (const a of document.querySelectorAll('a[href]')) {
    const key = clean(a.href);
    if (!re.test(key)) continue;
    let card = a;
    for (let i = 0; i < 5 && card.parentElement; i++) {
      const p = card.parentElement;
      const keys = new Set([...p.querySelectorAll('a[href]')]
        .map(x => clean(x.href)).filter(k => re.test(k)));
      if (keys.size > 1) break;
      card = p;
    }
    const img = card.querySelector('img');
    const imgSrc = img ? (img.currentSrc || img.getAttribute('src') || img.getAttribute('data-src') || '') : '';
    const text = [a.innerText || '', a.getAttribute('aria-label') || '', a.getAttribute('title') || ''].join(' | ');
    const prev = items.get(key);
    if (prev) {
      prev.text += ' | ' + text;
      if ((card.innerText || '').length > prev.card.length) prev.card = card.innerText || '';
      if (!prev.img && imgSrc) prev.img = imgSrc;
      if (!prev.alt && img) prev.alt = img.alt || '';
    } else {
      items.set(key, {url: key, text, card: (card.innerText || '').slice(0, 1500),
                      img: imgSrc, alt: img ? (img.alt || '') : ''});
    }
  }
  return [...items.values()];
}
"""

PRICE_RE = re.compile(r"(A\$|AU\$|US\$|C\$|CA\$|NZ\$|£|€|\$)\s?(\d[\d,.]*\d|\d)")
PRICE_AFTER_RE = re.compile(r"(\d+(?:[.,]\d{2})?)\s?(€|£)")
SIZE_RE = re.compile(r"size[:\s]+(XXS|XS|S|M|L|XL|XXL|2XL|XXXL|3XL|OS|one size)\b", re.I)
SIZE_TOKEN_RE = re.compile(r"(?:^|[\s|·,])(XXS|XS|S|M|L|XL|XXL|2XL|3XL)(?=[\s|·,]|$)")


LOG_FILE = HERE / "monitor.log"

if sys.stdout is not None:
    try:
        sys.stdout.reconfigure(errors="replace")
    except Exception:
        pass


def log(msg):
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{stamp}] {msg}"
    print(line, flush=True)
    try:
        if LOG_FILE.exists() and LOG_FILE.stat().st_size > 1_000_000:
            LOG_FILE.write_text("", encoding="utf-8")
        with LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


# ------------------------------------------------------------- parsing ----

def slug_words(url):
    path = unquote(urlsplit(url).path).strip("/")
    last = path.split("/")[-1]
    last = re.sub(r"^m?\d+-", "", last)              # Grailed/Vinted "123-title"
    last = re.sub(r"-[0-9a-f]{20,}$", "", last)       # Poshmark id suffix
    last = re.sub(r"-[0-9a-f]{4}$", "", last)         # Depop short hash
    words = re.sub(r"[-_]+", " ", last).strip()
    if "depop.com/products/" in url and " " in words:
        words = words.split(" ", 1)[1]                # Depop slugs start with the seller's username
    return words


def item_id(site, url):
    m = re.search(r"/(?:itm|items|listings|item)/(m?\d+)", url)
    if m:
        return m.group(1)
    m = re.search(r"-([0-9a-f]{20,})/?$", url)  # Poshmark
    if m:
        return m.group(1)
    return urlsplit(url).path.rstrip("/").split("/")[-1]


def best_title(raw):
    slug = slug_words(raw["url"])
    candidates = [raw.get("alt", "")] + [t.strip() for t in raw.get("text", "").split("|")]
    candidates = [re.sub(r"^Like this item\s+", "", c).strip() for c in candidates if c and c.strip()]
    # prefer the page's own wording when it names the brand, else the link's slug
    branded = [c for c in candidates if BRAND_RE.search(c)]
    pool = branded or [slug]
    title = max(pool, key=lambda c: (len(c) < 160, len(c)))
    title = re.sub(r",\s*brand:.*$", "", title)            # Vinted aria-label tail
    title = re.sub(r"\s*(about|over|almost)?\s*\d+\s+(minutes?|hours?|days?|months?|years?)\s+ago.*$", "", title, flags=re.I)
    if title and title == title.lower():
        title = title.title()
    title = re.sub(r"\s+", " ", title).strip()
    if len(title) > 150:
        title = title[:147] + "..."
    return title or slug


def parse_price(text, lowest=False):
    if lowest:  # Depop/Vinted show "$80.00  $84.70" (price, then price + buyer fee) or a struck-out old price
        found = PRICE_RE.findall(text)
        if found:
            sym = found[0][0]
            nums = [(_num(n), n) for sy, n in found if sy == sym]
            nums = [(v, n) for v, n in nums if v]
            if nums:
                v, n = min(nums)
                return f"{sym}{n}", v
    m = PRICE_RE.search(text)
    if m:
        sym, num = m.groups()
        return f"{sym}{num}", _num(num)
    m = PRICE_AFTER_RE.search(text)
    if m:
        num, sym = m.groups()
        return f"{num}{sym}", _num(num)
    return None, None


def _num(s):
    s = s.replace(" ", "")
    if re.search(r",\d{2}$", s):           # 12,50 (EU decimals)
        s = s.replace(".", "").replace(",", ".")
    else:
        s = s.replace(",", "")
    try:
        return float(s)
    except ValueError:
        return None


def parse_size(raw):
    blob = " ".join([raw.get("text", ""), raw.get("card", "")])
    m = SIZE_RE.search(blob)
    if m:
        return m.group(1).upper()
    m = SIZE_TOKEN_RE.search(raw.get("card", "") + " " + raw.get("text", ""))
    return m.group(1) if m else None


def categorize(text):
    for name, rx, colour in CATEGORIES:
        if rx.search(text):
            return name, colour
    return OTHER_CATEGORY


def evaluate(site, raw):
    """Return a cleaned listing dict, or None if it should be skipped."""
    title = best_title(raw)
    slug = slug_words(raw["url"])
    name_blob = " ".join([title, slug, raw.get("alt", ""), raw.get("text", "")])
    if not BRAND_RE.search(name_blob):
        return None
    full_blob = name_blob + " " + raw.get("card", "")
    if EXCLUDE_RE.search(name_blob):
        return None
    if ONLY_CLOTHING and NON_CLOTHING_RE.search(name_blob):
        return None
    if re.search(r"\bSOLD\b", raw.get("card", "")):
        return None
    if site["name"].startswith("eBay") and re.search(r"/itm/123456\b", raw["url"]):
        return None
    category, colour = categorize(name_blob)
    if WANTED_CATEGORIES and category not in WANTED_CATEGORIES:
        return None
    price_text, price_num = parse_price(raw.get("card", "") + " " + raw.get("text", ""),
                                        lowest=site["name"].split()[0] in ("Depop", "Vinted"))
    if MAX_PRICE and price_num and price_num > MAX_PRICE:
        return None
    img = raw.get("img") or ""
    if not img.startswith("https://"):
        img = ""
    return {
        "key": f"{site['name'].split()[0]}:{item_id(site, raw['url'])}",
        "site": site["name"],
        "url": raw["url"],
        "title": title,
        "price": price_text,
        "price_num": price_num,
        "size": parse_size(raw),
        "category": category,
        "colour": colour,
        "img": img,
    }


# ------------------------------------------------------------- browsing ---

def build_url(site, term):
    return site["url"].format(
        q=quote_plus(term),
        qdash=re.sub(r"\s+", "-", term.strip()),
        qpath=quote_plus(term).replace("+", "%20"),
    )


async def fetch_page(context, site, term, sem, stats):
    url = build_url(site, term)
    async with sem:
        make_context = context if callable(context) else None  # proxy: a fresh browser per page
        page = None
        try:
            if make_context:
                context = await make_context()
            page = await context.new_page()
            await page.goto(url, wait_until="domcontentloaded", timeout=PAGE_TIMEOUT_S * 1000)
            try:
                await page.wait_for_function(
                    "(pat) => [...document.querySelectorAll('a[href]')].some(a => new RegExp(pat,'i').test(a.href.split('?')[0]))",
                    arg=site["item"], timeout=12000)
            except Exception:
                pass  # no results, or blocked
            for _ in range(SCROLLS):
                await page.mouse.wheel(0, 2500)
                await page.wait_for_timeout(900)
            raw = await page.evaluate(EXTRACT_JS, site["item"])
            stats.setdefault(site["name"], {"pages": 0, "raw": 0, "errors": 0})
            stats[site["name"]]["pages"] += 1
            stats[site["name"]]["raw"] += len(raw)
            return [(site, r, term) for r in raw]
        except Exception as e:
            stats.setdefault(site["name"], {"pages": 0, "raw": 0, "errors": 0})
            stats[site["name"]]["errors"] += 1
            if not site.get("experimental"):
                log(f"  ! {site['name']} '{term}': {type(e).__name__}: {str(e)[:120]}")
            return []
        finally:
            try:
                if page:
                    await page.close()
                if make_context and not callable(context):
                    await context.close()
            except Exception:
                pass
            await asyncio.sleep(random.uniform(0.5, 1.5))


PROXY_SERVER = os.environ.get("PROXY_SERVER", "").strip()
PROXY_USERNAME = os.environ.get("PROXY_USERNAME", "").strip()
PROXY_PASSWORD = os.environ.get("PROXY_PASSWORD", "").strip()
EBAY_CLIENT_ID = os.environ.get("EBAY_CLIENT_ID", "").strip()
EBAY_CLIENT_SECRET = os.environ.get("EBAY_CLIENT_SECRET", "").strip()
ON_CLOUD = bool(os.environ.get("GITHUB_ACTIONS"))  # cloud servers get blocked by some sites
EBAY_STATUS = "missing" if not (EBAY_CLIENT_ID and EBAY_CLIENT_SECRET) else "ok"  # set to "failed" if eBay refuses the keys
EBAY_REMINDER_HOURS = 24  # how often Discord nags while eBay isn't linked
TRACKER_RE = re.compile(r"google-analytics|googletagmanager|doubleclick|facebook\.net|hotjar|segment\.(io|com)|"
                        r"sentry|datadoghq|newrelic|tiktok|snapchat|pinterest|bing\.com|criteo|optimizely", re.I)


def plan_pages(terms, use_proxy=True):
    """Which (site, term, via) pages to load in the browser."""
    plan, notes = [], []
    for site in SITES:
        if site.get("home_only") and ON_CLOUD:
            continue  # blocks cloud servers even through the proxy
        if site.get("ebay_api"):
            if EBAY_CLIENT_ID and EBAY_CLIENT_SECRET:
                continue  # handled by the official eBay API instead
            if ON_CLOUD:
                notes.append(f"{site['name']}: skipped (eBay blocks cloud servers; add EBAY_CLIENT_ID/SECRET to use its API)")
                continue
        if site.get("proxy"):
            if PROXY_SERVER:
                if use_proxy:
                    plan += [(site, t, "proxy") for t in PROXY_TERMS]
                else:
                    notes.append(f"{site['name']}: not this hour (searched every {PROXY_EVERY_HOURS} hours)")
                continue
            if ON_CLOUD:
                notes.append(f"{site['name']}: skipped (blocks cloud servers; add PROXY_SERVER to use the proxy)")
                continue
        plan += [(site, t, "direct") for t in terms]
    return plan, notes


async def search_everything(terms, use_proxy=True):
    from playwright.async_api import async_playwright

    stats = {}
    plan, notes = plan_pages(terms, use_proxy)
    for n in notes:
        log("  " + n)
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, args=["--disable-blink-features=AutomationControlled"])
        common = dict(user_agent=USER_AGENT, locale="en-AU", viewport={"width": 1366, "height": 900})
        contexts = {"direct": await browser.new_context(**common)}

        async def light(route):
            if route.request.resource_type in ("image", "media", "font"):
                await route.abort()
            else:
                await route.continue_()

        async def lightest(route):  # proxy data is paid per GB: skip everything not needed
            req = route.request
            if req.resource_type in ("image", "media", "font", "stylesheet", "texttrack", "eventsource", "websocket", "manifest", "other") \
                    or TRACKER_RE.search(req.url):
                await route.abort()
            else:
                await route.continue_()

        await contexts["direct"].route("**/*", light)
        if PROXY_SERVER and any(via == "proxy" for _, _, via in plan):
            server = PROXY_SERVER if "://" in PROXY_SERVER else "http://" + PROXY_SERVER
            user = PROXY_USERNAME
            if user and PROXY_COUNTRY and "__cr." not in user:
                user = f"{user}__cr.{PROXY_COUNTRY}"  # DataImpulse: pick the country in the user name
            proxy = {"server": server, "username": user or None, "password": PROXY_PASSWORD or None}

            async def proxy_context():
                ctx = await browser.new_context(proxy=proxy, **common)
                await ctx.route("**/*", lightest)
                return ctx
            contexts["proxy"] = proxy_context

        sem = asyncio.Semaphore(PARALLEL_PAGES)
        tasks = [fetch_page(contexts[via], s, t, sem, stats) for s, t, via in plan]
        results = []
        done = 0
        for coro in asyncio.as_completed(tasks):
            results.extend(await coro)
            done += 1
            if done % 25 == 0:
                log(f"  searched {done}/{len(tasks)} pages")
        await browser.close()
    return results, stats


CURRENCY_SYMBOL = {"USD": "$", "AUD": "A$", "GBP": "£", "CAD": "C$", "EUR": "€", "NZD": "NZ$"}


def ebay_api_search(terms, stats):
    """eBay's official Browse API: works from cloud servers, free (5,000 calls/day)."""
    if not (EBAY_CLIENT_ID and EBAY_CLIENT_SECRET):
        return []
    import base64
    try:
        cred = base64.b64encode(f"{EBAY_CLIENT_ID}:{EBAY_CLIENT_SECRET}".encode()).decode()
        req = urllib.request.Request(
            "https://api.ebay.com/identity/v1/oauth2/token", method="POST",
            data=b"grant_type=client_credentials&scope=https%3A%2F%2Fapi.ebay.com%2Foauth%2Fapi_scope",
            headers={"Authorization": f"Basic {cred}", "Content-Type": "application/x-www-form-urlencoded"})
        with urllib.request.urlopen(req, timeout=20) as r:
            token = json.load(r)["access_token"]
    except Exception as e:
        global EBAY_STATUS
        EBAY_STATUS = f"failed ({str(e)[:80]})"
        log(f"  ! eBay API sign-in failed (check EBAY_CLIENT_ID / EBAY_CLIENT_SECRET): {e}")
        return []
    out = []
    ebay_sites = sorted([s for s in SITES if s.get("ebay_api")], key=lambda s: s["ebay_api"] != "EBAY_AU")  # AU first: AUD prices
    for site in ebay_sites:
        st = stats.setdefault(site["name"], {"pages": 0, "raw": 0, "errors": 0})
        for term in terms:
            url = ("https://api.ebay.com/buy/browse/v1/item_summary/search?limit=100&sort=newlyListed&q="
                   + quote_plus(term))
            req = urllib.request.Request(url, headers={
                "Authorization": f"Bearer {token}", "X-EBAY-C-MARKETPLACE-ID": site["ebay_api"]})
            try:
                with urllib.request.urlopen(req, timeout=20) as r:
                    data = json.load(r)
            except Exception as e:
                st["errors"] += 1
                log(f"  ! {site['name']} API '{term}': {e}")
                continue
            st["pages"] += 1
            items = data.get("itemSummaries", []) or []
            st["raw"] += len(items)
            for it in items:
                price = it.get("price") or {}
                sym = CURRENCY_SYMBOL.get(price.get("currency"), (price.get("currency") or "") + " ")
                title = it.get("title", "")
                out.append((site, {
                    "url": (it.get("itemWebUrl") or "").split("?")[0],
                    "text": title,
                    "card": f"{title} | {sym}{price.get('value', '')} | {it.get('condition', '')}",
                    "img": (it.get("image") or {}).get("imageUrl", ""),
                    "alt": title,
                }, term))
            time.sleep(0.2)
    return out


def check_official_store():
    try:
        req = urllib.request.Request(OFFICIAL_STORE_JSON, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=20) as r:
            data = json.load(r)
    except Exception as e:
        log(f"  ! official store: {e}")
        return []
    out = []
    for prod in data.get("products", []):
        available = [v for v in prod.get("variants", []) if v.get("available")]
        if not available:
            continue
        sizes = ", ".join(v.get("title", "") for v in available)[:100]
        img = (prod.get("images") or [{}])[0].get("src", "")
        price = available[0].get("price")
        title = prod.get("title", "2016LYFE product")
        category, colour = categorize(title)
        out.append({
            "key": f"Official:{prod.get('id')}:{'/'.join(str(v.get('id')) for v in available)}",
            "site": "2016lyfe.com (OFFICIAL)",
            "url": f"https://2016lyfe.com/products/{prod.get('handle')}",
            "title": title, "price": f"${price}" if price else None,
            "price_num": _num(price) if price else None, "size": sizes,
            "category": category, "colour": 0xE74C3C, "img": img,
        })
    return out


# -------------------------------------------------------------- discord ---

def load_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def discord_post(webhook, payload):
    data = json.dumps(payload).encode("utf-8")
    for _ in range(5):
        req = urllib.request.Request(webhook, data=data, method="POST", headers={
            "Content-Type": "application/json", "User-Agent": "lyfe-monitor/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=20):
                return True
        except urllib.error.HTTPError as e:
            body = e.read() or b"{}"
            if e.code == 429:
                wait = json.loads(body).get("retry_after", 2)
                time.sleep(float(wait) + 0.5)
                continue
            log(f"  ! Discord refused a message: HTTP {e.code} {body[:200]!r}")
            return False
        except Exception as e:
            log(f"  ! Discord error: {e}")
            time.sleep(3)
    return False


def make_embed(item, note=None):
    fields = [{"name": "Price", "value": item["price"] or "?", "inline": True},
              {"name": "Size", "value": item["size"] or "?", "inline": True},
              {"name": "Site", "value": item["site"], "inline": True}]
    if note:
        fields.append({"name": "Note", "value": note, "inline": False})
    embed = {"title": item["title"][:250], "url": item["url"], "color": item["colour"],
             "fields": fields, "footer": {"text": item["category"]}}
    if item.get("img"):
        embed["thumbnail"] = {"url": item["img"]}
    return embed


def post_items(webhook, items, header):
    if not items:
        return
    order = {name: i for i, (name, _, _) in enumerate(CATEGORIES)}
    items = sorted(items, key=lambda it: (order.get(it["item"]["category"], 99), it["item"]["price_num"] or 0))
    first = True
    for i in range(0, len(items), 10):
        chunk = items[i:i + 10]
        payload = {"embeds": [make_embed(it["item"], it.get("note")) for it in chunk]}
        if first:
            payload["content"] = header
            first = False
        discord_post(webhook, payload)
        time.sleep(1.2)



# ------------------------------------------------- new / price changes ---

PRICE_CHANGE_MIN = 0.03   # ignore price moves under 3% (or under 1 unit)


def currency(price_text):
    m = re.match(r"[^\d]*", price_text or "")
    return (m.group(0) if m else "").strip() or "?"


def same_listing_key(it):
    """Site + title + price: catches sellers deleting and re-posting the same item."""
    title = re.sub(r"[^a-z0-9]+", " ", (it.get("title") or "").lower()).strip()
    return f"{it.get('key', '').split(':')[0]}|{title}|{it.get('price') or ''}"


def remember_details(entry, it):
    """Keep the picture, site and size so the full list can show them later."""
    for field in ("img", "site", "size"):
        if it.get(field):
            entry[field] = it[field]


def decide_posts(found, seen, now):
    """Post only listings never seen before and real price changes.
    Every price a listing has ever shown is remembered, so a price that flips back
    and forth (e.g. with/without a site fee) is never announced twice."""
    to_post = []
    relists = {same_listing_key({**v, "key": k}) for k, v in seen.items()}
    for key, it in found.items():
        old = seen.get(key)
        cur = currency(it["price"])
        if old is None:
            sk = same_listing_key(it)
            if sk not in relists:          # not a re-post of something already shown
                to_post.append({"item": it})
                relists.add(sk)
            hist = [it["price_num"]] if it["price_num"] else []
            seen[key] = {"title": it["title"], "price": it["price"], "price_num": it["price_num"],
                         "cur": cur, "hist": hist, "url": it["url"], "first_seen": now, "last_seen": now}
            remember_details(seen[key], it)
            continue

        new_p, old_p = it["price_num"], old.get("price_num")
        hist = old.get("hist")
        if hist is None:                   # saved before this version: learn quietly, no alert
            hist = [p for p in (old_p, new_p) if p]
        elif (new_p and old_p and cur == old.get("cur", cur)
              and abs(new_p - old_p) >= max(1.0, PRICE_CHANGE_MIN * old_p)
              and all(abs(new_p - h) > 0.01 for h in hist)):
            arrow = "📉 Price drop" if new_p < old_p else "📈 Price up"
            to_post.append({"item": it, "note": f"{arrow}: was {old.get('price')}"})
        if new_p and all(abs(new_p - h) > 0.01 for h in hist):
            hist = (hist + [new_p])[-20:]
        old.update({"title": it["title"], "url": it["url"], "last_seen": now, "cur": cur, "hist": hist})
        remember_details(old, it)
        if new_p and cur == old.get("cur", cur):
            old.update({"price": it["price"], "price_num": new_p})
        elif not old.get("price"):
            old.update({"price": it["price"], "price_num": new_p})
    return to_post


# --------------------------------------------------- show all listings ---

LIST_MAX_AGE_H = 36   # a listing still counts as for sale if a search found it this recently


def listing_ok(title):
    return bool(BRAND_RE.search(title) and not EXCLUDE_RE.search(title)
                and not (ONLY_CLOTHING and NON_CLOTHING_RE.search(title)))


def show_all(webhook):
    """Post every listing currently for sale with its picture, grouped by type, cheapest first."""
    seen = load_json(SEEN_FILE, {})
    cutoff = datetime.now(timezone.utc) - timedelta(hours=LIST_MAX_AGE_H)
    items, dupes = [], set()
    for key, v in seen.items():
        try:
            if datetime.fromisoformat(v["last_seen"]) < cutoff:
                continue
        except Exception:
            continue
        if not listing_ok(v.get("title", "")):
            continue
        sk = same_listing_key({**v, "key": key})
        if sk in dupes:
            continue
        dupes.add(sk)
        category, colour = categorize(v["title"])
        title = re.sub(r"^(about |over )?\d+\s+\w+\s+ago\s*(\([^)]*\))?\s*", "", v["title"], flags=re.I)
        items.append({"title": title, "url": v["url"], "price": v.get("price"), "price_num": v.get("price_num"),
                      "size": v.get("size"), "site": v.get("site") or key.split(":")[0],
                      "category": category, "colour": colour, "img": v.get("img", "")})
    if not items:
        discord_post(webhook, {"content": "📋 No listings found in the last day and a half."})
        return
    order = {name: i for i, (name, _, _) in enumerate(CATEGORIES)}
    items.sort(key=lambda it: (order.get(it["category"], 99), it["price_num"] or 0))
    counts = {}
    for it in items:
        counts[it["category"]] = counts.get(it["category"], 0) + 1
    summary = " · ".join(f"{name} {n}" for name, n in counts.items())
    for i in range(0, len(items), 10):
        embeds = []
        for it in items[i:i + 10]:
            e = make_embed(it)
            e.pop("thumbnail", None)
            if it["img"]:
                e["image"] = {"url": it["img"]}   # full-size picture
            embeds.append(e)
        payload = {"embeds": embeds}
        if i == 0:
            payload["content"] = f"📋 **All {len(items)} 2016LYFE listings for sale right now**\n{summary}"
        discord_post(webhook, payload)
        time.sleep(1.2)
    log(f"Posted {len(items)} listings to Discord ({sum(1 for it in items if it['img'])} with pictures).")

# ----------------------------------------------------------------- main ---

def setup():
    cfg = load_json(CONFIG_FILE, {})
    url = getpass.getpass("Paste your Discord webhook URL (hidden, press Enter): ").strip()
    if not re.match(r"https://(ptb\.|canary\.)?discord(app)?\.com/api/webhooks/\d+/[\w-]+", url):
        sys.exit("That doesn't look like a Discord webhook URL. Nothing saved.")
    cfg["webhook_url"] = url
    save_json(CONFIG_FILE, cfg)
    print(f"Saved to {CONFIG_FILE.name}. Keep that file private.")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--setup", action="store_true")
    ap.add_argument("--test", action="store_true")
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-backfill", action="store_true")
    ap.add_argument("--list", action="store_true", help="post every listing currently for sale")
    args = ap.parse_args()

    if args.setup:
        return setup()

    webhook = os.environ.get("DISCORD_WEBHOOK_URL", "").strip() or load_json(CONFIG_FILE, {}).get("webhook_url")
    if not webhook and not args.dry_run:
        sys.exit("No webhook saved yet. Run:  python lyfe_monitor.py --setup")

    if args.list:
        return show_all(webhook)

    if args.test:
        ok = discord_post(webhook, {"content": "✅ 2016LYFE monitor is connected. New listings will show up here."})
        print("Test message sent." if ok else "Test failed - check the webhook URL.")
        return

    lock = HERE / "running.lock"
    if lock.exists() and time.time() - lock.stat().st_mtime < 2 * 3600 and not args.dry_run:
        log("Another run is still going; skipping this one.")
        return
    lock.write_text(str(datetime.now()), encoding="utf-8")
    try:
        run(args, webhook)
    finally:
        try:
            lock.unlink()
        except Exception:
            pass


def run(args, webhook):
    terms = BRAND_TERMS if args.quick else BRAND_TERMS + PRODUCT_TERMS
    terms = list(dict.fromkeys(t.strip() for t in terms if t.strip()))
    log(f"Searching {len(terms)} terms x {len(SITES)} sites = {len(terms) * len(SITES)} pages")

    proxy_state = load_json(HEALTH_FILE, {}).get("_proxy", {})
    try:
        use_proxy = (datetime.now(timezone.utc) - datetime.fromisoformat(proxy_state["last"])
                     >= timedelta(hours=PROXY_EVERY_HOURS) - timedelta(minutes=15))
    except Exception:
        use_proxy = True
    raw, stats = asyncio.run(search_everything(terms, use_proxy))
    raw += ebay_api_search(terms if not args.quick else BRAND_TERMS, stats)
    found = {}
    for site, r, term in raw:
        item = evaluate(site, r)
        if item and item["key"] not in found:
            item["term"] = term
            found[item["key"]] = item
    for item in check_official_store():
        found.setdefault(item["key"], item)

    for name, s in stats.items():
        log(f"  {name:13s} pages={s['pages']:3d} links={s['raw']:4d} errors={s['errors']}")
    log(f"{len(found)} matching listings after filters")

    if args.dry_run:
        for it in sorted(found.values(), key=lambda x: (x["category"], x["site"])):
            print(f"- [{it['category']}] {it['title']} | {it['price']} | {it['size']} | {it['site']} | {it['url']}")
        return

    seen = load_json(SEEN_FILE, {})
    first_run = not seen
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    to_post = decide_posts(found, seen, now)

    if first_run and args.no_backfill:
        log(f"First run: remembered {len(found)} listings without posting.")
        discord_post(webhook, {"content": f"👀 2016LYFE monitor started. Watching {len(found)} current listings; "
                                          f"only new ones and price drops will be posted from now on."})
    elif to_post:
        header = (f"🧥 **{len(to_post)} 2016LYFE listings found** (first run - everything currently for sale)"
                  if first_run else f"🆕 **{len(to_post)} new 2016LYFE listing(s) / price change(s)**")
        log(f"Posting {len(to_post)} to Discord")
        post_items(webhook, to_post, header)
    else:
        log("Nothing new.")

    save_json(SEEN_FILE, seen)
    check_health(webhook, stats)
    proxy_sites = [s["name"] for s in SITES if s.get("proxy")]
    if use_proxy and any(stats.get(n, {}).get("raw") for n in proxy_sites):
        health = load_json(HEALTH_FILE, {})  # only counts once the proxy actually worked
        health["_proxy"] = {"last": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        save_json(HEALTH_FILE, health)


def check_health(webhook, stats):
    """Warn in Discord when a site keeps returning nothing (probably blocked), and when it recovers."""
    health = load_json(HEALTH_FILE, {})
    warnings, recovered = [], []
    for site in SITES:
        if site.get("experimental"):
            continue
        name = site["name"]
        if name not in stats:
            continue  # not searched this run (e.g. waiting for proxy/eBay keys)
        links = stats[name].get("raw", 0)
        h = health.setdefault(name, {"zero_runs": 0})
        if links == 0:
            h["zero_runs"] += 1
            if h["zero_runs"] == BLOCKED_AFTER_RUNS:
                warnings.append(name)
        else:
            if h["zero_runs"] >= BLOCKED_AFTER_RUNS:
                recovered.append(name)
            h["zero_runs"] = 0
        h["last_links"] = links
    msg = []
    if warnings:
        msg.append(f"⚠️ **Looks blocked:** {', '.join(warnings)} returned nothing {BLOCKED_AFTER_RUNS} runs in a row. "
                   f"Listings from there may be missed until it recovers - use that site's own saved-search alert meanwhile.")
    if recovered:
        msg.append(f"✅ **Working again:** {', '.join(recovered)}")
    if msg:
        discord_post(webhook, {"content": "\n".join(msg)})
    ebay_reminder(webhook, health)
    save_json(HEALTH_FILE, health)


def ebay_reminder(webhook, health):
    """On GitHub, eBay only works through its API. Remind in Discord once a day until the keys are added
    (or while eBay refuses them), and say so once when eBay starts working."""
    if not ON_CLOUD:
        return  # on a home PC eBay is searched directly
    state = health.setdefault("_ebay", {})
    now = datetime.now(timezone.utc)
    if EBAY_STATUS == "ok":
        if state.get("status") not in (None, "ok"):
            discord_post(webhook, {"content": "✅ **eBay is linked.** eBay AU, US, UK and CA are now searched every hour."})
        state.clear()
        state["status"] = "ok"
        return
    last = state.get("last_reminder")
    try:
        due = not last or now - datetime.fromisoformat(last) >= timedelta(hours=EBAY_REMINDER_HOURS) - timedelta(minutes=10)
    except Exception:
        due = True
    state["status"] = EBAY_STATUS
    if not due:
        return
    if EBAY_STATUS == "missing":
        text = ("🔔 **Reminder: eBay isn't linked yet**, so eBay AU / US / UK / CA aren't being searched.\n"
                "Once eBay approves your developer account:\n"
                "1. developer.ebay.com → create a **Production** keyset\n"
                "2. GitHub → lyfe-monitor repo → Settings → Secrets and variables → Actions\n"
                "3. Add `EBAY_CLIENT_ID` = App ID and `EBAY_CLIENT_SECRET` = Cert ID\n"
                f"_(This reminder repeats every {EBAY_REMINDER_HOURS} hours until eBay works.)_")
    else:
        text = (f"⚠️ **eBay keys are set but eBay refused them** - {EBAY_STATUS[7:-1] or 'sign-in failed'}.\n"
                "Check `EBAY_CLIENT_ID` is the **App ID** and `EBAY_CLIENT_SECRET` is the **Cert ID** "
                "from the **Production** keyset (not Sandbox).")
    if discord_post(webhook, {"content": text}):
        state["last_reminder"] = now.isoformat(timespec="seconds")


if __name__ == "__main__":
    main()
