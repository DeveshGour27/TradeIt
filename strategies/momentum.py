"""Momentum strategy using SMA crossover and volume confirmation."""
from src.trading.simulation import run_strategy


def run_backtest(symbol="RELIANCE.NS", period="1y", fast_sma=20, slow_sma=50, vol_threshold=1.5):
    parameters = {"sma_fast": fast_sma, "sma_trend": slow_sma, "vol_threshold": vol_threshold}
    return run_strategy("momentum", symbol, period, parameters=parameters)


if __name__ == "__main__":
    print(run_backtest())
