# Indian Market (NSE/BSE) Reference

- Tickers: append .NS for NSE (RELIANCE.NS), .BO for BSE.
- yfinance: yf.Ticker("RELIANCE.NS"), yf.download("TCS.NS", period="1y")
- Market hours: 09:15-15:30 IST, Mon-Fri. allow_after_hours=True for dev.
- Currency: INR. Default capital: 10,00,000.
- Fees: see src/trading/indian_fees.py (STT, stamp, GST, DP, slippage).
- Fundamentals: use stock_fundamentals tool with section=info/financials/balance_sheet.
- Macro: use fred_macro tool with series_id (e.g., "GDP", "CPIAUCSL", "DFF").
