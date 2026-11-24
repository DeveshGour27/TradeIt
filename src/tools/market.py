"""Free market data: yfinance (NSE/BSE), FRED, cached."""
import json, time, hashlib
from pathlib import Path
from src.tools.base import BaseTool
from src.trading.ticker import normalize

CACHE_DIR = Path("data/cache")
CACHE_DIR.mkdir(parents=True, exist_ok=True)
CACHE_TTL = 3600

def _cache_key(prefix, *args):
    return hashlib.md5(f"{prefix}:{args}".encode()).hexdigest()

def _cache_get(key):
    p = CACHE_DIR / f"{key}.json"
    if p.exists() and time.time() - p.stat().st_mtime < CACHE_TTL:
        return json.loads(p.read_text())
    return None

def _cache_set(key, val):
    (CACHE_DIR / f"{key}.json").write_text(json.dumps(val, default=str))

class MarketDataTool(BaseTool):
    name = "market_data"
    description = "Fetch OHLCV for a symbol via yfinance (NSE/BSE auto-normalized)."
    parameters = {"type": "object", "properties": {"symbol": {"type": "string"}, "period": {"type": "string"}, "interval": {"type": "string"}}, "required": ["symbol"]}
    readonly = True
    def execute(self, symbol="", period="1mo", interval="1d", **kw):
        import yfinance as yf
        sym = normalize(symbol)
        key = _cache_key("md", sym, period, interval)
        cached = _cache_get(key)
        if cached:
            return json.dumps(cached)
        try:
            t = yf.Ticker(sym)
            df = t.history(period=period, interval=interval)
            if df.empty:
                return json.dumps({"error": f"no data for {sym}"})
            records = [{"date": str(i.date() if hasattr(i, 'date') else i), "open": round(r["Open"],2), "high": round(r["High"],2), "low": round(r["Low"],2), "close": round(r["Close"],2), "volume": int(r["Volume"])} for i, r in df.iterrows()]
            out = {"symbol": sym, "period": period, "interval": interval, "bars": records[-50:], "last_close": round(df["Close"].iloc[-1],2)}
            _cache_set(key, out)
            return json.dumps(out)
        except Exception as e:
            return json.dumps({"error": str(e)})
