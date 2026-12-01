#!/usr/bin/env python3
"""Cloud paper engine. Runs in GitHub Actions, simulates trades, commits state.

No exchange keys, no real orders. Binance public klines only.

Usage:
  python3 scripts/cloud_paper.py
"""

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
if (ROOT / "libs").exists():
    sys.path.insert(0, str(ROOT / "libs"))

import pandas as pd
import requests

import report

PAIRS = ["BTC/USDT", "ETH/USDT", "SOL/USDT"]
VARIANTS = ["SignalLab15", "SignalLab30", "SignalLab"]
DOCS = ROOT / "docs" / "data"
STATE_FILE = DOCS / "paper_state.json"
SUMMARY_FILE = DOCS / "paper.json"
ACTIVITY_FILE = DOCS / "cloud_activity.json"
HISTORY = DOCS / "history"
API = "https://api.kraken.com/0/public/OHLC"
KRAKEN_INTERVAL = {"15m": 15, "30m": 30, "1h": 60}
KRAKEN_PAIR = {"BTC/USDT": "XBTUSDT", "ETH/USDT": "ETHUSDT", "SOL/USDT": "SOLUSDT"}
STAKE = 100.0
MAX_OPEN = 3
HOLD_BARS = 120


def load_state():
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {
        "cash": 1000.0,
        "open_positions": [],
        "closed_trades": [],
        "equity_history": [],
        "last_processed": {},
        "updated_at": None,
    }


def save_state(state):
    state["updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    STATE_FILE.write_text(json.dumps(state, indent=2, default=str))


def fetch_klines(pair, tf, limit=120):
    """Public Kraken OHLC. Binance returns HTTP 451 from GitHub's US runners."""
    payload = None
    for attempt in range(3):
        try:
            r = requests.get(API, params={
                "pair": KRAKEN_PAIR[pair], "interval": KRAKEN_INTERVAL[tf],
            }, timeout=25)
            r.raise_for_status()
            payload = r.json()
            break
        except Exception:
            if attempt == 2:
                raise
            time.sleep(2 * (attempt + 1))
    if payload is None:
        raise RuntimeError("no Kraken response")
    if payload.get("error"):
        raise RuntimeError(f"Kraken error: {payload['error']}")
    rows = next(iter(payload["result"].values()))
    df = pd.DataFrame(rows, columns=[
        "time", "open", "high", "low", "close", "vwap", "volume", "count",
    ])
    df["date"] = pd.to_datetime(df["time"], unit="s", utc=True)
    for c in ("open", "high", "low", "close", "volume"):
        df[c] = pd.to_numeric(df[c])
    now = pd.Timestamp.now(tz="UTC")
    df = df[df["date"] <= now - pd.Timedelta(minutes=report.BAR_MINUTES[tf])]
    df = df.tail(limit)
    return df[["date", "open", "high", "low", "close", "volume"]]


def history_frame(pair, tf):
    snap = HISTORY / f"{pair.replace('/', '_')}_{tf}.csv"
    if not snap.exists():
        return None
    df = pd.read_csv(snap)
    df["date"] = pd.to_datetime(df["date"], utc=True)
    return df


def new_bars(state, pair, tf, fresh):
    key = f"{pair}_{tf}"
    last = state["last_processed"].get(key)
    if last:
        fresh = fresh[fresh["date"] > pd.Timestamp(last)]
    return fresh.sort_values("date")


def mark_to_market(state, prices):
    return state["cash"] + sum(
        pos["amount"] * prices.get(pos["pair"], pos["open_price"])
        for pos in state["open_positions"]
    )


def close_position(state, pos, price, reason, when):
    pnl = (price - pos["open_price"]) * pos["amount"]
    state["cash"] += pos["amount"] * price
    rec = dict(pos)
    rec.update({"close_price": price, "close_time": when, "exit_reason": reason,
                "profit_abs": round(pnl, 4),
                "profit_ratio": round(pnl / pos["stake"], 5) if pos["stake"] else 0})
    state["closed_trades"].append(rec)
    state["open_positions"] = [p for p in state["open_positions"] if p["id"] != pos["id"]]


def process(state, pair, strategy, frame, bar, events):
    tf = report.TF[strategy]
    p = report.params(strategy)
    sub = frame[frame["date"] <= bar["date"]]
    signal = report.compose(pair, strategy, p=p, with_news=False, frame=sub)
    if not signal:
        return
    prices = {pair: float(bar["close"])}
    actions = []

    for pos in list(state["open_positions"]):
        if pos["pair"] != pair or pos["strategy"] != strategy:
            continue
        hold = (pd.Timestamp(bar["date"]) - pd.Timestamp(pos["open_time"])).total_seconds() / 60
        if bar["low"] <= pos["stop"]:
            close_position(state, pos, pos["stop"], "stop_loss", str(bar["date"]))
            actions.append("EXIT stop_loss")
        elif bar["high"] >= pos["target2"]:
            close_position(state, pos, pos["target2"], "target_2", str(bar["date"]))
            actions.append("EXIT target_2")
        elif hold >= HOLD_BARS * report.BAR_MINUTES[tf]:
            close_position(state, pos, float(bar["close"]), "time_exit", str(bar["date"]))
            actions.append("EXIT time_exit")
        elif signal["direction"] == "BEARISH":
            close_position(state, pos, float(bar["close"]), "bearish_signal", str(bar["date"]))
            actions.append("EXIT bearish_signal")

    taken = any(pos["pair"] == pair and pos["strategy"] == strategy
                for pos in state["open_positions"])
    if signal["direction"] == "BULLISH" and not taken and len(state["open_positions"]) < MAX_OPEN:
        if state["cash"] >= STAKE:
            price = float(bar["close"])
            state["cash"] -= STAKE
            state["open_positions"].append({
                "id": f"{pair}_{strategy}_{int(pd.Timestamp(bar['date']).timestamp())}",
                "pair": pair, "strategy": strategy, "tf": tf,
                "open_time": str(bar["date"]), "open_price": price,
                "amount": STAKE / price, "stake": STAKE,
                "stop": signal["stop"], "target1": signal["target1"],
                "target2": signal["target2"], "score": signal["score"],
            })
            actions.append("ENTRY")

    events.append({
        "time": str(bar["date"]), "pair": pair, "strategy": strategy, "tf": tf,
        "direction": signal["direction"], "score": signal["score"],
        "bull": signal["bull"], "bear": signal["bear"],
        "price": round(signal["price"], 4), "rsi": round(signal["rsi"], 1),
        "volume_ratio": signal["vol_ratio"],
        "bias": "UP" if signal["bias_up"] else "DOWN",
        "pattern": "bullish" if signal["bull_pat"] else "bearish" if signal["bear_pat"] else "none",
        "evidence": signal["notes"][:4],
        "action": ", ".join(actions) if actions else "none",
    })
    state["last_processed"][f"{pair}_{tf}"] = str(bar["date"])


def main():
    state = load_state()
    prices = {}
    processed = 0
    events = []
    for pair in PAIRS:
        for strategy in VARIANTS:
            tf = report.TF[strategy]
            try:
                fresh = fetch_klines(pair, tf)
            except Exception as exc:
                print(f"skip {pair} {tf}: {exc}", file=sys.stderr)
                continue
            if fresh.empty:
                continue
            prices[pair] = float(fresh["close"].iloc[-1])
            hist = history_frame(pair, tf)
            frame = pd.concat([hist, fresh], ignore_index=True) if hist is not None else fresh
            frame = frame.drop_duplicates(subset=["date"]).sort_values("date")
            bars = new_bars(state, pair, tf, fresh)
            for _, bar in bars.iterrows():
                process(state, pair, strategy, frame, bar, events)
                processed += 1
            snap = HISTORY / f"{pair.replace('/', '_')}_{tf}.csv"
            HISTORY.mkdir(parents=True, exist_ok=True)
            frame.tail(900).to_csv(snap, index=False)

    equity = mark_to_market(state, prices)
    state["equity_history"].append({
        "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "equity": round(equity, 2),
    })
    state["equity_history"] = state["equity_history"][-500:]
    save_state(state)

    closed = state["closed_trades"]
    wins = [t for t in closed if t["profit_abs"] > 0]
    losses = [t for t in closed if t["profit_abs"] < 0]
    summary = {
        "updated_at": state["updated_at"],
        "cash": round(state["cash"], 2),
        "equity": round(equity, 2),
        "total_return_pct": round((equity - 1000) / 1000 * 100, 2),
        "open_positions": len(state["open_positions"]),
        "closed_trades": len(closed),
        "wins": len(wins),
        "losses": len(losses),
        "profit_abs": round(sum(t["profit_abs"] for t in closed), 2),
        "recent_trades": closed[-20:][::-1],
        "open_details": state["open_positions"],
        "equity_curve": state["equity_history"][-100:],
        "bars_processed_this_run": processed,
        "mode": "SIMULATION IN GITHUB ACTIONS. NO REAL ORDERS.",
    }
    SUMMARY_FILE.write_text(json.dumps(summary, indent=2, default=str))

    previous_events = []
    if ACTIVITY_FILE.exists():
        try:
            previous_events = json.loads(ACTIVITY_FILE.read_text()).get("recent_events", [])
        except (json.JSONDecodeError, AttributeError):
            previous_events = []
    merged = previous_events + events
    seen = set()
    unique = []
    for ev in reversed(merged):
        key = (ev.get("time"), ev.get("pair"), ev.get("strategy"))
        if key in seen:
            continue
        seen.add(key)
        unique.append(ev)
    unique = unique[:80]

    latest = {}
    for ev in unique:
        latest[f"{ev['pair']}_{ev['strategy']}"] = ev
    activity = {
        "updated_at": state["updated_at"],
        "bars_processed_this_run": processed,
        "last_signals": list(latest.values()),
        "recent_events": unique,
        "explanation": (
            "Each hourly GitHub Action fetches public Kraken candles, adds newly closed "
            "bars to the local history, then scores trend, higher-timeframe bias, "
            "candlestick pattern, volume and RSI. A bullish score opens a simulated long "
            "when cash and slot limits allow. Stop, target, time exit or a bearish signal "
            "closes it. No real orders."
        ),
    }
    ACTIVITY_FILE.write_text(json.dumps(activity, indent=2, default=str))

    print(json.dumps({k: summary[k] for k in
                      ("updated_at", "equity", "total_return_pct", "open_positions",
                       "closed_trades", "bars_processed_this_run")}, indent=2))


if __name__ == "__main__":
    main()
