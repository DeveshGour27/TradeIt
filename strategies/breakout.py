"""Breakout strategy using volume breakout and price channels."""
from src.trading.simulation import run_strategy


def run_backtest(symbol="RELIANCE.NS", period="1y", lookback=20, vol_threshold=2.0):
    parameters = {"breakout_window": lookback, "vol_threshold": vol_threshold}
    return run_strategy("breakout", symbol, period, parameters=parameters)


if __name__ == "__main__":
    print(run_backtest())
