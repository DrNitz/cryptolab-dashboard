"""
SignalLab — 1H crypto strategy designed for walk-forward learning.

Entry: candlestick rejection/engulfing at structure, aligned with 1H + 4H trend,
confirmed by volume and RSI. Exit: bearish candle, RSI extreme, or loss of fast EMA.

This is a *candidate* strategy. Hyperopt mutates its parameters; the learn loop
keeps only candidates that survive out-of-sample and live dry-run tests.
"""

import numpy as np
from pandas import DataFrame

from freqtrade.strategy import (
    IStrategy,
    IntParameter,
    DecimalParameter,
    CategoricalParameter,
)


class SignalLab(IStrategy):
    INTERFACE_VERSION = 3
    timeframe = "1h"
    can_short = False

    minimal_roi = {"120": 0.01, "0": 0.03}
    stoploss = -0.045
    trailing_stop = False

    process_only_new_candles = True
    use_exit_signal = True
    exit_profit_only = False
    ignore_roi_if_entry_signal = False
    startup_candle_count = 850

    # Hyperopt parameters (bounded so the search cannot wander into nonsense).
    ema_fast = IntParameter(5, 30, default=12, space="buy")
    ema_slow = IntParameter(25, 90, default=45, space="buy")
    buy_rsi_min = IntParameter(15, 45, default=30, space="buy")
    buy_rsi_max = IntParameter(50, 80, default=68, space="buy")
    vol_mult = DecimalParameter(1.0, 3.0, default=1.5, decimals=2, space="buy")
    pattern_mode = CategoricalParameter(
        ["engulfing", "pinbar", "both"], default="both", space="buy"
    )
    entry_mode = CategoricalParameter(
        ["pattern", "trend", "both"], default="both", space="buy"
    )
    sell_rsi = IntParameter(60, 90, default=73, space="sell")

    def informative_pairs(self):
        return []

    @staticmethod
    def _rsi(close, period=14):
        delta = close.diff()
        gain = delta.clip(lower=0)
        loss = -delta.clip(upper=0)
        ag = gain.ewm(alpha=1 / period, min_periods=period).mean()
        al = loss.ewm(alpha=1 / period, min_periods=period).mean()
        rs = ag / al.replace(0, np.nan)
        return 100 - (100 / (1 + rs))

    @staticmethod
    def _atr(df, period=14):
        prev = df["close"].shift(1)
        tr = (df["high"] - df["low"]).to_frame("a")
        tr["b"] = (df["high"] - prev).abs()
        tr["c"] = (df["low"] - prev).abs()
        return tr.max(axis=1).ewm(alpha=1 / period, min_periods=period).mean()

    def populate_indicators(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        df = dataframe

        # Higher-timeframe bias derived from the execution series itself.
        # This avoids depending on informative pairs, which hyperopt does not always load.
        # On 15m: 200 bars ~ 2 days, 800 bars ~ 8 days. On 1h: 200h ~ 8 days, 800h ~ 33 days.
        df["bias_fast"] = df["close"].ewm(span=200, adjust=False).mean()
        df["bias_slow"] = df["close"].ewm(span=800, adjust=False).mean()
        df["htf_bias_4h"] = df["bias_slow"]
        df["htf_bias_1h"] = df["bias_fast"]

        df["ema_fast"] = df["close"].ewm(span=self.ema_fast.value, adjust=False).mean()
        df["ema_slow"] = df["close"].ewm(span=self.ema_slow.value, adjust=False).mean()
        df["ema200"] = df["close"].ewm(span=200, adjust=False).mean()
        df["rsi"] = self._rsi(df["close"])
        df["atr"] = self._atr(df)
        df["vol_sma"] = df["volume"].rolling(20).mean()

        o = df["open"].to_numpy(dtype=float)
        h = df["high"].to_numpy(dtype=float)
        l = df["low"].to_numpy(dtype=float)
        c = df["close"].to_numpy(dtype=float)

        body = np.abs(c - o)
        upper = h - np.maximum(o, c)
        lower = np.minimum(o, c) - l
        rng = np.where((h - l) == 0, np.nan, h - l)

        po, pc = np.roll(o, 1), np.roll(c, 1)
        bull_engulf = (c > o) & (pc < po) & (c > po) & (o < pc)
        bear_engulf = (c < o) & (pc > po) & (c < po) & (o > pc)
        pin_bull = (lower >= 2 * body) & (upper <= body) & (body / rng < 0.4)
        pin_bear = (upper >= 2 * body) & (lower <= body) & (body / rng < 0.4)

        swing_low = df["low"].rolling(20).min().to_numpy()
        swing_high = df["high"].rolling(20).max().to_numpy()
        near_support = l <= swing_low * 1.005
        near_resistance = h >= swing_high * 0.995

        if self.pattern_mode.value == "engulfing":
            bull = bull_engulf
            bear = bear_engulf
        elif self.pattern_mode.value == "pinbar":
            bull = pin_bull & near_support
            bear = pin_bear & near_resistance
        else:
            bull = bull_engulf | (pin_bull & near_support)
            bear = bear_engulf | (pin_bear & near_resistance)

        bull[0] = bear[0] = False
        df["bull_pattern"] = bull
        df["bear_pattern"] = bear
        return df

    def populate_entry_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        df = dataframe
        trend = (
            (df["close"] > df["ema_fast"])
            & (df["ema_fast"] > df["ema_slow"])
            & (df["close"] > df["htf_bias_4h"])
        )
        if "htf_bias_1h" in df.columns:
            trend &= df["close"] > df["htf_bias_1h"]
        volume_ok = df["volume"] > (df["vol_sma"] * self.vol_mult.value)
        rsi_ok = (df["rsi"] > self.buy_rsi_min.value) & (
            df["rsi"] < self.buy_rsi_max.value
        )
        if self.entry_mode.value == "pattern":
            trigger = df["bull_pattern"]
        elif self.entry_mode.value == "trend":
            trigger = (
                (df["close"] > df["ema_fast"])
                & (df["ema_fast"] > df["ema_slow"])
                & (df["close"] > df["open"])
            )
        else:
            trigger = df["bull_pattern"] | (
                (df["close"] > df["ema_fast"])
                & (df["ema_fast"] > df["ema_slow"])
                & (df["close"] > df["open"])
            )
        df.loc[trigger & trend & volume_ok & rsi_ok & (df["volume"] > 0), "enter_long"] = 1
        return df

    def populate_exit_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        df = dataframe
        df.loc[
            (
                df["bear_pattern"]
                | (df["rsi"] > self.sell_rsi.value)
                | (df["close"] < df["ema_fast"])
            )
            & (df["volume"] > 0),
            "exit_long",
        ] = 1
        return df
