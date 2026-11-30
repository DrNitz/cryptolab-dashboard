#!/usr/bin/env python3
"""Run a timed dry-run paper session and report the simulated trades.

Usage:
  python3 scripts/paper_session.py --strategy SignalLab15 --minutes 30
"""

import argparse
import json
import os
import signal
import sqlite3
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FT = ROOT / "ft"
USERDATA = ROOT / "user_data"
CONFIG = USERDATA / "config.json"
PID = USERDATA / "paper.pid"
LOG = USERDATA / "logs" / "paper.log"
OUT = USERDATA / "results" / "paper_session.json"
DB_CANDIDATES = [
    USERDATA / "tradesv3.dryrun.sqlite",
    ROOT / "tradesv3.dryrun.sqlite",
]


def start(strategy):
    if PID.exists() and Path(f"/proc/{int(PID.read_text())}").exists():
        raise SystemExit("A paper bot is already running. Stop it first.")
    LOG.parent.mkdir(parents=True, exist_ok=True)
    log = LOG.open("ab")
    cmd = [str(FT), "trade", "--userdir", str(USERDATA), "--config", str(CONFIG),
           "--strategy", strategy, "--dry-run"]
    proc = subprocess.Popen(cmd, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
                            start_new_session=True)
    PID.write_text(str(proc.pid))
    return proc


def stop():
    if not PID.exists():
        return False
    try:
        os.kill(int(PID.read_text()), signal.SIGTERM)
    except (ProcessLookupError, ValueError):
        pass
    PID.unlink()
    return True


def read_trades():
    db = next((p for p in DB_CANDIDATES if p.exists()), None)
    if not db:
        return {"database": None, "closed": [], "open": []}
    con = sqlite3.connect(db)
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute(
            "SELECT pair, is_open, open_date, close_date, open_rate, close_rate, "
            "amount, stake_amount, profit_ratio, profit_abs, exit_reason "
            "FROM trades ORDER BY id DESC LIMIT 50"
        ).fetchall()
    except sqlite3.OperationalError as e:
        return {"database": str(db), "error": str(e), "closed": [], "open": []}
    finally:
        con.close()
    closed = []
    opened = []
    for r in rows:
        item = {k: r[k] for k in r.keys()}
        if item["is_open"]:
            opened.append(item)
        else:
            closed.append(item)
    return {"database": str(db), "closed": closed, "open": opened}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--strategy", default="SignalLab15")
    ap.add_argument("--minutes", type=int, default=30)
    a = ap.parse_args()

    started = datetime.now(timezone.utc)
    proc = start(a.strategy)
    print(f"[{started:%H:%M:%S} UTC] Started {a.strategy} dry-run paper bot, pid {proc.pid}.")
    print(f"Session length: {a.minutes} minutes. Waiting...")

    deadline = time.monotonic() + a.minutes * 60
    while time.monotonic() < deadline:
        time.sleep(30)
        if proc.poll() is not None:
            print("Paper bot exited early. Check user_data/logs/paper.log")
            break

    stopped = stop()
    ended = datetime.now(timezone.utc)
    trades = read_trades()
    closed = trades.get("closed", [])
    opened = trades.get("open", [])

    wins = [t for t in closed if (t.get("profit_abs") or 0) > 0]
    losses = [t for t in closed if (t.get("profit_abs") or 0) < 0]
    report = {
        "started_at": started.isoformat(timespec="seconds"),
        "ended_at": ended.isoformat(timespec="seconds"),
        "strategy": a.strategy,
        "minutes": a.minutes,
        "dry_run": True,
        "bot_stopped": stopped,
        "closed_trades": len(closed),
        "open_trades": len(opened),
        "wins": len(wins),
        "losses": len(losses),
        "profit_abs": round(sum(t.get("profit_abs") or 0 for t in closed), 4),
        "trades": closed[:20],
        "open_positions": opened[:20],
        "database": trades.get("database"),
        "error": trades.get("error"),
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, indent=2, default=str))

    print(f"\n[{ended:%H:%M:%S} UTC] Session finished.")
    print(json.dumps({k: report[k] for k in
                      ("strategy", "minutes", "closed_trades", "open_trades",
                       "wins", "losses", "profit_abs", "database")}, indent=2))
    if not closed and not opened:
        print("No simulated trades in this window. A 30 minute window may not contain a "
              "signal, especially for 30m and 1h variants.")
    print(f"Full record: {OUT.relative_to(ROOT)}")
    print(f"Bot log: {LOG.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
