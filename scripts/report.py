#!/usr/bin/env python3
"""On-demand signal card and shared scoring logic for 15m / 30m / 1h variants.

Usage:
  python3 scripts/report.py BTC/USDT
  python3 scripts/report.py BTC/USDT ETH/USDT --strategy SignalLab15
"""

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if (ROOT / "libs").exists():
    sys.path.insert(0, str(ROOT / "libs"))

import numpy as np
import pandas as pd

DATA = ROOT / "user_data" / "data" / "binance"
NEWS_LOCAL = ROOT / "marketsearch.py"
NEWS_PARENT = ROOT.parent / "marketsearch.py"
TF = {"SignalLab15": "15m", "SignalLab30": "30m", "SignalLab": "1h"}
BAR_MINUTES = {"15m": 15, "30m": 30, "1h": 60}
DEFAULTS = {
    "ema_fast": 12, "ema_slow": 45, "buy_rsi_min": 30, "buy_rsi_max": 68,
    "vol_mult": 1.5, "pattern_mode": "both", "entry_mode": "both", "sell_rsi": 73,
}
BULL_WORDS = ("bullish", "surge", "rally", "inflow", "approve", "upgrade",
              "breakout", "reclaim", "record high", "adoption")
BEAR_WORDS = ("bearish", "crash", "drop", "outflow", "reject", "hack",
              "exploit", "liquidation", "selloff", "plunge", "worst")


def params(strategy):
    p = dict(DEFAULTS)
    f = ROOT / "user_data" / "strategies" / f"{strategy}.json"
    if f.exists():
        p.update(json.loads(f.read_text()).get("params", {}))
    return p


def rsi(close, period=14):
    d = close.diff()
    ag = d.clip(lower=0).ewm(alpha=1 / period, min_periods=period).mean()
    al = (-d.clip(upper=0)).ewm(alpha=1 / period, min_periods=period).mean()
    return 100 - (100 / (1 + ag / al.replace(0, np.nan)))


def load(symbol, timeframe):
    files = sorted(DATA.glob(f"{symbol.replace('/', '_')}-{timeframe}*.feather"))
    return pd.read_feather(files[-1]) if files else None


def analyze(symbol, strategy, p, frame=None):
    tf = TF[strategy]
    df = frame if frame is not None else load(symbol, tf)
    if df is None:
        return None
    now = pd.Timestamp.now(tz="UTC")
    df = df[pd.to_datetime(df["date"], utc=True) <=
            now - pd.Timedelta(minutes=BAR_MINUTES[tf])]
    if len(df) < 850:
        return None

    c = df["close"].astype(float); o = df["open"].astype(float)
    h = df["high"].astype(float); l = df["low"].astype(float); v = df["volume"].astype(float)

    ef = c.ewm(span=int(p["ema_fast"]), adjust=False).mean()
    es = c.ewm(span=int(p["ema_slow"]), adjust=False).mean()
    bias_fast = c.ewm(span=200, adjust=False).mean()
    bias_slow = c.ewm(span=800, adjust=False).mean()
    rsi_v = rsi(c)
    vol_sma = v.rolling(20).mean()
    prev = c.shift(1)
    tr = pd.concat([(h - l), (h - prev).abs(), (l - prev).abs()], axis=1).max(axis=1)
    atr = tr.ewm(alpha=1 / 14, min_periods=14).mean().iloc[-1]

    ov, hv, lv, cv = o.to_numpy(), h.to_numpy(), l.to_numpy(), c.to_numpy()
    body = np.abs(cv - ov)
    upper = hv - np.maximum(ov, cv)
    lower = np.minimum(ov, cv) - lv
    rng = np.where((hv - lv) == 0, np.nan, hv - lv)
    po, pc = np.roll(ov, 1), np.roll(cv, 1)
    bull_engulf = bool(cv[-1] > ov[-1] and pc[-1] < po[-1] and cv[-1] > po[-1] and ov[-1] < pc[-1])
    bear_engulf = bool(cv[-1] < ov[-1] and pc[-1] > po[-1] and cv[-1] < po[-1] and ov[-1] > pc[-1])
    swing_low = l.rolling(20).min().iloc[-1]
    swing_high = h.rolling(20).max().iloc[-1]
    pin_bull = bool(lower[-1] >= 2 * body[-1] and upper[-1] <= body[-1] and body[-1] / rng[-1] < 0.4)
    pin_bear = bool(upper[-1] >= 2 * body[-1] and lower[-1] <= body[-1] and body[-1] / rng[-1] < 0.4)
    near_sup = bool(lv[-1] <= swing_low * 1.005)
    near_res = bool(hv[-1] >= swing_high * 0.995)

    mode = p.get("pattern_mode", "both")
    bull_pat = bull_engulf or (mode in ("pinbar", "both") and pin_bull and near_sup)
    bear_pat = bear_engulf or (mode in ("pinbar", "both") and pin_bear and near_res)

    return {
        "tf": tf, "bar_time": str(pd.to_datetime(df["date"].iloc[-1])),
        "close": float(c.iloc[-1]), "atr": float(atr), "rsi": float(rsi_v.iloc[-1]),
        "vol_ratio": round(float(v.iloc[-1] / vol_sma.iloc[-1]), 2) if vol_sma.iloc[-1] else 0,
        "bias": float(bias_slow.iloc[-1]),
        "bull_pat": bull_pat, "bear_pat": bear_pat, "bull_engulf": bull_engulf,
        "bear_engulf": bear_engulf, "pin_bull": pin_bull, "pin_bear": pin_bear,
        "trend_up": bool(c.iloc[-1] > ef.iloc[-1] > es.iloc[-1]),
        "bias_up": bool(c.iloc[-1] > bias_slow.iloc[-1] and c.iloc[-1] > bias_fast.iloc[-1]),
        "vol_ok": bool(v.iloc[-1] > vol_sma.iloc[-1] * float(p["vol_mult"])),
        "rsi_buy": bool(float(p["buy_rsi_min"]) < rsi_v.iloc[-1] < float(p["buy_rsi_max"])),
        "rsi_sell": bool(rsi_v.iloc[-1] > float(p["sell_rsi"])),
    }


def news_sentiment(symbol, hours=12):
    tool = NEWS_LOCAL if NEWS_LOCAL.exists() else NEWS_PARENT
    if not tool.exists():
        return None
    try:
        out = subprocess.run(
            [sys.executable, str(tool), "news", symbol.split("/")[0] + " crypto price",
             "--hours", str(hours), "--limit", "10", "--json"],
            capture_output=True, text=True, timeout=40,
        ).stdout
        rows = json.loads(out)
    except Exception:
        return None
    score, hits = 0, []
    for r in rows:
        t = r.get("title", "").lower()
        s = sum(w in t for w in BULL_WORDS) - sum(w in t for w in BEAR_WORDS)
        if s:
            score += s
            hits.append({"time": r.get("time"), "source": r.get("source"),
                         "title": r.get("title")})
    return {"score": max(-3, min(3, score)), "headline_count": len(rows), "flagged": hits[:5]}


def compose(symbol, strategy, p=None, with_news=True, frame=None):
    p = p or params(strategy)
    r = analyze(symbol, strategy, p, frame=frame)
    if r is None:
        return None
    bull = bear = 0
    notes = []
    if r["trend_up"]:
        bull += 20; notes.append(f"{r['tf']} trend up: close above fast and slow EMA (+20)")
    else:
        bear += 15; notes.append(f"{r['tf']} trend down or flat (+15 bear)")
    if r["bias_up"]:
        bull += 15; notes.append("Higher-timeframe bias up: price above slow EMA (+15)")
    else:
        bear += 15; notes.append("Higher-timeframe bias down (+15 bear)")
    if r["bull_pat"]:
        bull += 20
        notes.append(f"Bullish candle ({'engulfing' if r['bull_engulf'] else 'pin bar at support'}) (+20)")
    if r["bear_pat"]:
        bear += 20
        notes.append(f"Bearish candle ({'engulfing' if r['bear_engulf'] else 'shooting star at resistance'}) (+20 bear)")
    if r["vol_ok"]:
        bull += 10; notes.append(f"Volume {r['vol_ratio']}x average (+10)")
    else:
        bear += 5; notes.append(f"Volume only {r['vol_ratio']}x average (+5 bear)")
    if r["rsi_buy"]:
        bull += 10; notes.append(f"RSI {r['rsi']:.1f} in buy band (+10)")
    if r["rsi_sell"]:
        bear += 10; notes.append(f"RSI {r['rsi']:.1f} overbought (+10 bear)")
    news = news_sentiment(symbol) if with_news else None
    if news:
        if news["score"] > 0:
            bull += 10; notes.append(f"News tone positive ({news['score']}) (+10)")
        elif news["score"] < 0:
            bear += 10; notes.append(f"News tone negative ({news['score']}) (+10 bear)")
        else:
            notes.append(f"News tone neutral ({news['headline_count']} headlines)")

    score = max(bull, bear)
    if bull >= 60 and bear < 40:
        direction = "BULLISH"
    elif bear >= 60 and bull < 40:
        direction = "BEARISH"
    else:
        direction = "NO TRADE"
    px, atr = r["close"], r["atr"]
    stop = px * (1 + 0.045) if direction == "BEARISH" else px * (1 - 0.045)
    if direction == "BEARISH":
        t1, t2 = px * (1 - 0.01), px * (1 - 0.03)
    else:
        t1, t2 = px * 1.01, px * 1.03
    rr = abs(px - t2) / abs(px - stop) if stop != px else 0
    return {
        "symbol": symbol, "strategy": strategy, "tf": r["tf"], "direction": direction,
        "score": score, "bull": bull, "bear": bear, "bar_time": r["bar_time"],
        "price": px, "atr": atr, "rsi": r["rsi"], "vol_ratio": r["vol_ratio"],
        "bias_up": r["bias_up"], "bias": r["bias"], "notes": notes, "news": news,
        "bull_pat": r["bull_pat"], "bear_pat": r["bear_pat"],
        "bull_engulf": r["bull_engulf"], "bear_engulf": r["bear_engulf"],
        "entry_low": px - 0.25 * atr if direction != "NO TRADE" else None,
        "entry_high": px + 0.25 * atr if direction != "NO TRADE" else None,
        "stop": stop if direction != "NO TRADE" else None,
        "target1": t1 if direction != "NO TRADE" else None,
        "target2": t2 if direction != "NO TRADE" else None,
        "rr": rr if direction != "NO TRADE" else None,
    }


def card(a):
    c = compose(a.symbol, a.strategy, with_news=not a.no_news)
    if c is None:
        print(f"{a.symbol}: insufficient data for {TF[a.strategy]}. "
              "Run: python3 scripts/learn.py download --days 500")
        return
    print("=" * 72)
    print(f"SIGNAL CARD — {c['symbol']} [{c['strategy']} / {c['tf']}] — "
          f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M UTC}")
    print("=" * 72)
    print(f"Direction : {c['direction']}")
    print(f"Score     : {c['score']}/100   (bull {c['bull']} | bear {c['bear']})")
    print(f"Last bar  : {c['bar_time']} (closed {c['tf']})")
    print(f"Price     : {c['price']:,.2f}   ATR: {c['atr']:,.2f}   "
          f"RSI: {c['rsi']:.1f}   Vol: {c['vol_ratio']}x")
    print(f"HTF bias  : {'UP' if c['bias_up'] else 'DOWN'} (slow EMA: {c['bias']:,.2f})")
    print("\nEVIDENCE")
    for n in c["notes"]:
        print("  -", n)
    if c["news"] and c["news"]["flagged"]:
        print("\n  Headlines driving the news score:")
        for h in c["news"]["flagged"]:
            print(f"    [{h['time']}] {h['source']}: {h['title'][:100]}")
    if c["direction"] == "NO TRADE":
        print("\nSETUP     : none. Standing aside is a valid decision.")
    else:
        print("\nSETUP")
        print(f"  Entry zone: {c['entry_low']:,.2f} – {c['entry_high']:,.2f}")
        print(f"  Stop      : {c['stop']:,.2f} (-4.5% from close)")
        print(f"  Target 1  : {c['target1']:,.2f}   Target 2: {c['target2']:,.2f}")
        print(f"  R:R (T2)  : {c['rr']:.2f} : 1")
    print("\nYOUR CALL: you decide. Analysis, not advice.")
    print("=" * 72 + "\n")


def main():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("symbols", nargs="+")
    p.add_argument("--strategy", default="SignalLab", choices=list(TF))
    p.add_argument("--no-news", action="store_true")
    a = p.parse_args()
    for s in a.symbols:
        a.symbol = s
        card(a)


if __name__ == "__main__":
    main()
