"""15m execution variant of SignalLab. Bias: 1h + 4h."""

from SignalLab import SignalLab


class SignalLab15(SignalLab):
    timeframe = "15m"
