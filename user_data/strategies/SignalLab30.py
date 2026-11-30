"""30m execution variant of SignalLab. Bias: 1h + 4h."""

from SignalLab import SignalLab


class SignalLab30(SignalLab):
    timeframe = "30m"
