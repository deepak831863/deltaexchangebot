"""Free live RSS news fetcher covering Crypto, RWA, Stocks, and Metals/Commodities."""

import hashlib
import re
import xml.etree.ElementTree as ET
from typing import Any

import httpx

USER_AGENT = "Mozilla/5.0 DeltaGridBot/1.0"

RSS_FEEDS: list[tuple[str, str]] = [
    ("crypto", "https://cointelegraph.com/rss"),
    ("rwa", "https://news.google.com/rss/search?q=tokenized+RWA+Ondo+BlackRock+crypto&hl=en-US&gl=US&ceid=US:en"),
    ("stocks", "https://news.google.com/rss/search?q=NVDA+AAPL+TSLA+GOOGL+MSFT+AMZN+stock+outlook&hl=en-US&gl=US&ceid=US:en"),
    ("commodities", "https://news.google.com/rss/search?q=gold+silver+crude+oil+price+outlook+macro&hl=en-US&gl=US&ceid=US:en"),
]

# Map keywords in headlines -> Delta Exchange India symbols
SYMBOL_KEYWORDS: list[tuple[list[str], str]] = [
    (["bitcoin", "btc"], "BTCUSD"),
    (["ethereum", "eth", "ether"], "ETHUSD"),
    (["solana", "sol"], "SOLUSD"),
    (["xrp", "ripple"], "XRPUSD"),
    (["bnb", "binance coin"], "BNBUSD"),
    (["dogecoin", "doge"], "DOGEUSD"),
    (["gold", "xaut", "paxg", "bullion"], "XAUTUSD"),
    (["silver", "xag", "slvon"], "SLVONUSD"),
    (["crude", "oil", "wti", "brent", "opec"], "OILUSD"),
    (["nvidia", "nvda"], "NVDABUSD"),
    (["apple", "aapl"], "AAPLBUSD"),
    (["tesla", "tsla"], "TSLABUSD"),
    (["google", "alphabet", "googl"], "GOOGLBUSD"),
    (["microsoft", "msft"], "MSFTBUSD"),
    (["amazon", "amzn"], "AMZNBUSD"),
    (["meta ", "meta's", "facebook", "zuckerberg"], "METABUSD"),
    (["palantir", "pltr"], "PLTRBUSD"),
    (["coinbase", "coin stock", "coin share"], "COINBUSD"),
    (["microstrategy", "strategy", "mstr"], "MSTRBUSD"),
    (["s&p 500", "s&p500", "spy"], "SPYBUSD"),
    (["nasdaq", "qqq"], "QQQBUSD"),
    (["intel", "intc"], "INTCBUSD"),
    (["amd"], "AMDBUSD"),
    (["tsmc", "tsm"], "TSMBUSD"),
    (["arm "], "ARMBUSD"),
    (["oracle", "orcl"], "ORCLBUSD"),
    (["broadcom", "avgo"], "AVGOBUSD"),
    (["robinhood", "hood"], "HOODBUSD"),
]

_HTML_RE = re.compile(r"<[^>]+>")


def _clean_text(raw: str | None) -> str:
    if not raw:
        return ""
    txt = _HTML_RE.sub(" ", raw)
    txt = re.sub(r"\s+", " ", txt).strip()
    return txt[:400]


def headline_hash(title: str, url: str = "") -> str:
    key = re.sub(r"\s+", " ", title.lower().strip())[:160]
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]


def detect_symbols(text: str) -> list[str]:
    low = f" {text.lower()} "
    matched: list[str] = []
    for kws, sym in SYMBOL_KEYWORDS:
        if any(re.search(rf"(?<![a-z0-9]){re.escape(k.strip())}(?![a-z0-9])", low) for k in kws) and sym not in matched:
            matched.append(sym)
    return matched[:6]


async def fetch_latest_news(limit_per_feed: int = 8) -> list[dict[str, Any]]:
    """Fetch recent news items across Crypto, RWA, Stocks, and Metals."""
    items: list[dict[str, Any]] = []
    seen_hashes: set[str] = set()

    async with httpx.AsyncClient(
        timeout=10.0,
        headers={"User-Agent": USER_AGENT, "Accept": "application/rss+xml, application/xml, text/xml"},
        follow_redirects=True,
    ) as client:
        for category, url in RSS_FEEDS:
            try:
                resp = await client.get(url)
                if resp.status_code != 200:
                    continue
                root = ET.fromstring(resp.content)
                for node in root.findall(".//item")[:limit_per_feed]:
                    title = _clean_text(node.findtext("title"))
                    link = (node.findtext("link") or "").strip()
                    desc = _clean_text(node.findtext("description"))
                    pub_date = (node.findtext("pubDate") or "").strip()
                    if not title:
                        continue
                    h = headline_hash(title, link)
                    if h in seen_hashes:
                        continue
                    seen_hashes.add(h)
                    combined = f"{title} {desc}"
                    items.append({
                        "dedupe_hash": h,
                        "title": title,
                        "summary": desc,
                        "url": link,
                        "pub_date": pub_date,
                        "category": category,
                        "matched_symbols": detect_symbols(combined),
                    })
            except Exception:
                continue
    return items
