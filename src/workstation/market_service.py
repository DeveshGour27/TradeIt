"""Market OHLCV caching, technical indicator computation, and live-signal helpers."""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from src.swarm.live_signal import evaluate_live_signal
from src.tools.market import MarketDataTool, _effective_ttl, normalize_period
from src.tools.stock_fundamentals import StockFundamentalsTool
from src.trading.paper_engine import PaperEngine
from src.trading.ticker import normalize as normalize_ticker
from src.workstation.utils import _is_finite, _read_json_safe, _ws_override

CACHE_DIR = Path("data/cache")

_PERIOD_BAR_LIMITS = {
    "1d": 2,
    "5d": 5,
    "1mo": 22,
    "3mo": 63,
    "6mo": 126,
    "1y": 252,
    "2y": 504,
    "5y": 1260,
}

_MISSING_PRICE_CACHE: dict[str, float] = {}


def _clean_bars(bars: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Filter out incomplete bars with NaN/null OHLC values."""
    cleaned: list[dict[str, Any]] = []
    for b in bars or []:
        if not isinstance(b, dict):
            continue
        if all(_is_finite(b.get(k)) for k in ("open", "high", "low", "close")):
            vol = b.get("volume", 0)
            cleaned.append({
                "date": str(b.get("date", "")),
                "open": round(float(b["open"]), 2),
                "high": round(float(b["high"]), 2),
                "low": round(float(b["low"]), 2),
                "close": round(float(b["close"]), 2),
                "volume": int(vol) if _is_finite(vol) else 0,
            })
    return cleaned


def _find_cached_bars(symbol: str, norm_period: str, interval: str = "1d") -> dict[str, Any] | None:
    """Find best matching cached OHLCV JSON in data/cache even if TTL expired (offline fallback)."""
    cache_dir = Path(_ws_override("CACHE_DIR", CACHE_DIR))
    if not cache_dir.exists():
        return None
    sym = normalize_ticker(symbol)
    exact_candidates: list[tuple[str, int, float, dict[str, Any]]] = []
    fallback_candidates: list[tuple[str, int, float, dict[str, Any]]] = []
    latest_daily_by_date: dict[str, tuple[float, dict[str, Any]]] = {}

    for f in cache_dir.glob("*.json"):
        if f.name.startswith("fred_"):
            continue
        data = _read_json_safe(f)
        if not isinstance(data, dict) or data.get("symbol") != sym:
            continue
        bars = _clean_bars(data.get("bars"))
        if not bars:
            continue
        data = dict(data)
        data["dropped_bars"] = len(data["bars"]) - len(bars)
        data["bars"] = bars
        data["bar_count"] = len(bars)
        data["start_date"] = bars[0]["date"]
        data["end_date"] = bars[-1]["date"]
        data["last_close"] = bars[-1]["close"]
        mtime = f.stat().st_mtime
        if data.get("interval", "1d") == "1d":
            for b in bars:
                dt = b["date"]
                prev = latest_daily_by_date.get(dt)
                if prev is None or mtime > prev[0]:
                    latest_daily_by_date[dt] = (mtime, b)
        if data.get("period") == norm_period and data.get("interval", "1d") == interval:
            exact_candidates.append((data["end_date"], len(bars), mtime, data))
        elif data.get("interval", "1d") == "1d":
            fallback_candidates.append((data["end_date"], len(bars), mtime, data))

    def _merge_newer_daily(chosen_data: dict[str, Any]) -> dict[str, Any]:
        if interval != "1d" or not latest_daily_by_date:
            return chosen_data
        by_date = {b["date"]: b for b in (chosen_data.get("bars") or [])}
        last_dt = chosen_data.get("end_date") or ""
        merged = False
        for dt, (_, bar) in sorted(latest_daily_by_date.items()):
            if dt > last_dt:
                by_date[dt] = bar
                merged = True
        if merged:
            bars = [by_date[k] for k in sorted(by_date)]
            limit = _PERIOD_BAR_LIMITS.get(norm_period)
            if limit:
                bars = bars[-limit:]
            # A merged series no longer has a single retrieval timestamp.
            chosen_data["fetched_at"] = None
            chosen_data["bars"] = bars
            chosen_data["bar_count"] = len(bars)
            chosen_data["start_date"] = bars[0]["date"]
            chosen_data["end_date"] = bars[-1]["date"]
            chosen_data["last_close"] = bars[-1]["close"]
        return chosen_data

    if exact_candidates:
        exact_candidates.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
        chosen = dict(exact_candidates[0][3])
        chosen_mtime = exact_candidates[0][2]
        chosen = _merge_newer_daily(chosen)
        chosen["source"] = "disk_cache"
        chosen["_mtime"] = chosen_mtime
        return chosen

    if fallback_candidates:
        fallback_candidates.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
        chosen = dict(fallback_candidates[0][3])
        chosen_mtime = fallback_candidates[0][2]
        chosen = _merge_newer_daily(chosen)
        bars = list(chosen.get("bars") or [])
        limit = _PERIOD_BAR_LIMITS.get(norm_period, len(bars))
        if len(bars) > limit:
            bars = bars[-limit:]
        chosen["bars"] = bars
        chosen["interval"] = "1d"
        chosen["period"] = norm_period
        chosen["bar_count"] = len(bars)
        if bars:
            chosen["start_date"] = bars[0].get("date")
            chosen["end_date"] = bars[-1].get("date")
            chosen["last_close"] = bars[-1].get("close")
        chosen["source"] = "disk_cache_sliced"
        chosen["_mtime"] = chosen_mtime
        return chosen
    return None


def _compute_series_indicators(bars: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute SMA20, SMA50, RSI14, and summary statistics over OHLCV bars."""
    closes = [float(b.get("close", 0.0)) for b in bars]
    highs = [float(b.get("high", 0.0)) for b in bars]
    lows = [float(b.get("low", 0.0)) for b in bars]
    vols = [float(b.get("volume", 0.0)) for b in bars]
    n = len(closes)

    def _sma(window: int) -> list[float | None]:
        out: list[float | None] = []
        acc = 0.0
        for i, c in enumerate(closes):
            acc += c
            if i >= window:
                acc -= closes[i - window]
            if i >= window - 1:
                out.append(round(acc / window, 2))
            else:
                out.append(None)
        return out

    rsi: list[float | None] = [None] * n
    if n > 14:
        gains: list[float] = []
        losses: list[float] = []
        for i in range(1, n):
            diff = closes[i] - closes[i - 1]
            gains.append(max(diff, 0.0))
            losses.append(max(-diff, 0.0))
        for i in range(14, n):
            avg_gain = sum(gains[i - 14:i]) / 14.0
            avg_loss = sum(losses[i - 14:i]) / 14.0
            if avg_loss == 0.0:
                rsi[i] = 100.0 if avg_gain > 0 else 50.0
            else:
                rs = avg_gain / avg_loss
                rsi[i] = round(100.0 - (100.0 / (1.0 + rs)), 2)

    sma20 = _sma(20)
    sma50 = _sma(50)
    first_close = closes[0] if n else 0.0
    last_close = closes[-1] if n else 0.0
    prev_close = closes[-2] if n >= 2 else last_close
    day_change = round(last_close - prev_close, 2)
    day_change_pct = round((day_change / prev_close) * 100.0, 2) if prev_close else 0.0
    period_change_pct = round(((last_close - first_close) / first_close) * 100.0, 2) if first_close else 0.0
    avg_vol = int(sum(vols) / n) if n else 0

    enriched_bars = [
        {**b, "sma20": sma20[i], "sma50": sma50[i], "rsi14": rsi[i]}
        for i, b in enumerate(bars)
    ]

    return {
        "bars": enriched_bars,
        "summary": {
            "last_close": round(last_close, 2),
            "prev_close": round(prev_close, 2),
            "day_change": day_change,
            "day_change_pct": day_change_pct,
            "period_change_pct": period_change_pct,
            "period_high": round(max(highs), 2) if highs else 0.0,
            "period_low": round(min(lows), 2) if lows else 0.0,
            "latest_rsi14": next((v for v in reversed(rsi) if v is not None), None),
            "latest_sma20": next((v for v in reversed(sma20) if v is not None), None),
            "latest_sma50": next((v for v in reversed(sma50) if v is not None), None),
            "avg_volume": avg_vol,
            "last_volume": int(vols[-1]) if vols else 0,
        },
    }


def fetch_market_payload(symbol: str, period: str = "6mo", interval: str = "1d", refresh: bool = False) -> dict[str, Any]:
    """Fetch OHLCV series via MarketDataTool with resilient disk-cache fallback."""
    try:
        sym = normalize_ticker(symbol)
    except ValueError as exc:
        return {
            "symbol": symbol.strip().upper(),
            "period": normalize_period(period),
            "interval": (interval or "1d").strip(),
            "source": "unavailable",
            "error": str(exc),
            "bars": [],
            "summary": {},
        }
    norm_period = normalize_period(period)
    norm_interval = (interval or "1d").strip()

    raw = MarketDataTool().execute(symbol=sym, period=norm_period, interval=norm_interval, force_refresh=refresh)
    parsed = json.loads(raw)
    source = parsed.get("source", "yfinance") if isinstance(parsed, dict) else "yfinance"
    clean = _clean_bars(parsed.get("bars")) if isinstance(parsed, dict) else []

    if (isinstance(parsed, dict) and parsed.get("error")) or not clean:
        cached = _find_cached_bars(sym, norm_period, norm_interval)
        if cached:
            parsed = cached
            clean = _clean_bars(cached.get("bars"))
            source = str(cached.get("source", "disk_cache"))
        else:
            return {
                "symbol": sym,
                "period": norm_period,
                "interval": norm_interval,
                "source": "unavailable",
                "error": parsed.get("error", f"No data for {sym}"),
                "bars": [],
                "summary": {},
            }

    computed = _compute_series_indicators(clean)
    return {
        "symbol": parsed.get("symbol", sym),
        "period": parsed.get("period", norm_period),
        "interval": parsed.get("interval", norm_interval),
        "source": source,
        "provider_symbol": parsed.get("provider_symbol", sym),
        "dropped_bars": parsed.get("dropped_bars", 0) + max(0, len(parsed.get("bars", [])) - len(clean)),
        "fetched_at": parsed.get("fetched_at"),
        "bar_count": len(computed["bars"]),
        "start_date": clean[0]["date"],
        "end_date": clean[-1]["date"],
        "bars": computed["bars"],
        "summary": computed["summary"],
    }


def _latest_cached_prices(symbols: list[str]) -> dict[str, float]:
    """Gather latest available close price per symbol, refreshing stale caches during market hours."""
    prices: dict[str, float] = {}
    now = time.time()
    ttl = _effective_ttl("1mo", "1d")
    fetch_fn = _ws_override("fetch_market_payload", fetch_market_payload)
    for sym in symbols:
        try:
            norm = normalize_ticker(sym)
        except ValueError:
            continue
        c_1d = _find_cached_bars(norm, "1d", "1d")
        c_1mo = _find_cached_bars(norm, "1mo", "1d")
        candidates = [c for c in (c_1d, c_1mo) if c and c.get("last_close") is not None]
        if candidates:
            candidates.sort(key=lambda c: (str(c.get("end_date") or ""), float(c.get("_mtime") or 0.0)), reverse=True)
            best = candidates[0]
            age = now - float(best.get("_mtime") or 0.0)
            if age < ttl:
                prices[norm] = float(best["last_close"])
                continue
        if _MISSING_PRICE_CACHE.get(norm, 0.0) > now:
            if candidates:
                prices[norm] = float(candidates[0]["last_close"])
            continue
        live = fetch_fn(norm, period="5d", interval="1d")
        last_close = (live.get("summary") or {}).get("last_close")
        if isinstance(last_close, (int, float)) and _is_finite(last_close) and float(last_close) > 0.0:
            prices[norm] = float(last_close)
        elif candidates:
            prices[norm] = float(candidates[0]["last_close"])
        else:
            _MISSING_PRICE_CACHE[norm] = now + 300.0
    return prices


def _run_live_signal(symbol: str, period: str = "1d", interval: str | None = None, refresh: bool = True) -> dict[str, Any]:
    started = time.monotonic()
    try:
        sym = normalize_ticker(symbol)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    norm_period = normalize_period(period)
    resolved_interval = interval if interval is not None else ("5m" if norm_period == "1d" else "1d")
    fetch_fn = _ws_override("fetch_market_payload", fetch_market_payload)

    market_payload = fetch_fn(symbol=sym, period=norm_period, interval=resolved_interval, refresh=refresh)
    daily_payload = (
        fetch_fn(symbol=sym, period="1mo", interval="1d", refresh=refresh)
        if resolved_interval != "1d" or norm_period == "1d"
        else market_payload
    )
    try:
        fund_raw = StockFundamentalsTool().execute(symbol=sym, section="info")
        fundamentals = json.loads(fund_raw)
    except Exception as exc:
        fundamentals = {"error": str(exc)}

    pe_cls = _ws_override("PaperEngine", PaperEngine)
    pe = pe_cls()
    try:
        positions = pe.get_positions()
        prices = _latest_cached_prices([p["symbol"] for p in positions] + [sym])
        nav = pe.get_nav(prices)
        held = next((p for p in positions if p["symbol"] == sym), None)
        held_qty = int(held["qty"]) if held else 0
        held_val = float(prices.get(sym, held["avg_price"] if held else 0.0)) * held_qty
        port_snap = {
            "cash": nav.get("cash", 1000000.0),
            "total_nav": nav.get("total_nav", 1000000.0),
            "held_qty": held_qty,
            "held_weight_pct": (held_val / nav["total_nav"] * 100.0) if nav.get("total_nav") else 0.0,
            "open_positions": len(positions),
            "halted": bool(nav.get("kill_switch") or pe.is_halted()),
        }
    finally:
        pe.conn.close()

    result = evaluate_live_signal(
        market_payload=market_payload,
        daily_payload=daily_payload,
        fundamentals=fundamentals,
        portfolio=port_snap,
    )
    from src.workstation.evaluation import record
    result["tracking"] = record(
        market_payload.get("provider_symbol", sym), result["generated_at"], result["agents"],
        result["grounding"], time.monotonic() - started, result.get("tokens", 0),
        market_payload.get("source", "unknown"), market_payload.get("end_date"), result["confidence"],
    )
    return result
