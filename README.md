# Crypto Signal Lab (15m, 30m, 1h variants)

Live dashboard: http://drnitz.com/cryptolab-dashboard/ (redirect from https://drnitz.github.io/cryptolab-dashboard/).
GitHub Pages serves the `docs/` folder from `main`.

Crypto-only intraday. **freqtrade 2026.10** installed locally in `libs/` (no system changes).
Everything runs in **dry-run / simulation**. No real orders are ever placed.

## Variants

| Strategy | Execution | Bias | Best use |
|---|---|---|---|
| `SignalLab15` | 15m | EMA200/800 on the 15m series | fastest learning, most trades, most fee drag |
| `SignalLab30` | 30m | EMA200/800 on the 30m series | middle ground |
| `SignalLab` | 1h | EMA200/800 on the 1h series | cleanest signals, slowest learning |

All three share the same logic: trend + higher-timeframe bias + candlestick trigger
(engulfing / pin bar at structure) + volume + RSI, with bounded hyperopt parameters.
The config deliberately has **no `timeframe` key**, so each strategy's own timeframe applies.

## Layout

- `ft` — wrapper that runs freqtrade with local `libs/`
- `user_data/config.json` — Binance spot, BTC/ETH/SOL, `dry_run: true`
- `user_data/strategies/SignalLab*.py` — the three variants
- `user_data/data/binance/` — 15m/30m/1h/4h OHLCV (500 days)
- `user_data/results/learn_log.jsonl` — every optimize/verify result, with variant tag
- `scripts/learn.py` — learning loop
- `scripts/report.py` — on-demand signal card
- `scripts/publish_site.py` — writes `docs/data/data.json` and 900-bar history snapshots
- `docs/` — static dashboard served by GitHub Pages
- `marketsearch.py` — keyless news (Google News RSS)

## Commands

```bash
cd /home/drnitz/cryptolab

# Data (weekly refresh)
python3 scripts/learn.py download --days 500
# -> downloads 15m 30m 1h 4h for BTC/USDT ETH/USDT SOL/USDT

# Optimize one variant on a TRAIN window
python3 scripts/learn.py optimize --strategy SignalLab15 --train 20250101-20250930 --epochs 200

# Verify on unseen OUT-OF-SAMPLE window
python3 scripts/learn.py verify --strategy SignalLab15 --test 20251001-20251231

# Walk-forward across rolling folds
python3 scripts/learn.py walkforward --strategy SignalLab30 --train-days 120 --test-days 30 --folds 6 --epochs 80

# Compare all variants (PASS only; --all shows failures too)
python3 scripts/learn.py rank
python3 scripts/learn.py rank --all --min-trades 5

# Promote the best PASS config for a variant
python3 scripts/learn.py promote --strategy SignalLab15 --index 1

# Live paper trading (simulation, no real orders)
python3 scripts/learn.py paper --strategy SignalLab15 --start
python3 scripts/learn.py paper --status
python3 scripts/learn.py paper --stop

# On-demand signal card
python3 scripts/report.py BTC/USDT ETH/USDT SOL/USDT --strategy SignalLab15
```

## Promotion gates (per variant)

- ≥ 30 trades in the out-of-sample window
- positive expectancy, profit factor > 1.1, max drawdown < 5%
- PASS across multiple walk-forward folds, not one lucky window
- then **50–100 live paper trades** before any discussion of real capital

Failed configs stay in `learn_log.jsonl` and are never promoted.

## Backtesting cadence

Do **not** re-optimize every 15/30 minutes. Re-optimize weekly or after a fixed block of new
closed candles; keep parameters locked during the paper run. Every closed candle is *evaluated*
live, but parameters do not change mid-run. This is what prevents overfitting to noise.

## Cloud paper engine

`scripts/cloud_paper.py` runs hourly in GitHub Actions on the public repo. It fetches public Binance candles, evaluates every newly closed bar for all three variants, maintains a virtual portfolio in `docs/data/paper_state.json`, and writes a dashboard summary to `docs/data/paper.json`. Public repo runners are free and do not consume the account's included Actions minutes. No exchange keys and no real orders are involved.

## Dashboard refresh

- GitHub Actions refreshes `docs/data/data.json` daily at 06:00 UTC from the committed 900-bar snapshots in `docs/data/history/`.
- For a locally generated feed including news tone, run `python3 scripts/publish_site.py`, then commit and push `docs/data`.
- The dashboard itself never places orders, and neither does the daily action.

## Reality check

At 15m, ~170 trades per two months on three pairs (before tightening) — enough to reach the
50–100 paper-trade gate in days. At 30m ~86, at 1h ~20. More trades means more fee drag:
0.1% per side is included in backtests, so 15m needs a larger average win to survive.

At build time all variants were losing in the current downtrend (15m default: 171 trades,
19.9% win, −3.6% over two months). Nothing was promoted. That is the gate working.

I never place real orders. Moving any variant to real capital is your decision, and only
after it passes the paper-trade gate.
