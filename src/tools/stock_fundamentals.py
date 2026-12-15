"""Stock fundamentals via yfinance (NSE/BSE), cached."""
import json
import math
import time
from pathlib import Path
from src.tools.base import BaseTool
from src.trading.ticker import normalize

CACHE_DIR = Path("data/cache")
FUND_CACHE_TTL = 3600


def _df_to_statement_payload(df) -> dict:
    """Convert pandas statement DataFrame (with Timestamp columns) into JSON-safe dict."""
    cols = [c.strftime("%Y-%m-%d") if hasattr(c, "strftime") else str(c) for c in df.columns]
    clean_data: dict[str, dict[str, float | None]] = {}
    for raw_col, col_label in zip(df.columns, cols):
        series = df[raw_col]
        col_map: dict[str, float | None] = {}
        for row_key, val in series.items():
            try:
                num = float(val)
                col_map[str(row_key)] = round(num, 2) if math.isfinite(num) else None
            except (TypeError, ValueError):
                col_map[str(row_key)] = None
        clean_data[col_label] = col_map
    return {"columns": cols, "data": clean_data}


class StockFundamentalsTool(BaseTool):
    name = "stock_fundamentals"
    description = "Fetch company fundamentals (info, financials, balance sheet) via yfinance."
    parameters = {"type": "object", "properties": {"symbol": {"type": "string"}, "section": {"type": "string"}}, "required": ["symbol"]}
    readonly = True

    def execute(self, symbol="", section="info", **kw):
        import yfinance as yf
        from src.trading.symbols import resolve_bse_alias
        try:
            sym = resolve_bse_alias(normalize(symbol))
        except ValueError as exc:
            return json.dumps({"error": str(exc)})
        cache_file = CACHE_DIR / f"fund_{sym.replace('^', '_')}_{section}.json"
        if cache_file.exists() and (time.time() - cache_file.stat().st_mtime) < FUND_CACHE_TTL:
            try:
                return cache_file.read_text()
            except Exception:
                pass
        try:
            t = yf.Ticker(sym)
            if section == "info":
                info = t.info or {}
                if not info.get("sector") and sym.endswith(".BO"):
                    ns_info = yf.Ticker(sym[:-3] + ".NS").info or {}
                    info = {**ns_info, **{k: v for k, v in info.items() if v is not None}}
                out = {k: info.get(k) for k in ["shortName", "currency", "sector", "industry", "marketCap", "trailingPE", "forwardPE",
                        "dividendYield", "beta", "fiftyTwoWeekHigh", "fiftyTwoWeekLow", "currentPrice", "targetMeanPrice"]}
            elif section == "financials":
                df = t.quarterly_financials
                out = _df_to_statement_payload(df) if df is not None and not df.empty else {"error": "no financials"}
            elif section == "balance_sheet":
                df = t.balance_sheet
                out = _df_to_statement_payload(df) if df is not None and not df.empty else {"error": "no balance sheet"}
            else:
                out = {"error": f"unknown section: {section}"}
            serialized = json.dumps(out, default=str)
            if "error" not in out:
                CACHE_DIR.mkdir(parents=True, exist_ok=True)
                cache_file.write_text(serialized)
            return serialized
        except Exception as e:
            if cache_file.exists():
                try:
                    return cache_file.read_text()
                except Exception:
                    pass
            return json.dumps({"error": str(e)})
