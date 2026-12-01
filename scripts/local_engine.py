#!/usr/bin/env python3
"""Local multi-timeframe long/short paper engine. Runs on this PC, no real orders.

Usage:
  python3 scripts/local_engine.py --minutes 5
  python3 scripts/local_engine.py --pairs BTCUSDT ETHUSDT --timeframes 5m 15m 1h
"""

import argparse
import json
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "libs"))
import numpy as np
import pandas as pd
import requests

from local_feed import PAIRS, TFS, API, COLS, to_frame, incremental, DATA

STATE = ROOT / "local" / "state.json"
DB = ROOT / "local" / "trades.sqlite"
MAX_OPEN = 12
MAX_PER_PAIR = 3
LEVERAGE = 3
MARGIN_PCT = 0.005
TIME_EXIT_BARS = 24


def now_utc():
    return datetime.now(timezone.utc)


def log(msg):
    print(f"[{now_utc():%H:%M:%S}] {msg}", flush=True)


def load_state():
    if STATE.exists():
        return json.loads(STATE.read_text())
    return {
        "cash": 1000.0, "positions": [], "closed": [], "events": [],
        "equity_curve": [], "last_processed": {}, "updated_at": None,
    }


def save_state(state):
    state["updated_at"] = now_utc().isoformat(timespec="seconds")
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, default=str))


def init_db():
    con = sqlite3.connect(DB)
    con.execute("""CREATE TABLE IF NOT EXISTS trades (
        id TEXT PRIMARY KEY, pair TEXT, tf TEXT, side TEXT,
        open_time TEXT, open_price REAL, close_time TEXT, close_price REAL,
        stake REAL, pnl REAL, exit_reason TEXT, score INTEGER)""")
    con.commit()
    con.close()


def record_trade(pos, price, when, reason):
    pnl = (price - pos["open_price"]) / pos["open_price"] * pos["notional"]
    if pos["side"] == "SHORT":
        pnl = -pnl
    con = sqlite3.connect(DB)
    con.execute("INSERT OR REPLACE INTO trades VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", (
        pos["id"], pos["pair"], pos["tf"], pos["side"], pos["open_time"],
        pos["open_price"], when, price, pos["margin"], round(pnl, 4), reason,
        pos["score"],
    ))
    con.commit()
    con.close()
    return pnl


def score_bar(df):
    c = df["close"].astype(float)
    o = df["open"].astype(float)
    h = df["high"].astype(float)
    l = df["low"].astype(float)
    v = df["volume"].astype(float)

    ef = c.ewm(span=12, adjust=False).mean()
    es = c.ewm(span=45, adjust=False).mean()
    bias_fast = c.ewm(span=200, adjust=False).mean()
    bias_slow = c.ewm(span=800, adjust=False).mean()
    d = c.diff()
    ag = d.clip(lower=0).ewm(alpha=1 / 14, min_periods=14).mean()
    al = (-d.clip(upper=0)).ewm(alpha=1 / 14, min_periods=14).mean()
    rsi = 100 - (100 / (1 + ag / al.replace(0, np.nan)))
    vol_sma = v.rolling(20).mean()
    prev = c.shift(1)
    tr = pd.concat([(h - l), (h - prev).abs(), (l - prev).abs()], axis=1).max(axis=1)
    atr = tr.ewm(alpha=1 / 14, min_periods=14).mean()

    ov, hv, lv, cv = o.to_numpy(), h.to_numpy(), l.to_numpy(), c.to_numpy()
    body = np.abs(cv - ov)
    upper = hv - np.maximum(ov, cv)
    lower = np.minimum(ov, cv) - lv
    rng = np.where((hv - lv) == 0, np.nan, hv - lv)
    po, pc = np.roll(ov, 1), np.roll(cv, 1)
    bull_eng = bool(cv[-1] > ov[-1] and pc[-1] < po[-1] and cv[-1] > po[-1] and ov[-1] < pc[-1])
    bear_eng = bool(cv[-1] < ov[-1] and pc[-1] > po[-1] and cv[-1] < po[-1] and ov[-1] > pc[-1])
    pin_bull = bool(lower[-1] >= 2 * body[-1] and upper[-1] <= body[-1] and body[-1] / rng[-1] < 0.4)
    pin_bear = bool(upper[-1] >= 2 * body[-1] and lower[-1] <= body[-1] and body[-1] / rng[-1] < 0.4)
    near_sup = bool(lv[-1] <= l.rolling(20).min().iloc[-1] * 1.005)
    near_res = bool(hv[-1] >= h.rolling(20).max().iloc[-1] * 0.995)

    bull = bear = 0
    notes = []
    if cv[-1] > ef.iloc[-1] > es.iloc[-1]:
        bull += 20; notes.append("trend up")
    else:
        bear += 15; notes.append("trend down/flat")
    if cv[-1] > bias_slow.iloc[-1] and cv[-1] > bias_fast.iloc[-1]:
        bull += 15; notes.append("bias up")
    else:
        bear += 15; notes.append("bias down")
    if bull_eng or (pin_bull and near_sup):
        bull += 20; notes.append("bullish candle at support")
    if bear_eng or (pin_bear and near_res):
        bear += 20; notes.append("bearish candle at resistance")
    if cv[-1] > ef.iloc[-1] and cv[-1] > ov[-1]:
        bull += 15; notes.append("bullish continuation")
    if cv[-1] < ef.iloc[-1] and cv[-1] < ov[-1]:
        bear += 15; notes.append("bearish continuation")
    vr = float(v.iloc[-1] / vol_sma.iloc[-1]) if vol_sma.iloc[-1] else 0
    if vr >= 1.5:
        bull += 10; notes.append(f"volume {vr:.2f}x")
    else:
        bear += 5; notes.append(f"volume {vr:.2f}x weak")
    r = float(rsi.iloc[-1])
    if 30 < r < 68:
        bull += 10; notes.append(f"RSI {r:.1f} buy band")
    if r > 73:
        bear += 10; notes.append(f"RSI {r:.1f} overbought")
    direction = "LONG" if bull >= 60 and bear < 40 else "SHORT" if bear >= 50 and bull < 35 else "NONE"
    return {"bull": bull, "bear": bear, "direction": direction, "notes": notes,
            "price": float(c.iloc[-1]), "atr": float(atr.iloc[-1]), "rsi": r, "vol": vr}


def equity(state, prices):
    total = state["cash"]
    for p in state["positions"]:
        px = prices.get(p["pair"], p["open_price"])
        pnl = (px - p["open_price"]) / p["open_price"] * p["notional"]
        if p["side"] == "SHORT":
            pnl = -pnl
        total += p["margin"] + pnl
    return round(total, 2)


def manage(state, pair, tf, bar, sig, prices):
    ts = str(bar["date"])
    for pos in list(state["positions"]):
        if pos["pair"] != pair or pos["tf"] != tf:
            continue
        hit = False
        if pos["side"] == "LONG":
            if bar["low"] <= pos["stop"]:
                px, why = pos["stop"], "stop_loss"; hit = True
            elif bar["high"] >= pos["target2"]:
                px, why = pos["target2"], "target_2"; hit = True
        else:
            if bar["high"] >= pos["stop"]:
                px, why = pos["stop"], "stop_loss"; hit = True
            elif bar["low"] <= pos["target2"]:
                px, why = pos["target2"], "target_2"; hit = True
        held = (pd.Timestamp(ts) - pd.Timestamp(pos["open_time"])).total_seconds() / 60
        limit = TIME_EXIT_BARS * {"5m": 5, "15m": 15, "1h": 60}[tf]
        if not hit and held >= limit:
            px, why = float(bar["close"]), "time_exit"; hit = True
        if not hit and ((pos["side"] == "LONG" and sig["direction"] == "SHORT") or
                        (pos["side"] == "SHORT" and sig["direction"] == "LONG")):
            px, why = float(bar["close"]), "reverse_signal"; hit = True
        if hit:
            pnl = record_trade(pos, px, ts, why)
            state["cash"] += pos["margin"] + pnl
            state["closed"].append({**pos, "close_time": ts, "close_price": px,
                                    "exit_reason": why, "pnl": round(pnl, 4)})
            state["positions"] = [p for p in state["positions"] if p["id"] != pos["id"]]
            log(f"CLOSE {pair} {tf} {pos['side']} {pos['id'][-12:]} {why} @ {px:.4f} PnL {pnl:+.2f}")

    pair_count = sum(1 for p in state["positions"] if p["pair"] == pair)
    if sig["direction"] == "NONE" or len(state["positions"]) >= MAX_OPEN or pair_count >= MAX_PER_PAIR:
        return
    eq = equity(state, prices)
    margin = min(20.0, max(5.0, eq * MARGIN_PCT))
    if state["cash"] < margin:
        return
    px, atr = sig["price"], sig["atr"]
    if sig["direction"] == "LONG":
        stop, t1, t2 = px - 1.2 * atr, px + 1.0 * atr, px + 2.0 * atr
        side = "LONG"
    else:
        stop, t1, t2 = px + 1.2 * atr, px - 1.0 * atr, px - 2.0 * atr
        side = "SHORT"
    state["cash"] -= margin
    pos = {
        "id": f"{pair}_{tf}_{side}_{int(pd.Timestamp(ts).timestamp())}",
        "pair": pair, "tf": tf, "side": side, "open_time": ts, "open_price": px,
        "margin": margin, "notional": margin * LEVERAGE, "leverage": LEVERAGE,
        "stop": stop, "target1": t1, "target2": t2, "score": max(sig["bull"], sig["bear"]),
    }
    state["positions"].append(pos)
    log(f"OPEN {side} {pair} {tf} @ {px:.4f} stop {stop:.4f} target {t2:.4f} "
        f"score {pos['score']} | {', '.join(sig['notes'][:3])}")


def run(args):
    init_db()
    state = load_state()
    pairs, tfs = args.pairs, args.timeframes
    log(f"Local long/short paper engine started. pairs={pairs} tf={tfs} leverage={LEVERAGE}x")
    log("SIMULATION ONLY. No real orders.")
    deadline = time.monotonic() + args.minutes * 60 if args.minutes else None
    consecutive_errors = 0

    while True:
        if deadline and time.monotonic() >= deadline:
            log("Session finished.")
            break
        prices = {}
        for pair in pairs:
            for tf in tfs:
                try:
                    incremental(pair, tf)
                    df = pd.read_feather(DATA / f"{pair}_{tf}.feather")
                    tfmin = {"5m": 5, "15m": 15, "1h": 60}[tf]
                    df = df[pd.to_datetime(df["date"], utc=True) <=
                            pd.Timestamp.now(tz="UTC") - pd.Timedelta(minutes=tfmin)]
                    key = f"{pair}_{tf}"
                    last = state["last_processed"].get(key)
                    fresh = df[pd.to_datetime(df["date"], utc=True) > pd.Timestamp(last)] if last else df.tail(1)
                    if fresh.empty:
                        prices[pair] = float(df["close"].iloc[-1])
                        continue
                    for _, bar in fresh.iterrows():
                        prices[pair] = float(bar["close"])
                        sub = df[pd.to_datetime(df["date"], utc=True) <= bar["date"]]
                        if len(sub) < 850:
                            continue
                        sig = score_bar(sub)
                        if sig["direction"] != "NONE":
                            log(f"SIGNAL {pair} {tf} {sig['direction']} "
                                f"bull {sig['bull']} bear {sig['bear']} RSI {sig['rsi']:.1f}")
                        manage(state, pair, tf, bar, sig, prices)
                        state["last_processed"][key] = str(bar["date"])
                        state["events"].append({
                            "time": str(bar["date"]), "pair": pair, "tf": tf,
                            "direction": sig["direction"], "score": max(sig["bull"], sig["bear"]),
                            "notes": sig["notes"], "price": sig["price"], "rsi": sig["rsi"],
                        })
                    consecutive_errors = 0
                except Exception as exc:
                    consecutive_errors += 1
                    log(f"error {pair} {tf}: {exc}")
                    if consecutive_errors > 20:
                        log("too many errors, stopping")
                        break
        state["events"] = state["events"][-300:]
        state["equity_curve"].append({"time": now_utc().isoformat(timespec="seconds"),
                                      "equity": equity(state, prices)})
        state["equity_curve"] = state["equity_curve"][-500:]
        save_state(state)
        time.sleep(args.poll)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--minutes", type=int, default=0, help="0 = run until stopped")
    ap.add_argument("--poll", type=int, default=15)
    ap.add_argument("--pairs", nargs="+", default=PAIRS)
    ap.add_argument("--timeframes", nargs="+", default=TFS)
    run(ap.parse_args())


if __name__ == "__main__":
    main()
