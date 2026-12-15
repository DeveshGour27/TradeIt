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
        return 15 if (interval != "1d" or period in ("1d", "5d", "1mo")) else 30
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
                data["dropped_bars"] = len(data["bars"]) - len(bars)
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


def _format_bar_date(idx, interval: str = "1d") -> str:
    """Format DataFrame index as YYYY-MM-DD for daily+ bars or IST YYYY-MM-DD HH:MM for intraday bars."""
    is_intraday = (interval or "1d").endswith(("m", "h"))
    if is_intraday and hasattr(idx, "tz_convert"):
        try:
            dt = idx.tz_convert(IST) if getattr(idx, "tzinfo", None) is not None else idx
            return dt.strftime("%Y-%m-%d %H:%M")
        except Exception:
            pass
    if is_intraday and hasattr(idx, "strftime"):
        return idx.strftime("%Y-%m-%d %H:%M")
    return str(idx.date() if hasattr(idx, "date") else idx)


def _df_to_records(df, interval: str = "1d") -> list[dict]:
    """Convert yfinance OHLCV DataFrame into clean, finite bar dicts."""
    if df is None or df.empty:
        return []
    clean = df.dropna(subset=["Open", "High", "Low", "Close"])
    records = []
    for idx, r in clean.iterrows():
        vol = r["Volume"]
        records.append({
            "date": _format_bar_date(idx, interval=interval),
            "open": round(float(r["Open"]), 2),
            "high": round(float(r["High"]), 2),
            "low": round(float(r["Low"]), 2),
            "close": round(float(r["Close"]), 2),
            "volume": int(vol) if isinstance(vol, (int, float)) and math.isfinite(float(vol)) else 0,
        })
    return records


def _patch_latest_daily_bar(ticker, records: list[dict]) -> list[dict]:
    """Backfill latest session bar from period='1d' and live intraday/fast_info ticks."""
    by_date = {b["date"]: dict(b) for b in records}
    latest_recs: list[dict] = []
    try:
        df_1d = ticker.history(period="1d", interval="1d")
        latest_recs = _df_to_records(df_1d, interval="1d")
    except Exception:
        latest_recs = []

    intraday_today: list[dict] = []
    if not latest_recs or _is_nse_live_hours():
        try:
            df_1m = ticker.history(period="1d", interval="1m")
            intraday_today = _df_to_records(df_1m, interval="1m")
            if intraday_today:
                last_day = intraday_today[-1]["date"][:10]
                agg = {
                    "date": last_day,
                    "open": intraday_today[0]["open"],
                    "high": max(b["high"] for b in intraday_today),
                    "low": min(b["low"] for b in intraday_today),
                    "close": intraday_today[-1]["close"],
                    "volume": sum(b["volume"] for b in intraday_today),
                }
                if not latest_recs:
                    latest_recs = [agg]
                elif latest_recs[-1]["date"] == last_day:
                    latest_recs[-1]["close"] = agg["close"]
                    latest_recs[-1]["high"] = round(max(latest_recs[-1]["high"], agg["high"]), 2)
                    latest_recs[-1]["low"] = round(min(latest_recs[-1]["low"], agg["low"]), 2)
                    latest_recs[-1]["volume"] = max(latest_recs[-1]["volume"], agg["volume"])
        except Exception:
            pass

    for bar in latest_recs:
        by_date[bar["date"]] = bar

    if _is_nse_live_hours() and hasattr(ticker, "fast_info"):
        try:
            fi = ticker.fast_info
            lp = fi.get("lastPrice") if isinstance(fi, dict) else getattr(fi, "last_price", None) or fi.get("lastPrice")
            if isinstance(lp, (int, float)) and math.isfinite(float(lp)) and float(lp) > 0:
                live_px = round(float(lp), 2)
                today_str = datetime.now(IST).date().isoformat()
                if today_str in by_date:
                    cur = by_date[today_str]
                    cur["close"] = live_px
                    cur["high"] = round(max(cur["high"], live_px), 2)
                    cur["low"] = round(min(cur["low"], live_px), 2)
        except Exception:
            pass

    return [by_date[d] for d in sorted(by_date)]


class MarketDataTool(BaseTool):
    name = "market_data"
    description = "Fetch OHLCV for a symbol via yfinance (NSE/BSE auto-normalized). Valid periods: 1d, 5d, 1mo, 3mo, 6mo, 1y, 2y, 5y, 10y, ytd, max."
    parameters = {"type": "object", "properties": {"symbol": {"type": "string"}, "period": {"type": "string"}, "interval": {"type": "string"}}, "required": ["symbol"]}
    readonly = True

    def execute(self, symbol="", period="1mo", interval="1d", force_refresh: bool = False, **kw):
        import yfinance as yf
        from src.trading.symbols import resolve_bse_alias
        try:
            sym = resolve_bse_alias(normalize(symbol))
        except ValueError as exc:
            return json.dumps({"error": str(exc), "period": normalize_period(period)})
        norm_period = normalize_period(period)
        norm_interval = (interval or "1d").strip()
        key = _cache_key("md_v3", sym, norm_period, norm_interval)
        ttl = _effective_ttl(norm_period, norm_interval)
        if not force_refresh:
            cached = _cache_get(key, ttl=ttl)
            if cached:
                return json.dumps({**cached, "source": "disk_cache"})
        try:
            provider_symbol = sym
            t = yf.Ticker(sym)
            try:
                df = t.history(period=norm_period, interval=norm_interval)
            except TypeError:
                raise
            except Exception:
                df = None
            need_ns_hist = (df is None or df.empty) or (
                sym.endswith(".BO")
                and norm_period in ("3mo", "6mo", "1y", "2y", "5y", "ytd", "max")
                and len(df) < 15
            )
            if need_ns_hist and sym.endswith(".BO"):
                ns_fallback = sym[:-3] + ".NS"
                t_ns = yf.Ticker(ns_fallback)
                try:
                    df_ns = t_ns.history(period=norm_period, interval=norm_interval)
                except Exception:
                    df_ns = None
                if df_ns is not None and len(df_ns) > (len(df) if df is not None else 0):
                    df = df_ns
                    t = t_ns
                    provider_symbol = ns_fallback
            records = _df_to_records(df, interval=norm_interval) if df is not None else []
            if norm_interval == "1d":
                records = _patch_latest_daily_bar(t, records)
            if not records:
                return json.dumps({"error": f"no data for {sym}", "period": norm_period})
            out = {
                "symbol": sym,
                "provider_symbol": provider_symbol,
                "period": norm_period,
                "interval": norm_interval,
                "bar_count": len(records),
                "start_date": records[0]["date"],
                "end_date": records[-1]["date"],
                "bars": records,
                "last_close": records[-1]["close"],
                "fetched_at": time.time(),
            }
            _cache_set(key, out)
            return json.dumps(out)
        except Exception as e:
            return json.dumps({"error": str(e), "period": norm_period})
