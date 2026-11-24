# Backtest Basics (Indian Markets)

Use the `backtest` tool with Python code. The sandbox provides `save_artifacts(trades_df, equity_df, metrics_dict)`.

Imports allowed: yfinance, pandas, numpy, json, csv, math, datetime, statistics.

Example:
```python
import yfinance as yf, pandas as pd, numpy as np
from datetime import datetime

df = yf.download("RELIANCE.NS", start="2023-01-01", end="2024-01-01")
df.columns = df.columns.get_level_values(0)
df["sma20"] = df["Close"].rolling(20).mean()
df["sma50"] = df["Close"].rolling(50).mean()
df["signal"] = (df["sma20"] > df["sma50"]).astype(int).diff()

trades = []
equity = []
cash = 1000000.0
position = 0
for i in range(len(df)):
    price = float(df["Close"].iloc[i])
    if df["signal"].iloc[i] == 1 and position == 0:
        position = int(cash // price)
        cash -= position * price
        trades.append({"date": str(df.index[i].date()), "side": "BUY", "qty": position, "price": price})
    elif df["signal"].iloc[i] == -1 and position > 0:
        cash += position * price
        trades.append({"date": str(df.index[i].date()), "side": "SELL", "qty": position, "price": price})
        position = 0
    equity.append({"date": str(df.index[i].date()), "equity": cash + position * price})

total_return = (equity[-1]["equity"] - 1000000.0) / 1000000.0
metrics = {"total_return": round(total_return, 4), "num_trades": len(trades), "final_equity": round(equity[-1]["equity"], 2)}
save_artifacts(pd.DataFrame(trades), pd.DataFrame(equity), metrics)
print(f"Return: {total_return:.2%}, Trades: {len(trades)}")
```

Indian fees: import from indian_fees if needed. Apply slippage via price adjustment.
