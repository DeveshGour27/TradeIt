"""Mean Reversion strategy using RSI and Bollinger Bands."""
from src.trading.simulation import run_strategy


def run_backtest(symbol="RELIANCE.NS", period="1y", rsi_window=14, bb_window=20, bb_std=2):
    parameters = {"rsi_period": rsi_window, "bb_window": bb_window, "bb_std": bb_std}
    return run_strategy("mean_reversion", symbol, period, parameters=parameters)


if __name__ == "__main__":
    print(run_backtest())
