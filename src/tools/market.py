"""Free market data: yfinance (NSE/BSE), cached."""
import hashlib
import json
import math
import re
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from src.tools.base import BaseTool
from src.trading.ticker import normalize

CACHE_DIR = Path("data/cache")
CACHE_DIR.mkdir(parents=True, exist_ok=True)
CACHE_TTL = 3600
IST = ZoneInfo("Asia/Kolkata")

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


def _is_nse_live_hours() -> bool:
    """Return True during NSE regular market hours (Mon-Fri 09:15-15:35 IST)."""
    now = datetime.now(IST)
    if now.weekday() >= 5:
        return False
    mins = now.hour * 60 + now.minute
    return (9 * 60 + 15) <= mins <= (15 * 60 + 35)


def _effective_ttl(period: str, interval: str) -> int:
    """Shorten cache TTL during live market hours and for short timeframes."""
    if _is_nse_live_hours():
        return 60 if (interval != "1d" or period in ("1d", "5d", "1mo")) else 300
    if interval != "1d" or period in ("1d", "5d", "1mo"):
        return 900
    return CACHE_TTL


def _cache_get(key, ttl: int = CACHE_TTL):
    p = CACHE_DIR / f"{key}.json"
    if p.exists() and time.time() - p.stat().st_mtime < ttl:
        try:
            data = json.loads(p.read_text())
            bars = [
                b for b in (data.get("bars") or [])
                if all(
                    isinstance(b.get(col), (int, float)) and math.isfinite(float(b[col]))
                    for col in ("open", "high", "low", "close")
                )
            ]
            if bars:
                data["bars"] = bars
                data["bar_count"] = len(bars)
                data["start_date"] = bars[0]["date"]
                data["end_date"] = bars[-1]["date"]
                data["last_close"] = bars[-1]["close"]
                return data
        except Exception:
            return None
    return None


def _cache_set(key, val):
    (CACHE_DIR / f"{key}.json").write_text(json.dumps(val, default=str))


def _df_to_records(df) -> list[dict]:
    """Convert yfinance OHLCV DataFrame into clean, finite bar dicts."""
    if df is None or df.empty:
        return []
    clean = df.dropna(subset=["Open", "High", "Low", "Close"])
    records = []
    for idx, r in clean.iterrows():
        vol = r["Volume"]
        records.append({
            "date": str(idx.date() if hasattr(idx, "date") else idx),
            "open": round(float(r["Open"]), 2),
            "high": round(float(r["High"]), 2),
            "low": round(float(r["Low"]), 2),
            "close": round(float(r["Close"]), 2),
            "volume": int(vol) if isinstance(vol, (int, float)) and math.isfinite(float(vol)) else 0,
        })
    return records


def _patch_latest_daily_bar(ticker, records: list[dict]) -> list[dict]:
    """Backfill latest session bar from period='1d' when multi-day yfinance returns NaN."""
    by_date = {b["date"]: b for b in records}
    latest_recs: list[dict] = []
    try:
        df_1d = ticker.history(period="1d", interval="1d")
        latest_recs = _df_to_records(df_1d)
    except Exception:
        latest_recs = []

    if not latest_recs:
        try:
            df_1m = ticker.history(period="1d", interval="1m")
            intraday = _df_to_records(df_1m)
            if intraday:
                last_day = str(df_1m.dropna(subset=["Close"]).index[-1].date())
                latest_recs = [{
                    "date": last_day,
                    "open": intraday[0]["open"],
                    "high": max(b["high"] for b in intraday),
                    "low": min(b["low"] for b in intraday),
                    "close": intraday[-1]["close"],
                    "volume": sum(b["volume"] for b in intraday),
                }]
        except Exception:
            latest_recs = []

    for bar in latest_recs:
        by_date[bar["date"]] = bar
    return [by_date[d] for d in sorted(by_date)]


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
        key = _cache_key("md_v3", sym, norm_period, norm_interval)
        ttl = _effective_ttl(norm_period, norm_interval)
        cached = _cache_get(key, ttl=ttl)
        if cached:
            return json.dumps(cached)
        try:
            t = yf.Ticker(sym)
            df = t.history(period=norm_period, interval=norm_interval)
            records = _df_to_records(df)
            if norm_interval == "1d" and norm_period != "1d":
                records = _patch_latest_daily_bar(t, records)
            if not records:
                return json.dumps({"error": f"no data for {sym}", "period": norm_period})
            out = {
                "symbol": sym,
                "period": norm_period,
                "interval": norm_interval,
                "bar_count": len(records),
                "start_date": records[0]["date"],
                "end_date": records[-1]["date"],
                "bars": records,
                "last_close": records[-1]["close"],
            }
            _cache_set(key, out)
            return json.dumps(out)
        except Exception as e:
            return json.dumps({"error": str(e), "period": norm_period})
