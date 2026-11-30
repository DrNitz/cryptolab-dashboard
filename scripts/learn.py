#!/usr/bin/env python3
"""Crypto strategy learning loop: download -> optimize -> out-of-sample verify -> promote.

Three execution variants: SignalLab15 (15m), SignalLab30 (30m), SignalLab (1h).
All runs use freqtrade dry-run data. No real orders are ever placed.

Usage:
  python3 scripts/learn.py download --days 500
  python3 scripts/learn.py optimize --strategy SignalLab15 --train 20250101-20250930 --epochs 200
  python3 scripts/learn.py verify   --strategy SignalLab15 --test 20251001-20251231
  python3 scripts/learn.py walkforward --strategy SignalLab30 --train-days 120 --test-days 30 --folds 6 --epochs 80
  python3 scripts/learn.py rank [--strategy SignalLab15] [--all]
  python3 scripts/learn.py promote --strategy SignalLab15 --index 1
  python3 scripts/learn.py paper --strategy SignalLab15 --start | --stop | --status
"""

import argparse
import glob
import json
import os
import signal
import subprocess
import sys
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "libs"))

import numpy as np

FT = ROOT / "ft"
USERDATA = ROOT / "user_data"
CONFIG = USERDATA / "config.json"
LOG = USERDATA / "results" / "learn_log.jsonl"
PID = USERDATA / "paper.pid"
PAPER_LOG = USERDATA / "logs" / "paper.log"
VARIANTS = ["SignalLab15", "SignalLab30", "SignalLab"]


def params_file(strategy):
    return USERDATA / "strategies" / f"{strategy}.json"


def run(args, log_path=None):
    cmd = [str(FT)] + args
    log_path = Path(log_path) if log_path else None
    if log_path:
        log_path.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True)
    out = proc.stdout + "\n" + proc.stderr
    if log_path:
        log_path.write_text(out)
    if proc.returncode != 0:
        print(out[-4000:], file=sys.stderr)
        raise SystemExit(f"command failed ({proc.returncode}): {' '.join(cmd)}")
    return out


def append_log(record):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a") as f:
        f.write(json.dumps(record, default=str) + "\n")


def read_log():
    if not LOG.exists():
        return []
    return [json.loads(l) for l in LOG.read_text().splitlines() if l.strip()]


def parse_hyperopt_json(out):
    candidates = []
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                candidates.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    if not candidates:
        raise SystemExit("could not parse hyperopt result JSON; see user_data/logs/last_hyperopt.log")
    return candidates[-1]


def write_params(strategy, bundle):
    doc = {"strategy_name": strategy, "ft_stratparam_v": 1, "params": {}}
    special = {
        "minimal_roi", "roi", "stoploss", "trailing_stop", "trailing_stop_positive",
        "trailing_stop_positive_offset", "trailing_only_offset_is_reached",
        "max_open_trades", "params",
    }
    inner = bundle.get("params", bundle)
    doc["params"].update({k: v for k, v in inner.items() if k not in special})
    if isinstance(inner.get("params"), dict):
        doc["params"].update({k: v for k, v in inner["params"].items() if k not in special})
    p = params_file(strategy)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(doc, indent=2, default=str))


def do_optimize(strategy, train, epochs, loss, min_trades=10):
    base = [
        "hyperopt", "--userdir", str(USERDATA), "--config", str(CONFIG),
        "--strategy", strategy, "--hyperopt-loss", loss,
        "--spaces", "buy", "sell", "--epochs", str(epochs),
        "--timerange", train, "--analyze-per-epoch",
    ]
    out = run(base + ["--min-trades", str(min_trades), "--print-json"],
              log_path=USERDATA / "logs" / "last_hyperopt.log")
    try:
        best = parse_hyperopt_json(out)
    except SystemExit:
        print(f"Warning: no epoch reached {min_trades} trades; retrying without the filter.")
        out = run(base + ["--print-json"],
                  log_path=USERDATA / "logs" / "last_hyperopt.log")
        best = parse_hyperopt_json(out)
    params = best.get("params", {})
    write_params(strategy, best)
    rec = {
        "time": datetime.now().isoformat(timespec="seconds"),
        "strategy": strategy, "phase": "optimize", "train": train,
        "epochs": epochs, "loss": loss, "objective": best.get("objective"), "params": params,
    }
    append_log(rec)
    return rec


def summarize(trades, timerange, tag, strategy):
    n = len(trades)
    if n == 0:
        return {"phase": tag, "strategy": strategy, "timerange": timerange,
                "trades": 0, "verdict": "NO_TRADES"}
    wins = [t for t in trades if t["profit_ratio"] > 0]
    losses = [t for t in trades if t["profit_ratio"] < 0]
    gross_win = sum(t["profit_abs"] for t in wins)
    gross_loss = -sum(t["profit_abs"] for t in losses)
    pf = round(gross_win / gross_loss, 3) if gross_loss > 0 else 99.0
    cum = np.cumsum([t["profit_abs"] for t in trades])
    dd = float(np.max(np.maximum.accumulate(cum) - cum))
    profit_abs = sum(t["profit_abs"] for t in trades)
    expectancy = float(np.mean([t["profit_ratio"] for t in trades]) * 100)
    ok = n >= 30 and expectancy > 0 and pf > 1.1 and dd < max(10.0, 0.05 * 1000)
    return {
        "phase": tag, "strategy": strategy, "timerange": timerange, "trades": n,
        "win_rate": round(len(wins) / n * 100, 1),
        "profit_abs": round(profit_abs, 2),
        "profit_pct": round(profit_abs / 1000 * 100, 2),
        "expectancy_pct": round(expectancy, 3),
        "profit_factor": pf,
        "max_dd_abs": round(dd, 2),
        "max_dd_pct": round(dd / 1000 * 100, 2),
        "avg_win_pct": round(np.mean([t["profit_ratio"] for t in wins]) * 100, 2) if wins else 0,
        "avg_loss_pct": round(np.mean([t["profit_ratio"] for t in losses]) * 100, 2) if losses else 0,
        "verdict": "PASS" if ok else "FAIL",
    }


def parse_backtest(strategy, timerange, tag="verify"):
    before = set(glob.glob(str(USERDATA / "backtest_results" / "*.zip")))
    run([
        "backtesting", "--userdir", str(USERDATA), "--config", str(CONFIG),
        "--strategy", strategy, "--timerange", timerange,
    ], log_path=USERDATA / "logs" / "last_backtest.log")
    after = set(glob.glob(str(USERDATA / "backtest_results" / "*.zip")))
    new = sorted(after - before)
    zpath = new[-1] if new else (sorted(after)[-1] if after else None)
    if not zpath:
        raise SystemExit("no backtest result found")
    with zipfile.ZipFile(zpath) as z:
        name = next(n for n in z.namelist() if n.endswith(".json") and "config" not in n)
        data = json.loads(z.read(name))
    strat = data["strategy"][strategy]
    return summarize(strat.get("trades", []), timerange, tag, strategy)


def cmd_download(a):
    run([
        "download-data", "--userdir", str(USERDATA), "--config", str(CONFIG),
        "--pairs", "BTC/USDT", "ETH/USDT", "SOL/USDT",
        "--timeframes"] + a.timeframes + ["--days", str(a.days)],
        log_path=USERDATA / "logs" / "last_download.log")
    print(f"Downloaded {a.days} days for {', '.join(a.timeframes)} on BTC/ETH/SOL.")


def cmd_optimize(a):
    rec = do_optimize(a.strategy, a.train, a.epochs, a.loss)
    print(f"[{a.strategy}] best params:", json.dumps(rec["params"], indent=2))
    print(f"Objective: {rec['objective']} | saved to {params_file(a.strategy)}")


def cmd_verify(a):
    rec = parse_backtest(a.strategy, a.test)
    p = params_file(a.strategy)
    rec["params"] = json.loads(p.read_text()).get("params", {}) if p.exists() else {}
    rec["time"] = datetime.now().isoformat(timespec="seconds")
    append_log(rec)
    print(json.dumps(rec, indent=2))


def cmd_walkforward(a):
    import pandas as pd
    files = glob.glob(str(USERDATA / "data" / "binance" / "BTC_USDT-1h*.feather"))
    if not files:
        raise SystemExit("no data; run download first")
    df = pd.read_feather(sorted(files)[-1])
    start = pd.to_datetime(df["date"].min()).tz_localize(None).to_pydatetime()
    fold, cursor = 0, start
    while fold < a.folds:
        train_start = cursor
        train_end = train_start + timedelta(days=a.train_days)
        test_end = train_end + timedelta(days=a.test_days)
        if test_end > datetime.now():
            break
        fmt = lambda d: d.strftime("%Y%m%d")
        train, test = f"{fmt(train_start)}-{fmt(train_end)}", f"{fmt(train_end)}-{fmt(test_end)}"
        print(f"\n=== {a.strategy} fold {fold + 1}/{a.folds} train {train} | test {test} ===")
        opt = do_optimize(a.strategy, train, a.epochs, a.loss)
        ver = parse_backtest(a.strategy, test, "walkforward")
        ver.update({
            "time": datetime.now().isoformat(timespec="seconds"),
            "fold": fold + 1, "train": train, "test": test,
            "params": opt["params"], "objective": opt["objective"],
        })
        append_log(ver)
        print(json.dumps({k: ver[k] for k in
                          ("fold", "trades", "win_rate", "profit_pct", "expectancy_pct",
                           "profit_factor", "max_dd_pct", "verdict")}, indent=2))
        cursor = train_end
        fold += 1
    print(f"\nCompleted {fold} folds. Run 'rank' to compare variants.")


def cmd_rank(a):
    rows = [r for r in read_log() if r.get("phase") in ("verify", "walkforward")]
    if a.strategy:
        rows = [r for r in rows if r.get("strategy") == a.strategy]
    rows = [r for r in rows if r.get("trades", 0) >= a.min_trades]
    if not a.all:
        rows = [r for r in rows if r.get("verdict") == "PASS"]
    rows.sort(key=lambda r: (r.get("expectancy_pct", -99), r.get("profit_pct", -99)), reverse=True)
    if not rows:
        print("No results matching filters. Use --all to include failed configs.")
        return
    print(f"{'#':<3} {'variant':<13} {'fold':<5} {'test':<24} {'trades':<7} {'win%':<6} {'exp%':<7} {'PF':<6} {'DD%':<6} {'verdict':<8}")
    for i, r in enumerate(rows[:20], 1):
        print(f"{i:<3} {r.get('strategy','-'):<13} {str(r.get('fold','-')):<5} "
              f"{r.get('test','-'):<24} {r.get('trades',0):<7} {r.get('win_rate',0):<6} "
              f"{r.get('expectancy_pct',0):<7} {r.get('profit_factor',0):<6} "
              f"{r.get('max_dd_pct',0):<6} {r.get('verdict','-'):<8}")
    best = rows[0]
    note = "Best config params:" if best.get("verdict") == "PASS" else "Top config params (gate FAILED — do not promote):"
    print("\n" + note)
    print(json.dumps(best.get("params", {}), indent=2))


def cmd_promote(a):
    rows = [r for r in read_log() if r.get("phase") in ("verify", "walkforward")
            and r.get("trades", 0) >= 30 and r.get("verdict") == "PASS"]
    if a.strategy:
        rows = [r for r in rows if r.get("strategy") == a.strategy]
    rows.sort(key=lambda r: (r.get("expectancy_pct", -99), r.get("profit_pct", -99)), reverse=True)
    if not rows:
        raise SystemExit("no promotable result (need PASS, >=30 trades)")
    row = rows[a.index - 1]
    write_params(row["strategy"], row["params"])
    print(f"Promoted {row['strategy']} params from {row.get('test')} to {params_file(row['strategy'])}")
    print(json.dumps(row["params"], indent=2))


def cmd_paper(a):
    if a.stop:
        if PID.exists():
            os.kill(int(PID.read_text()), signal.SIGTERM)
            PID.unlink()
            print("Paper bot stopped.")
        else:
            print("No paper bot running.")
        return
    if a.status:
        if PID.exists():
            pid = int(PID.read_text())
            alive = Path(f"/proc/{pid}").exists()
            print(f"Paper bot pid {pid}: {'running' if alive else 'dead'}")
            if PAPER_LOG.exists():
                print(PAPER_LOG.read_text()[-1500:])
        else:
            print("No paper bot running.")
        return
    cmd = [str(FT), "trade", "--userdir", str(USERDATA), "--config", str(CONFIG),
           "--strategy", a.strategy, "--dry-run"]
    if a.start:
        if PID.exists() and Path(f"/proc/{int(PID.read_text())}").exists():
            raise SystemExit("paper bot already running")
        PAPER_LOG.parent.mkdir(parents=True, exist_ok=True)
        log = PAPER_LOG.open("ab")
        proc = subprocess.Popen(cmd, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
                                start_new_session=True)
        PID.write_text(str(proc.pid))
        print(f"Paper bot started (pid {proc.pid}) for {a.strategy}. Dry-run only. Log: {PAPER_LOG}")
    else:
        print("Dry-run command (no real orders):")
        print("  " + " ".join(cmd))


def add_strategy(p):
    p.add_argument("--strategy", default="SignalLab", choices=VARIANTS)


def main():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)

    d = sub.add_parser("download")
    d.add_argument("--days", type=int, default=500)
    d.add_argument("--timeframes", nargs="+", default=["15m", "30m", "1h", "4h"])
    d.set_defaults(func=cmd_download)

    o = sub.add_parser("optimize"); add_strategy(o)
    o.add_argument("--train", required=True); o.add_argument("--epochs", type=int, default=100)
    o.add_argument("--loss", default="SharpeHyperOptLoss"); o.set_defaults(func=cmd_optimize)

    v = sub.add_parser("verify"); add_strategy(v)
    v.add_argument("--test", required=True); v.set_defaults(func=cmd_verify)

    w = sub.add_parser("walkforward"); add_strategy(w)
    w.add_argument("--train-days", type=int, default=120); w.add_argument("--test-days", type=int, default=30)
    w.add_argument("--folds", type=int, default=4); w.add_argument("--epochs", type=int, default=80)
    w.add_argument("--loss", default="SharpeHyperOptLoss"); w.set_defaults(func=cmd_walkforward)

    r = sub.add_parser("rank"); add_strategy(r)
    r.add_argument("--min-trades", type=int, default=10)
    r.add_argument("--all", action="store_true", help="include failed configs")
    r.set_defaults(func=cmd_rank)

    pr = sub.add_parser("promote"); add_strategy(pr)
    pr.add_argument("--index", type=int, default=1); pr.set_defaults(func=cmd_promote)

    pa = sub.add_parser("paper"); add_strategy(pa)
    pa.add_argument("--start", action="store_true"); pa.add_argument("--stop", action="store_true")
    pa.add_argument("--status", action="store_true"); pa.set_defaults(func=cmd_paper)

    a = p.parse_args()
    a.func(a)


if __name__ == "__main__":
    main()
