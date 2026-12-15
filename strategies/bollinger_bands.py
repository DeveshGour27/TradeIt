"""Bollinger Bands strategy using mean reversion with volatility bands."""
from src.trading.simulation import run_strategy


def run_backtest(symbol="RELIANCE.NS", period="1y", bb_window=20, bb_std=2, rsi_window=14):
    parameters = {"bb_window": bb_window, "bb_std": bb_std, "rsi_period": rsi_window}
    return run_strategy("bollinger_bands", symbol, period, parameters=parameters)


if __name__ == "__main__":
    print(run_backtest())
