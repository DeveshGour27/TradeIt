"""Stock fundamentals via yfinance (NSE/BSE)."""
import json
from src.tools.base import BaseTool
from src.trading.ticker import normalize

class StockFundamentalsTool(BaseTool):
    name = "stock_fundamentals"
    description = "Fetch company fundamentals (info, financials, balance sheet) via yfinance."
    parameters = {"type": "object", "properties": {"symbol": {"type": "string"}, "section": {"type": "string"}}, "required": ["symbol"]}
    readonly = True
    def execute(self, symbol="", section="info", **kw):
        import yfinance as yf
        sym = normalize(symbol)
        try:
            t = yf.Ticker(sym)
            if section == "info":
                info = t.info
                out = {k: info.get(k) for k in ["shortName", "sector", "industry", "marketCap", "trailingPE", "forwardPE",
                        "dividendYield", "beta", "fiftyTwoWeekHigh", "fiftyTwoWeekLow", "currentPrice", "targetMeanPrice"]}
            elif section == "financials":
                df = t.quarterly_financials
                out = {"columns": list(df.columns.astype(str)), "data": df.to_dict()} if not df.empty else {"error": "no financials"}
            elif section == "balance_sheet":
                df = t.balance_sheet
                out = {"columns": list(df.columns.astype(str)), "data": df.to_dict()} if not df.empty else {"error": "no balance sheet"}
            else:
                out = {"error": f"unknown section: {section}"}
            return json.dumps(out, default=str)
        except Exception as e:
            return json.dumps({"error": str(e)})
