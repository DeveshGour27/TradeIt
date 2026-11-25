"""Free market data: yfinance (NSE/BSE), cached."""
import json
import time
import hashlib
import re
from pathlib import Path
from src.tools.base import BaseTool
from src.trading.ticker import normalize

CACHE_DIR = Path("data/cache")
CACHE_DIR.mkdir(parents=True, exist_ok=True)
CACHE_TTL = 3600

VALID_PERIODS = {"1d", "5d", "1mo", "3mo", "6mo", "1y", "2y", "5y", "10y", "ytd", "max"}
PERIOD_ALIASES = {
    "1w": "5d", "1wk": "5d", "1week": "5d", "7d": "5d",
    "2w": "1mo", "2wk": "1mo", "2weeks": "1mo", "10d": "1mo", "14d": "1mo", "15d": "1mo",
    "3w": "1mo", "4w": "1mo", "1m": "1mo", "30d": "1mo",
    "2m": "3mo", "2mo": "3mo", "3m": "3mo", "90d": "3mo",
    "6m": "6mo", "180d": "6mo",
    "12m": "1y", "12mo": "1y", "1yr": "1y", "365d": "1y",
    "24m": "2y", "24mo": "2y", "2yr": "2y",
    "5yr": "5y", "10yr": "10y",
}


def normalize_period(period: str | None) -> str:
    """Normalize arbitrary period strings to valid yfinance periods."""
    if not period or not isinstance(period, str):
        return "1y"
    p = re.sub(r"\s+", "", period.strip().lower())
    if p in VALID_PERIODS:
        return p
    if p in PERIOD_ALIASES:
        return PERIOD_ALIASES[p]
    m = re.fullmatch(r"(\d+)(d|w|wk|wks|m|mo|mos|y|yr|yrs)", p)
    if m:
        num, unit = int(m.group(1)), m.group(2)
        if unit == "d":
            if num <= 1:
                return "1d"
            if num <= 7:
                return "5d"
            if num <= 35:
                return "1mo"
            if num <= 95:
                return "3mo"
            if num <= 190:
                return "6mo"
            if num <= 370:
                return "1y"
            return "2y"
        if unit in ("w", "wk", "wks"):
            return "5d" if num <= 1 else ("1mo" if num <= 4 else ("3mo" if num <= 13 else "6mo"))
        if unit in ("m", "mo", "mos"):
            return "1mo" if num <= 1 else ("3mo" if num <= 3 else ("6mo" if num <= 6 else ("1y" if num <= 12 else "2y")))
        if unit in ("y", "yr", "yrs"):
            return "1y" if num <= 1 else ("2y" if num <= 2 else ("5y" if num <= 5 else "10y"))
    return "1y"


def _cache_key(prefix, *args):
    return hashlib.md5(f"{prefix}:{':'.join(str(a) for a in args)}".encode()).hexdigest()


def _cache_get(key):
    p = CACHE_DIR / f"{key}.json"
    if p.exists() and time.time() - p.stat().st_mtime < CACHE_TTL:
        return json.loads(p.read_text())
    return None


def _cache_set(key, val):
    (CACHE_DIR / f"{key}.json").write_text(json.dumps(val, default=str))


class MarketDataTool(BaseTool):
    name = "market_data"
    description = "Fetch OHLCV for a symbol via yfinance (NSE/BSE auto-normalized). Valid periods: 1d, 5d, 1mo, 3mo, 6mo, 1y, 2y, 5y, 10y, ytd, max."
    parameters = {"type": "object", "properties": {"symbol": {"type": "string"}, "period": {"type": "string"}, "interval": {"type": "string"}}, "required": ["symbol"]}
    readonly = True

    def execute(self, symbol="", period="1mo", interval="1d", **kw):
        import yfinance as yf
        sym = normalize(symbol)
        norm_period = normalize_period(period)
        norm_interval = (interval or "1d").strip()
        key = _cache_key("md_v2", sym, norm_period, norm_interval)
        cached = _cache_get(key)
        if cached:
            return json.dumps(cached)
        try:
            t = yf.Ticker(sym)
            df = t.history(period=norm_period, interval=norm_interval)
            if df.empty:
                return json.dumps({"error": f"no data for {sym}", "period": norm_period})
            records = [
                {
                    "date": str(i.date() if hasattr(i, "date") else i),
                    "open": round(float(r["Open"]), 2),
                    "high": round(float(r["High"]), 2),
                    "low": round(float(r["Low"]), 2),
                    "close": round(float(r["Close"]), 2),
                    "volume": int(r["Volume"]),
                }
                for i, r in df.iterrows()
            ]
            out = {
                "symbol": sym,
                "period": norm_period,
                "interval": norm_interval,
                "bar_count": len(records),
                "start_date": records[0]["date"],
                "end_date": records[-1]["date"],
                "bars": records,
                "last_close": round(float(df["Close"].iloc[-1]), 2),
            }
            _cache_set(key, out)
            return json.dumps(out)
        except Exception as e:
            return json.dumps({"error": str(e), "period": norm_period})
