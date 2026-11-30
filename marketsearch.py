#!/usr/bin/env python3
"""Free, keyless market research CLI: Google News RSS + DuckDuckGo + Binance ticker.

Usage:
  python3 marketsearch.py news "bitcoin ETF flows" --hours 48 --limit 12
  python3 marketsearch.py web "Nvidia earnings expectations" --limit 8
  python3 marketsearch.py scan BTC ETH NVDA --hours 24 --limit 5
  python3 marketsearch.py price BTCUSDT

No API keys. No paid quota. Outputs plain text or --json.
"""

import argparse
import json
import sys
import urllib.parse
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import xml.etree.ElementTree as ET

import requests
from bs4 import BeautifulSoup

UA = {"User-Agent": "Mozilla/5.0 (compatible; market-research/1.0)"}
GN = "https://news.google.com/rss/search"
DDG = "https://lite.duckduckgo.com/lite/"


def _clip(text, n=220):
    text = " ".join((text or "").split())
    return text[:n] + ("..." if len(text) > n else "")


def news(query, hours=48, limit=12):
    url = GN + "?" + urllib.parse.urlencode(
        {"q": query, "hl": "en-US", "gl": "US", "ceid": "US:en"}
    )
    r = requests.get(url, headers=UA, timeout=20)
    r.raise_for_status()
    root = ET.fromstring(r.content)
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours) if hours else None
    out = []
    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        pub = item.findtext("pubDate") or ""
        src_el = item.find("source")
        source = (src_el.text or "") if src_el is not None else ""
        try:
            dt = parsedate_to_datetime(pub).astimezone(timezone.utc)
            stamp = dt.strftime("%Y-%m-%d %H:%M UTC")
        except Exception:
            dt, stamp = None, pub
        if cutoff and dt and dt < cutoff:
            continue
        out.append(
            {"title": title, "source": source, "time": stamp,
             "iso": dt.isoformat() if dt else None, "url": link}
        )
        if len(out) >= limit:
            break
    return out


def web(query, limit=8):
    r = requests.post(DDG, headers=UA, data={"q": query}, timeout=20)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    out = []
    for row in soup.select("tr"):
        a = row.select_one("a.result-link")
        if not a:
            continue
        snippet_el = row.select_one("td.result-snippet")
        out.append(
            {"title": a.get_text(" ", strip=True),
             "url": urllib.parse.urljoin(DDG, a.get("href", "")),
             "snippet": _clip(snippet_el.get_text(" ", strip=True)) if snippet_el else ""}
        )
        if len(out) >= limit:
            break
    return out


def price(symbol):
    sym = symbol.upper().replace("/", "").replace("-", "")
    url = "https://api.binance.com/api/v3/ticker/24hr"
    r = requests.get(url, headers=UA, params={"symbol": sym}, timeout=20)
    r.raise_for_status()
    d = r.json()
    return {
        "symbol": d["symbol"],
        "price": d["lastPrice"],
        "change_24h_pct": d["priceChangePercent"],
        "high_24h": d["highPrice"],
        "low_24h": d["lowPrice"],
        "quote_volume_24h": d["quoteVolume"],
    }


def render(kind, rows):
    if not rows:
        print("No results.")
        return
    if kind == "news":
        for i, x in enumerate(rows, 1):
            print(f"{i}. [{x['time']}] {x['title']}")
            print(f"   {x['source']}  {x['url']}")
    elif kind == "web":
        for i, x in enumerate(rows, 1):
            print(f"{i}. {x['title']}")
            print(f"   {x['url']}")
            if x["snippet"]:
                print(f"   {x['snippet']}")
    elif kind == "price":
        for k, v in rows.items():
            print(f"{k}: {v}")


def main():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("command", choices=["news", "web", "scan", "price"])
    p.add_argument("terms", nargs="+")
    p.add_argument("--hours", type=int, default=48, help="news recency window (0 = no filter)")
    p.add_argument("--limit", type=int, default=12)
    p.add_argument("--json", action="store_true")
    a = p.parse_args()

    try:
        if a.command == "news":
            rows = news(" ".join(a.terms), a.hours, a.limit)
            out = json.dumps(rows, indent=2) if a.json else None
            if out:
                print(out)
            else:
                render("news", rows)
        elif a.command == "web":
            rows = web(" ".join(a.terms), a.limit)
            if a.json:
                print(json.dumps(rows, indent=2))
            else:
                render("web", rows)
        elif a.command == "scan":
            rows = []
            for t in a.terms:
                for x in news(t, a.hours, a.limit):
                    rows.append({"ticker": t.upper(), **x})
            rows.sort(key=lambda x: x["iso"] or "", reverse=True)
            if a.json:
                print(json.dumps(rows, indent=2))
            else:
                for x in rows:
                    print(f"[{x['ticker']}] [{x['time']}] {x['title']}")
                if not rows:
                    print("No results.")
        elif a.command == "price":
            rows = price(a.terms[0])
            if a.json:
                print(json.dumps(rows, indent=2))
            else:
                render("price", rows)
    except Exception as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
