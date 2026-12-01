#!/usr/bin/env python3
"""Download and maintain local Binance USD-M futures OHLCV history.

Usage:
  python3 scripts/local_feed.py --days 120
  python3 scripts/local_feed.py --incremental
"""

import argparse
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "libs"))
import pandas as pd
import requests

PAIRS = ["BTCUSDT", "ETHUSDT", "SOLUSDT"]
TFS = ["5m", "15m", "1h"]
API = "https://fapi.binance.com/fapi/v1/klines"
DATA = ROOT / "local" / "data"

COLS = ["open_time", "open", "high", "low", "close", "volume",
        "close_time", "quote_volume", "trades", "taker_base", "taker_quote", "ignore"]


def fetch(pair, tf, start_ms=None, end_ms=None, limit=1000):
    params = {"symbol": pair, "interval": tf, "limit": limit}
    if start_ms:
        params["startTime"] = start_ms
    if end_ms:
        params["endTime"] = end_ms
    for attempt in range(3):
        try:
            r = requests.get(API, params=params, timeout=25)
            r.raise_for_status()
            return r.json()
        except Exception:
            if attempt == 2:
                raise
            time.sleep(2 * (attempt + 1))


def to_frame(rows):
    df = pd.DataFrame(rows, columns=COLS)
    df["date"] = pd.to_datetime(df["open_time"], unit="ms", utc=True)
    for c in ("open", "high", "low", "close", "volume"):
        df[c] = pd.to_numeric(df[c])
    return df[["date", "open", "high", "low", "close", "volume"]]


def path(pair, tf):
    return DATA / f"{pair}_{tf}.feather"


def full_download(pair, tf, days):
    end = int(datetime.now(timezone.utc).timestamp() * 1000)
    start = end - days * 86400 * 1000
    frames = []
    cursor = start
    while cursor < end:
        rows = fetch(pair, tf, start_ms=cursor, end_ms=end)
        if not rows:
            break
        frames.append(to_frame(rows))
        last = rows[-1][0]
        if last <= cursor:
            break
        cursor = last + 1
        time.sleep(0.15)
    df = pd.concat(frames).drop_duplicates(subset=["date"]).sort_values("date")
    DATA.mkdir(parents=True, exist_ok=True)
    df.to_feather(path(pair, tf))
    return len(df)


def incremental(pair, tf):
    p = path(pair, tf)
    if not p.exists():
        return full_download(pair, tf, 120)
    old = pd.read_feather(p)
    last_ms = int(old["date"].max().timestamp() * 1000)
    rows = fetch(pair, tf, start_ms=last_ms)
    new = to_frame(rows)
    df = pd.concat([old, new]).drop_duplicates(subset=["date"]).sort_values("date")
    df.to_feather(p)
    return len(df) - len(old)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--days", type=int, default=120)
    ap.add_argument("--incremental", action="store_true")
    a = ap.parse_args()
    for pair in PAIRS:
        for tf in TFS:
            n = incremental(pair, tf) if a.incremental else full_download(pair, tf, a.days)
            print(f"{pair} {tf}: {n} {'new bars' if a.incremental else 'bars stored'}")


if __name__ == "__main__":
    main()
