#!/usr/bin/env python3
"""Generate the JSON feed for the static dashboard, plus compact history snapshots.

Usage:
  python3 scripts/publish_site.py --no-news
  python3 scripts/publish_site.py            # includes live news scoring when available
"""

import argparse
import json
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
if (ROOT / "libs").exists():
    sys.path.insert(0, str(ROOT / "libs"))

import pandas as pd

import report

PAIRS = ["BTC/USDT", "ETH/USDT", "SOL/USDT"]
VARIANTS = ["SignalLab15", "SignalLab30", "SignalLab"]
SITE = ROOT / "site"
HISTORY = SITE / "data" / "history"
OUT = SITE / "data" / "data.json"
LOG = ROOT / "user_data" / "results" / "learn_log.jsonl"


def get_frame(symbol, tf, refresh):
    stem = f"{symbol.replace('/', '_')}_{tf}"
    snap = HISTORY / f"{stem}.csv"
    full = report.load(symbol, tf)
    df = full if full is not None else (pd.read_csv(snap) if snap.exists() else None)
    if df is None:
        return None
    if refresh and len(df) > 900:
        HISTORY.mkdir(parents=True, exist_ok=True)
        df.tail(900).to_csv(snap, index=False)
    return df.tail(900)


def read_log():
    if not LOG.exists():
        return []
    rows = []
    for line in LOG.read_text().splitlines():
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            pass
    return rows


def leaderboard(rows):
    out = []
    for v in VARIANTS:
        entries = [r for r in rows
                   if r.get("phase") in ("verify", "walkforward")
                   and r.get("strategy") == v and r.get("trades", 0) > 0]
        if not entries:
            out.append({"strategy": v, "runs": 0, "pass": 0, "avg_expectancy": None,
                        "avg_trades": None, "last_test": None, "status": "NO DATA"})
            continue
        passes = sum(1 for r in entries if r.get("verdict") == "PASS")
        out.append({
            "strategy": v,
            "runs": len(entries),
            "pass": passes,
            "avg_expectancy": round(statistics.mean(
                [r.get("expectancy_pct", 0) for r in entries]), 3),
            "avg_trades": round(statistics.mean([r.get("trades", 0) for r in entries])),
            "last_test": entries[-1].get("test") or entries[-1].get("timerange"),
            "status": "QUALIFIED" if passes >= 2 and len(entries) >= 3 else "NOT QUALIFIED",
        })
    return out


def recent_runs(rows):
    picks = [r for r in rows
             if r.get("phase") in ("verify", "walkforward", "optimize", "promote")]
    picks = [r for r in picks if r.get("strategy") in VARIANTS]
    out = []
    for r in picks[-12:][::-1]:
        out.append({
            "time": r.get("time"), "phase": r.get("phase"),
            "strategy": r.get("strategy"),
            "window": r.get("test") or r.get("train"),
            "trades": r.get("trades"), "win_rate": r.get("win_rate"),
            "expectancy_pct": r.get("expectancy_pct"),
            "profit_factor": r.get("profit_factor"),
            "max_dd_pct": r.get("max_dd_pct"),
            "verdict": r.get("verdict"),
            "epochs": r.get("epochs"),
        })
    return out


def data_status():
    out = []
    for tf in ("15m", "30m", "1h"):
        row = {"timeframe": tf, "pairs": []}
        for pair in PAIRS:
            df = get_frame(pair, tf, refresh=False)
            if df is None:
                row["pairs"].append({"pair": pair, "bars": 0, "from": None, "to": None})
            else:
                dates = pd.to_datetime(df["date"], utc=True)
                row["pairs"].append({
                    "pair": pair, "bars": len(df),
                    "from": str(dates.min()), "to": str(dates.max()),
                })
        out.append(row)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--no-news", action="store_true")
    ap.add_argument("--no-snapshots", action="store_true")
    a = ap.parse_args()

    cards = []
    for v in VARIANTS:
        p = report.params(v)
        for pair in PAIRS:
            frame = get_frame(pair, report.TF[v], refresh=not a.no_snapshots)
            c = report.compose(pair, v, p=p, with_news=not a.no_news, frame=frame)
            if c is None:
                cards.append({"symbol": pair, "strategy": v, "direction": "NO DATA",
                              "score": None, "notes": ["No candle data available."]})
                continue
            c["news"] = None if a.no_news else c["news"]
            cards.append(c)

    rows = read_log()
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "mode": "SIMULATION ONLY. No real orders are placed.",
        "pairs": PAIRS,
        "variants": [{"strategy": v, "timeframe": report.TF[v]} for v in VARIANTS],
        "cards": cards,
        "leaderboard": leaderboard(rows),
        "recent_runs": recent_runs(rows),
        "data_status": data_status(),
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, indent=2, default=str))
    print(f"Wrote {OUT.relative_to(ROOT)} with {len(cards)} cards at {payload['generated_at']}")


if __name__ == "__main__":
    main()
