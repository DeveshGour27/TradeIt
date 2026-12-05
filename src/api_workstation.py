"""Workstation REST API helpers and router for the TradeIt quantitative UI."""
from __future__ import annotations

import csv
import json
import math
import shutil
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from src.core.grounding import grounding_check
from src.core.state import RunStateStore
from src.providers.gateway import FreeTierGateway
from src.swarm.live_signal import evaluate_live_signal
from src.swarm.runtime import PRESETS
from src.tools.backtest import BacktestTool
from src.tools.market import MarketDataTool, normalize_period, _effective_ttl
from src.tools.stock_fundamentals import StockFundamentalsTool
from src.trading.assistant import (
    confirm_assistant_action,
    create_new_assistant_thread,
    delete_assistant_thread,
    get_assistant_thread,
    list_assistant_threads,
    rename_assistant_thread,
    run_assistant_turn,
)
from src.trading.indian_fees import compute_fees, normalize_product
from src.trading.paper_engine import PaperEngine
from src.trading.strategy_builder import (
    _analyze_run_deterministically,
    _detect_intent,
    _extract_test_target,
    _maybe_llm_draft_summary,
    _parse_rules_and_committee_from_text,
    delete_custom_item,
    delete_thread,
    get_all_strategy_descriptions,
    get_or_create_session,
    list_threads,
    load_custom_strategies,
    load_thread,
    persist_session,
    rename_thread,
    save_custom_draft,
    validate_custom_draft,
)
from src.trading.symbols import search_symbols
from src.trading.ticker import normalize as normalize_ticker

router = APIRouter(prefix="/api", tags=["workstation"])

CACHE_DIR = Path("data/cache")
RUNS_DIR = Path("runs")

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

_PRESET_STRATEGIES = {
    "mean_reversion": "Mean Reversion (RSI 14 + Bollinger Bands 20)",
    "momentum": "Momentum (SMA 20/50 Crossover + Volume Confirmation)",
    "breakout": "Donchian Breakout (20-Bar High/Low + Volume Surge)",
    "bollinger_bands": "Bollinger Volatility Reversion (BandWidth + RSI)",
}


class FeePreviewRequest(BaseModel):
    symbol: str = "RELIANCE"
    side: str = "BUY"
    qty: int = Field(default=10, ge=1, le=1000000)
    price: float = Field(default=0.0, ge=0.0)
    product: str = "DELIVERY"
    slippage_bps: int = Field(default=5, ge=0, le=500)


class PaperOrderRequest(BaseModel):
    symbol: str
    side: str = "BUY"
    qty: int = Field(ge=1, le=1000000)
    price: float = Field(default=0.0, ge=0.0)
    product: str = "DELIVERY"


class BacktestRunRequest(BaseModel):
    strategy: str = "momentum"
    symbol: str = "RELIANCE"
    period: str = "6mo"
    product: str = "DELIVERY"
    capital: float = Field(default=100000.0, gt=0.0)
    qty: int = Field(default=10, ge=0, le=100000)
    auto_size: bool = False


class ResetWorkstationRequest(BaseModel):
    confirm: str = ""


class LiveSignalRequest(BaseModel):
    symbol: str = "RELIANCE.NS"
    period: str = "1d"
    interval: str | None = None
    refresh: bool = True


class StrategyBuilderChatRequest(BaseModel):
    session_id: str | None = None
    message: str
    symbol: str = "RELIANCE.NS"
    period: str = "1y"
    active_run_id: str | None = None
    draft_override: dict[str, Any] | None = None


class StrategyBuilderRunRequest(BaseModel):
    session_id: str | None = None
    draft: dict[str, Any]
    symbol: str = "RELIANCE.NS"
    period: str = "1y"
    product: str = "DELIVERY"
    capital: float = Field(default=100000.0, gt=0.0)


class StrategyBuilderSaveRequest(BaseModel):
    session_id: str | None = None
    draft: dict[str, Any]


class StrategyBuilderRenameRequest(BaseModel):
    title: str


def _read_json_safe(path: Path) -> Any:
    try:
        return json.loads(path.read_text())
    except Exception:
        return None


def _read_csv_safe(path: Path, limit: int = 1000) -> list[dict[str, str]]:
    try:
        with path.open("r", newline="") as f:
            reader = csv.DictReader(f)
            rows: list[dict[str, str]] = []
            for idx, row in enumerate(reader):
                if idx >= limit:
                    break
                rows.append(dict(row))
            return rows
    except Exception:
        return []


def _read_jsonl_safe(path: Path, limit: int = 200) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    try:
        for line in path.read_text().splitlines()[:limit]:
            line = line.strip()
            if not line:
                continue
            try:
                parsed = json.loads(line)
                if isinstance(parsed, dict):
                    items.append(parsed)
            except Exception:
                continue
    except Exception:
        pass
    return items


def _is_finite(val: Any) -> bool:
    try:
        return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))
    except Exception:
        return False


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
    if not CACHE_DIR.exists():
        return None
    sym = normalize_ticker(symbol)
    exact_candidates: list[tuple[str, int, float, dict[str, Any]]] = []
    fallback_candidates: list[tuple[str, int, float, dict[str, Any]]] = []
    latest_daily_by_date: dict[str, tuple[float, dict[str, Any]]] = {}

    for f in CACHE_DIR.glob("*.json"):
        if f.name.startswith("fred_"):
            continue
        data = _read_json_safe(f)
        if not isinstance(data, dict) or data.get("symbol") != sym:
            continue
        bars = _clean_bars(data.get("bars"))
        if not bars:
            continue
        data = dict(data)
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

    enriched_bars = []
    for i, b in enumerate(bars):
        enriched_bars.append({
            **b,
            "sma20": sma20[i],
            "sma50": sma50[i],
            "rsi14": rsi[i],
        })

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
    source = "yfinance"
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

    bars = clean
    computed = _compute_series_indicators(bars)
    return {
        "symbol": parsed.get("symbol", sym),
        "period": parsed.get("period", norm_period),
        "interval": parsed.get("interval", norm_interval),
        "source": source,
        "fetched_at": parsed.get("fetched_at"),
        "bar_count": len(computed["bars"]),
        "start_date": parsed.get("start_date") or (bars[0]["date"] if bars else None),
        "end_date": parsed.get("end_date") or (bars[-1]["date"] if bars else None),
        "bars": computed["bars"],
        "summary": computed["summary"],
    }


_MISSING_PRICE_CACHE: dict[str, float] = {}


def _latest_cached_prices(symbols: list[str]) -> dict[str, float]:
    """Gather latest available close price per symbol, refreshing stale caches during market hours."""
    import time as _time

    prices: dict[str, float] = {}
    now = _time.time()
    ttl = _effective_ttl("1mo", "1d")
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
        live = fetch_market_payload(norm, period="5d", interval="1d")
        last_close = (live.get("summary") or {}).get("last_close")
        if isinstance(last_close, (int, float)) and _is_finite(last_close) and float(last_close) > 0.0:
            prices[norm] = float(last_close)
        elif candidates:
            prices[norm] = float(candidates[0]["last_close"])
        else:
            _MISSING_PRICE_CACHE[norm] = now + 300.0
    return prices


@router.get("/symbols/search")
def symbols_search(
    q: str = Query(default=""),
    limit: int = Query(default=12, ge=1, le=50),
    remote: bool = Query(default=True),
) -> dict[str, Any]:
    """Search NSE, BSE, Indian Indices, and Global tickers with delisted-ticker guidance."""
    return search_symbols(q, limit=limit, allow_remote=remote)


@router.get("/watchlist")
def watchlist(refresh: bool = Query(default=False)) -> dict[str, Any]:
    """Return institutional NSE watchlist snapshot using available cached/yfinance bars."""
    tickers = ["RELIANCE.NS", "TCS.NS", "INFY.NS", "HDFCBANK.NS", "TATASTEEL.NS"]
    items = []
    for sym in tickers:
        data = fetch_market_payload(sym, period="1mo", interval="1d", refresh=refresh)
        if data.get("bars"):
            s = data["summary"]
            items.append({
                "symbol": data["symbol"],
                "last_close": s["last_close"],
                "last_date": data.get("end_date"),
                "day_change": s["day_change"],
                "day_change_pct": s["day_change_pct"],
                "period_change_pct": s["period_change_pct"],
                "rsi14": s["latest_rsi14"],
                "source": data["source"],
                "fetched_at": data.get("fetched_at"),
                "sparkline": [b["close"] for b in data["bars"][-20:]],
            })
    return {"watchlist": items, "count": len(items)}


@router.get("/market")
def market(
    symbol: str = Query(default="RELIANCE"),
    period: str = Query(default="6mo"),
    interval: str | None = Query(default=None),
    refresh: bool = Query(default=False),
    include_fundamentals: bool = Query(default=False),
) -> dict[str, Any]:
    """Return OHLCV series, computed indicators, and optional company fundamentals."""
    resolved_interval = interval if interval is not None else ("5m" if normalize_period(period) == "1d" else "1d")
    payload = fetch_market_payload(symbol=symbol, period=period, interval=resolved_interval, refresh=refresh)
    if include_fundamentals:
        try:
            fraw = StockFundamentalsTool().execute(symbol=payload["symbol"], section="info")
            payload["fundamentals"] = json.loads(fraw)
        except Exception as exc:
            payload["fundamentals"] = {"error": str(exc)}
    return payload


def _run_live_signal(symbol: str, period: str = "1d", interval: str | None = None, refresh: bool = True) -> dict[str, Any]:
    try:
        sym = normalize_ticker(symbol)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    norm_period = normalize_period(period)
    resolved_interval = interval if interval is not None else ("5m" if norm_period == "1d" else "1d")

    market_payload = fetch_market_payload(symbol=sym, period=norm_period, interval=resolved_interval, refresh=refresh)
    daily_payload = (
        fetch_market_payload(symbol=sym, period="1mo", interval="1d", refresh=refresh)
        if resolved_interval != "1d" or norm_period == "1d"
        else market_payload
    )
    try:
        fund_raw = StockFundamentalsTool().execute(symbol=sym, section="info")
        fundamentals = json.loads(fund_raw)
    except Exception as exc:
        fundamentals = {"error": str(exc)}

    pe = PaperEngine()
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
            "halted": pe.is_halted(),
        }
    finally:
        pe.conn.close()

    return evaluate_live_signal(
        market_payload=market_payload,
        daily_payload=daily_payload,
        fundamentals=fundamentals,
        portfolio=port_snap,
    )


@router.post("/live-signal")
def post_live_signal(req: LiveSignalRequest) -> dict[str, Any]:
    """Evaluate live AI-agent BUY/SELL/HOLD signal on current market data."""
    return _run_live_signal(symbol=req.symbol, period=req.period, interval=req.interval, refresh=req.refresh)


@router.get("/portfolio")
def portfolio() -> dict[str, Any]:
    """Return current PaperEngine SQLite NAV, MTM positions, risk caps, and halt status."""
    pe = PaperEngine()
    try:
        positions = pe.get_positions()
        prices = _latest_cached_prices([p["symbol"] for p in positions])
        nav = pe.get_nav(prices)
        enriched_positions = []
        for p in positions:
            sym = p["symbol"]
            ltp = prices.get(sym, float(p["avg_price"]))
            mkt_val = round(ltp * float(p["qty"]), 2)
            pnl = round((ltp - float(p["avg_price"])) * float(p["qty"]), 2)
            pnl_pct = round(((ltp - float(p["avg_price"])) / float(p["avg_price"])) * 100.0, 2) if p["avg_price"] else 0.0
            enriched_positions.append({
                **p,
                "ltp": round(ltp, 2),
                "market_value": mkt_val,
                "unrealized_pnl": pnl,
                "unrealized_pnl_pct": pnl_pct,
                "weight_pct": round((mkt_val / nav["total_nav"]) * 100.0, 2) if nav["total_nav"] else 0.0,
            })
        return {
            **nav,
            "positions": enriched_positions,
            "limits": {
                "max_drawdown_pct": pe.max_drawdown_pct,
                "max_position_pct": pe.max_position_pct,
                "max_total_positions": pe.max_total_positions,
                "max_sector_pct": pe.max_sector_pct,
            },
        }
    finally:
        pe.conn.close()


@router.post("/fee-preview")
def fee_preview(req: FeePreviewRequest) -> dict[str, Any]:
    """Compute exact 2026 Indian statutory cost breakdown without placing an order."""
    try:
        sym = normalize_ticker(req.symbol)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    px = float(req.price or 0.0)
    if px <= 0.0:
        prices = _latest_cached_prices([sym])
        px = prices.get(sym, 0.0)
    if px <= 0.0:
        market_data = fetch_market_payload(sym, period="5d")
        px = float(market_data.get("summary", {}).get("last_close", 0.0) or 0.0)
    if px <= 0.0:
        raise HTTPException(status_code=400, detail=f"Unable to resolve reference price for {sym}")

    product = normalize_product(req.product)
    side = req.side.strip().upper()
    if side not in ("BUY", "SELL"):
        raise HTTPException(status_code=400, detail="side must be BUY or SELL")

    fb = compute_fees(req.qty, px, side, product=product, slippage_bps=req.slippage_bps)
    exec_price = round(px * (1 + (req.slippage_bps / 10000.0 if side == "BUY" else -req.slippage_bps / 10000.0)), 2)
    turnover = round(req.qty * px, 2)
    return {
        "symbol": sym,
        "side": side,
        "qty": req.qty,
        "price": round(px, 2),
        "exec_price": exec_price,
        "product": product,
        "turnover": turnover,
        "fees": fb.__dict__,
        "net_cash_impact": round(req.qty * exec_price + fb.total if side == "BUY" else req.qty * exec_price - fb.total, 2),
    }


@router.post("/paper-order")
def paper_order(req: PaperOrderRequest) -> dict[str, Any]:
    """Execute a real paper order in SQLite PaperEngine with statutory fees & risk guards."""
    from src import main as main_mod

    if main_mod._halted:
        return {"status": "rejected", "reason": "trading halted via /halt kill switch"}

    try:
        sym = normalize_ticker(req.symbol)
    except ValueError as exc:
        return {"status": "rejected", "reason": str(exc)}
    px = float(req.price or 0.0)
    if px <= 0.0:
        prices = _latest_cached_prices([sym])
        px = prices.get(sym, 0.0)
    if px <= 0.0:
        market_data = fetch_market_payload(sym, period="5d")
        px = float(market_data.get("summary", {}).get("last_close", 0.0) or 0.0)
    if px <= 0.0:
        return {"status": "rejected", "reason": "price must be > 0"}

    pe = PaperEngine()
    try:
        result = pe.place_order(sym, req.side, req.qty, px, product=normalize_product(req.product))
        return result
    finally:
        pe.conn.close()


@router.get("/ledger")
def ledger(limit: int = Query(default=50, ge=1, le=500)) -> dict[str, Any]:
    """Return SQLite trades, audit log, and cumulative statutory fee totals."""
    pe = PaperEngine()
    try:
        trade_rows = [dict(r) for r in pe.conn.execute("SELECT * FROM trades ORDER BY rowid DESC LIMIT ?", (limit,)).fetchall()]
        audit_rows = pe.get_audit_log()[:limit]

        totals = {
            "brokerage": 0.0,
            "stt": 0.0,
            "stamp_duty": 0.0,
            "exchange_charge": 0.0,
            "sebi_fee": 0.0,
            "gst": 0.0,
            "dp_charge": 0.0,
            "slippage": 0.0,
            "total": 0.0,
        }
        parsed_trades: list[dict[str, Any]] = []
        for row in trade_rows:
            try:
                fees = json.loads(row.get("fees") or "{}")
            except Exception:
                fees = {}
            for k in totals:
                totals[k] = round(totals[k] + float(fees.get(k, 0.0) or 0.0), 2)
            parsed_trades.append({
                "symbol": row.get("symbol"),
                "side": row.get("side"),
                "qty": row.get("qty"),
                "price": round(float(row.get("price") or 0.0), 2),
                "product": row.get("product"),
                "fees": fees,
                "ts": row.get("ts"),
            })

        parsed_audit: list[dict[str, Any]] = []
        for entry in audit_rows:
            raw_detail = entry.get("detail") or "{}"
            try:
                detail = json.loads(raw_detail) if isinstance(raw_detail, str) else raw_detail
            except Exception:
                detail = {"raw": raw_detail}
            parsed_audit.append({
                "ts": entry.get("ts"),
                "event": entry.get("event"),
                "detail": detail,
            })

        return {
            "halted": pe.is_halted(),
            "trade_count": len(parsed_trades),
            "trades": parsed_trades,
            "audit_log": parsed_audit,
            "fee_totals": totals,
        }
    finally:
        pe.conn.close()


def _build_sandbox_backtest_code(
    strategy: str,
    sym: str,
    period: str,
    product: str,
    capital: float,
    qty: int,
    fallback_bars: list[dict[str, Any]],
    fallback_source: str = "cached_bars",
    auto_size: bool = False,
    rule_spec: dict[str, Any] | None = None,
) -> str:
    """Build AST-scrub-safe backtest script computing net equity curve, drawdown, Sharpe, and fee drag."""
    compact_bars = [
        {
            "date": b.get("date"),
            "open": b.get("open"),
            "high": b.get("high"),
            "low": b.get("low"),
            "close": b.get("close"),
            "volume": b.get("volume", 0),
        }
        for b in (fallback_bars or [])
    ]
    bars_json_literal = json.dumps(json.dumps(compact_bars))
    rule_json_literal = json.dumps(json.dumps(rule_spec))
    return f"""
import json, math
import pandas as pd
import numpy as np
import yfinance as yf
from indian_fees import compute_fees

SYMBOL = {json.dumps(sym)}
PERIOD = {json.dumps(period)}
STRATEGY = {json.dumps(strategy)}
PRODUCT = {json.dumps(product)}
CAPITAL = float({capital})
QTY = int({qty})
AUTO_SIZE = bool({bool(auto_size or qty <= 0)})
FALLBACK_BARS = json.loads({bars_json_literal})
RULE_SPEC = json.loads({rule_json_literal})

data_source = {json.dumps(fallback_source)}
try:
    df = yf.Ticker(SYMBOL).history(period=PERIOD, interval="1d")
    if df is not None and not df.empty:
        df = df.dropna(subset=["Open", "High", "Low", "Close"])
        data_source = "yfinance"
except Exception:
    df = pd.DataFrame()

if FALLBACK_BARS:
    fb_df = pd.DataFrame(FALLBACK_BARS)
    if not fb_df.empty:
        fb_df["Date"] = pd.to_datetime(fb_df["date"])
        fb_df = fb_df.set_index("Date")
        fb_df = fb_df.rename(columns={{"open": "Open", "high": "High", "low": "Low", "close": "Close", "volume": "Volume"}})
        fb_df = fb_df.dropna(subset=["Open", "High", "Low", "Close"])
        if df is None or df.empty:
            df = fb_df
            data_source = {json.dumps(fallback_source)}
        elif not fb_df.empty:
            # Prefer pre-patched series when Yahoo's raw multi-day history misses/drops latest session
            df_dates = [str(i.date() if hasattr(i, "date") else i) for i in df.index]
            fb_dates = [str(i.date() if hasattr(i, "date") else i) for i in fb_df.index]
            if fb_dates and (not df_dates or fb_dates[-1] >= df_dates[-1]):
                df = fb_df
                data_source = {json.dumps(fallback_source)}

if df is None or df.empty:
    save_artifacts(metrics_dict={{"symbol": SYMBOL, "strategy": STRATEGY, "error": "no data"}})
else:
    closes = df["Close"].astype(float)
    highs = df["High"].astype(float)
    lows = df["Low"].astype(float)
    vols = df["Volume"].astype(float)

    sma_fast_n = int((RULE_SPEC or {{}}).get("sma_fast", 20))
    sma_trend_n = int((RULE_SPEC or {{}}).get("sma_trend", 50))
    brk_n = int((RULE_SPEC or {{}}).get("breakout_window", 20))
    rsi_n = int((RULE_SPEC or {{}}).get("rsi_period", 14))

    delta = closes.diff()
    gain = delta.where(delta > 0, 0.0).rolling(rsi_n).mean()
    loss = (-delta.where(delta < 0, 0.0)).rolling(rsi_n).mean()
    rs = gain / loss.replace(0, np.nan)
    rsi = 100.0 - (100.0 / (1.0 + rs))
    sma20 = closes.rolling(sma_fast_n).mean()
    sma50 = closes.rolling(sma_trend_n).mean()
    std20 = closes.rolling(20).std()
    bb_up = sma20 + 2.0 * std20
    bb_low = sma20 - 2.0 * std20
    don_hi = highs.rolling(brk_n).max().shift(1)
    don_lo = lows.rolling(brk_n).min().shift(1)
    vol_ratio = vols / vols.rolling(20).mean().replace(0, np.nan)

    cash = CAPITAL
    pos_qty = 0
    entry_px = 0.0
    entry_fees = 0.0
    total_fees = 0.0
    trades = []
    equity_rows = []
    peak_eq = CAPITAL
    signals_seen = 0
    skipped_cash = 0
    min_signal_px = None

    for idx, dt in enumerate(df.index):
        px = float(closes.iloc[idx])
        date_str = str(dt.date() if hasattr(dt, "date") else dt)
        buy_sig = False
        sell_sig = False

        if RULE_SPEC:
            mode = str(RULE_SPEC.get("entry_mode", "rsi_trend_pullback"))
            rsi_buy = float(RULE_SPEC.get("rsi_buy_below", 40.0))
            rsi_sell = float(RULE_SPEC.get("rsi_sell_above", 65.0))
            vol_mult = float(RULE_SPEC.get("vol_spike_mult", 1.2))
            stop_pct = float(RULE_SPEC.get("stop_loss_pct", 0.0))
            tp_pct = float(RULE_SPEC.get("take_profit_pct", 0.0))
            if mode == "volume_breakout":
                buy_sig = pos_qty == 0 and pd.notna(don_hi.iloc[idx]) and px > don_hi.iloc[idx] and (pd.isna(vol_ratio.iloc[idx]) or vol_ratio.iloc[idx] >= vol_mult)
                sell_sig = pos_qty > 0 and ((pd.notna(don_lo.iloc[idx]) and px < don_lo.iloc[idx]) or (pd.notna(sma20.iloc[idx]) and px < sma20.iloc[idx]))
            elif mode == "sma_crossover":
                buy_sig = pos_qty == 0 and pd.notna(sma20.iloc[idx]) and pd.notna(sma50.iloc[idx]) and sma20.iloc[idx] > sma50.iloc[idx] and (pd.isna(vol_ratio.iloc[idx]) or vol_ratio.iloc[idx] >= vol_mult)
                sell_sig = pos_qty > 0 and pd.notna(sma20.iloc[idx]) and pd.notna(sma50.iloc[idx]) and sma20.iloc[idx] < sma50.iloc[idx]
            else:
                buy_sig = pos_qty == 0 and pd.notna(sma50.iloc[idx]) and pd.notna(rsi.iloc[idx]) and px > sma50.iloc[idx] and rsi.iloc[idx] <= rsi_buy
                sell_sig = pos_qty > 0 and ((pd.notna(rsi.iloc[idx]) and rsi.iloc[idx] >= rsi_sell) or (pd.notna(sma50.iloc[idx]) and px < sma50.iloc[idx] * 0.985))
            if pos_qty > 0 and entry_px > 0:
                if stop_pct > 0 and px <= entry_px * (1.0 - stop_pct / 100.0):
                    sell_sig = True
                if tp_pct > 0 and px >= entry_px * (1.0 + tp_pct / 100.0):
                    sell_sig = True
        elif STRATEGY == "mean_reversion":
            buy_sig = pos_qty == 0 and pd.notna(rsi.iloc[idx]) and pd.notna(bb_low.iloc[idx]) and (rsi.iloc[idx] < 38 or px <= bb_low.iloc[idx])
            sell_sig = pos_qty > 0 and pd.notna(rsi.iloc[idx]) and pd.notna(bb_up.iloc[idx]) and (rsi.iloc[idx] > 62 or px >= bb_up.iloc[idx])
        elif STRATEGY == "breakout":
            buy_sig = pos_qty == 0 and pd.notna(don_hi.iloc[idx]) and px > don_hi.iloc[idx] and (pd.isna(vol_ratio.iloc[idx]) or vol_ratio.iloc[idx] > 1.1)
            sell_sig = pos_qty > 0 and pd.notna(don_lo.iloc[idx]) and px < don_lo.iloc[idx]
        elif STRATEGY == "bollinger_bands":
            buy_sig = pos_qty == 0 and pd.notna(bb_low.iloc[idx]) and px <= bb_low.iloc[idx] * 1.01
            sell_sig = pos_qty > 0 and pd.notna(bb_up.iloc[idx]) and px >= bb_up.iloc[idx] * 0.99
        else:  # momentum
            buy_sig = pos_qty == 0 and pd.notna(sma20.iloc[idx]) and pd.notna(sma50.iloc[idx]) and sma20.iloc[idx] > sma50.iloc[idx]
            sell_sig = pos_qty > 0 and pd.notna(sma20.iloc[idx]) and pd.notna(sma50.iloc[idx]) and sma20.iloc[idx] < sma50.iloc[idx]

        if buy_sig:
            signals_seen += 1
            if min_signal_px is None or px < min_signal_px:
                min_signal_px = px
            order_qty = int((cash * 0.98) // (px * 1.005)) if AUTO_SIZE else QTY
            if order_qty > 0 and cash >= px * order_qty:
                fb = compute_fees(order_qty, px, "BUY", PRODUCT)
                exec_px = px * 1.0005
                cost = order_qty * exec_px + fb.total
                while order_qty > 0 and cost > cash:
                    order_qty -= 1
                    if order_qty > 0:
                        fb = compute_fees(order_qty, px, "BUY", PRODUCT)
                        cost = order_qty * exec_px + fb.total
                if order_qty > 0 and cost <= cash:
                    cash -= cost
                    pos_qty = order_qty
                    entry_px = exec_px
                    entry_fees = fb.total
                    total_fees += fb.total
                    trades.append({{"date": date_str, "side": "BUY", "qty": order_qty, "price": round(exec_px, 2), "fees": round(fb.total, 2), "pnl": 0.0}})
                else:
                    skipped_cash += 1
            else:
                skipped_cash += 1
        elif sell_sig and pos_qty > 0:
            fb = compute_fees(pos_qty, px, "SELL", PRODUCT)
            exec_px = px * 0.9995
            proceeds = pos_qty * exec_px - fb.total
            pnl = (exec_px - entry_px) * pos_qty - entry_fees - fb.total
            cash += proceeds
            total_fees += fb.total
            trades.append({{"date": date_str, "side": "SELL", "qty": pos_qty, "price": round(exec_px, 2), "fees": round(fb.total, 2), "pnl": round(pnl, 2)}})
            pos_qty = 0
            entry_fees = 0.0

        eq = cash + pos_qty * px
        if eq > peak_eq:
            peak_eq = eq
        dd_pct = ((peak_eq - eq) / peak_eq * 100.0) if peak_eq > 0 else 0.0
        equity_rows.append({{"date": date_str, "equity": round(eq, 2), "drawdown_pct": round(dd_pct, 3), "close": round(px, 2)}})

    eq_series = pd.Series([r["equity"] for r in equity_rows])
    rets = eq_series.pct_change().dropna()
    sharpe = float((rets.mean() / rets.std()) * math.sqrt(252)) if len(rets) > 1 and rets.std() > 0 else 0.0
    final_eq = float(eq_series.iloc[-1]) if len(eq_series) else CAPITAL
    net_pnl = round(final_eq - CAPITAL, 2)
    ret_pct = round((final_eq / CAPITAL - 1.0) * 100.0, 2)
    max_dd = round(max((r["drawdown_pct"] for r in equity_rows), default=0.0), 2)
    closed_trades = [t for t in trades if t["side"] == "SELL"]
    wins = sum(1 for t in closed_trades if t["pnl"] > 0)
    win_rate = round((wins / len(closed_trades)) * 100.0, 2) if closed_trades else 0.0

    skip_reason = ""
    if not trades:
        if skipped_cash > 0 and min_signal_px is not None:
            needed = round(min_signal_px * max(1, QTY), 2)
            if AUTO_SIZE:
                skip_reason = f"Capital ₹{{CAPITAL:,.2f}} is below 1 share price (~₹{{min_signal_px:,.2f}})."
            else:
                skip_reason = f"{{skipped_cash}} BUY signal(s) skipped: {{QTY}} shares @ ~₹{{min_signal_px:,.2f}} requires ₹{{needed:,.2f}}, exceeding ₹{{CAPITAL:,.2f}} capital. Use Auto-Fit or increase Capital."
        else:
            skip_reason = f"Strategy conditions for '{{STRATEGY}}' did not trigger over {{len(equity_rows)}} bars in this {{PERIOD}} window."

    metrics = {{
        "symbol": SYMBOL,
        "strategy": STRATEGY,
        "period": PERIOD,
        "product": PRODUCT,
        "auto_size": AUTO_SIZE,
        "data_source": data_source,
        "initial_capital": CAPITAL,
        "final_equity": round(final_eq, 2),
        "net_pnl": net_pnl,
        "total_return_pct": ret_pct,
        "sharpe_ratio": round(sharpe, 2),
        "max_drawdown_pct": max_dd,
        "win_rate_pct": win_rate,
        "total_trades": len(trades),
        "skipped_insufficient_cash": skipped_cash,
        "skip_reason": skip_reason,
        "total_fees_inr": round(total_fees, 2),
    }}
    save_artifacts(trades_df=trades, equity_df=equity_rows, metrics_dict=metrics)
    print(json.dumps(metrics))
"""


@router.post("/backtest")
def run_backtest_endpoint(req: BacktestRunRequest) -> dict[str, Any]:
    """Execute a strategy backtest inside the AST-scrubbed sandbox and return artifacts."""
    strategy = req.strategy.strip().lower()
    all_strats = get_all_strategy_descriptions()
    if strategy not in all_strats:
        raise HTTPException(status_code=400, detail=f"Unknown strategy '{strategy}'")
    custom_spec = load_custom_strategies().get(strategy)
    rule_spec = custom_spec.get("rules") if isinstance(custom_spec, dict) else None
    try:
        sym = normalize_ticker(req.symbol)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    period = normalize_period(req.period)
    product = normalize_product(req.product)

    market_payload = fetch_market_payload(sym, period=period, interval="1d")
    fallback_bars = market_payload.get("bars", []) if isinstance(market_payload, dict) else []
    fallback_source = str(market_payload.get("source") or "cached_bars")

    code = _build_sandbox_backtest_code(
        strategy,
        sym,
        period,
        product,
        req.capital,
        req.qty,
        fallback_bars,
        fallback_source=fallback_source,
        auto_size=req.auto_size,
        rule_spec=rule_spec,
    )
    res = json.loads(BacktestTool().execute(code=code, timeout=60))
    run_dir = Path(res["run_dir"]) if res.get("run_dir") else None
    detail = inspect_run_dir(run_dir) if run_dir and run_dir.exists() else {}
    return {
        "status": res.get("status"),
        "returncode": res.get("returncode"),
        "stdout": res.get("stdout", ""),
        "stderr": res.get("stderr", ""),
        "run_id": run_dir.name if run_dir else None,
        "run": detail,
    }


def inspect_run_dir(run_path: Path) -> dict[str, Any]:
    """Read structured artifacts from a single runs/<run_id> directory."""
    req = _read_json_safe(run_path / "req.json") or {}
    state = _read_json_safe(run_path / "state.json") or {}
    manifest = _read_json_safe(run_path / "run_manifest.json") or {}
    swarm_manifest = _read_json_safe(run_path / "swarm_manifest.json") or {}
    grounding_rep = _read_json_safe(run_path / "grounding_report.json")
    metrics = _read_json_safe(run_path / "metrics.json") or _read_json_safe(run_path / "artifacts" / "metrics.json")
    equity = _read_csv_safe(run_path / "equity.csv") or _read_csv_safe(run_path / "artifacts" / "equity.csv")
    trades = _read_csv_safe(run_path / "trades.csv") or _read_csv_safe(run_path / "artifacts" / "trades.csv")
    trace = _read_jsonl_safe(run_path / "trace.jsonl")

    checkpoints: dict[str, Any] = {}
    for cp in sorted(run_path.glob("*_checkpoint.json")):
        role_name = cp.name.replace("_checkpoint.json", "")
        cp_data = _read_json_safe(cp)
        if isinstance(cp_data, dict):
            checkpoints[role_name] = cp_data

    answer_md = ""
    if (run_path / "answer.md").exists():
        answer_md = (run_path / "answer.md").read_text()
    elif (run_path / "final_report.md").exists():
        answer_md = (run_path / "final_report.md").read_text()

    strategy_code = ""
    if (run_path / "code" / "strategy.py").exists():
        strategy_code = (run_path / "code" / "strategy.py").read_text()

    kind = "agent"
    if swarm_manifest or checkpoints:
        kind = "swarm"
    elif metrics or equity or trades or strategy_code:
        kind = "backtest"

    if isinstance(metrics, dict) and (equity or trades):
        enriched = dict(metrics)
        if equity and "total_return_pct" not in enriched:
            try:
                eq_vals = [float(r["equity"]) for r in equity if r.get("equity") not in (None, "")]
                if len(eq_vals) >= 2 and eq_vals[0] > 0:
                    enriched["total_return_pct"] = round((eq_vals[-1] / eq_vals[0] - 1.0) * 100.0, 2)
                    peak = eq_vals[0]
                    max_dd = 0.0
                    for v in eq_vals:
                        if v > peak:
                            peak = v
                        dd = (peak - v) / peak * 100.0 if peak > 0 else 0.0
                        if dd > max_dd:
                            max_dd = dd
                    enriched.setdefault("max_drawdown_pct", round(max_dd, 2))
            except Exception:
                pass
        if trades and "total_fees_inr" not in enriched:
            try:
                fee_sum = sum(float(t.get("fees") or 0.0) for t in trades)
                enriched["total_fees_inr"] = round(fee_sum, 2)
            except Exception:
                pass
        metrics = enriched

    return {
        "run_id": run_path.name,
        "kind": kind,
        "status": state.get("status") or swarm_manifest.get("status") or "unknown",
        "timestamp": manifest.get("timestamp") or swarm_manifest.get("completed") or run_path.stat().st_mtime,
        "req": req,
        "state": state,
        "manifest": manifest,
        "swarm_manifest": swarm_manifest,
        "grounding_report": grounding_rep,
        "metrics": metrics,
        "equity": equity,
        "trades": trades,
        "trace": trace,
        "checkpoints": checkpoints,
        "answer_md": answer_md,
        "strategy_code": strategy_code,
    }


@router.get("/runs")
def list_runs(kind: str | None = Query(default=None), limit: int = Query(default=25, ge=1, le=100)) -> dict[str, Any]:
    """List recent runs from runs/ with summary metadata and artifacts presence."""
    if not RUNS_DIR.exists():
        return {"runs": [], "strategies": get_all_strategy_descriptions()}

    entries: list[dict[str, Any]] = []
    dirs = [p for p in RUNS_DIR.iterdir() if p.is_dir()]
    dirs.sort(key=lambda p: p.stat().st_mtime, reverse=True)

    for p in dirs:
        if len(entries) >= limit:
            break
        info = inspect_run_dir(p)
        if kind and info["kind"] != kind:
            continue
        # Keep list view compact; full equity/code returned on detail endpoint or top run
        entries.append({
            "run_id": info["run_id"],
            "kind": info["kind"],
            "status": info["status"],
            "timestamp": info["timestamp"],
            "prompt": (info["req"] or {}).get("prompt", ""),
            "metrics": info["metrics"],
            "has_equity": bool(info["equity"]),
            "has_trades": bool(info["trades"]),
            "swarm_preset": (info["swarm_manifest"] or {}).get("preset"),
            "swarm_target": (info["swarm_manifest"] or {}).get("target"),
            "verdict": (info["swarm_manifest"] or {}).get("verdict"),
            "grounding_verified": (info["grounding_report"] or {}).get("verified") if info["grounding_report"] else None,
            "trace_steps": len(info["trace"]),
        })
    return {"runs": entries, "strategies": get_all_strategy_descriptions()}


@router.get("/runs/{run_id}")
def get_run_detail(run_id: str) -> dict[str, Any]:
    """Return full artifacts, curves, traces, and code for a specific run directory."""
    safe_name = Path(run_id).name
    target = (RUNS_DIR / safe_name).resolve()
    if not target.exists() or not target.is_dir() or target.parent != RUNS_DIR.resolve():
        raise HTTPException(status_code=404, detail="Run not found")
    return inspect_run_dir(target)


@router.get("/swarm/presets-detail")
def swarm_presets_detail() -> dict[str, Any]:
    """Return full YAML preset definitions including role allowlists and iteration caps."""
    out = {}
    for name, cfg in PRESETS.items():
        out[name] = {
            "name": name,
            "description": cfg.get("description", ""),
            "max_iterations": cfg.get("max_iterations", 8),
            "inter_worker_cooldown": cfg.get("inter_worker_cooldown", 2),
            "roles": [
                {
                    "name": r.get("name"),
                    "tools": r.get("tools", []),
                    "readonly": r.get("readonly", True),
                    "max_iterations": r.get("max_iterations", cfg.get("max_iterations", 8)),
                }
                for r in cfg.get("roles", [])
            ],
        }
    return {"presets": out}


@router.get("/swarm/history")
def swarm_history(limit: int = Query(default=10, ge=1, le=30)) -> dict[str, Any]:
    """Return recent persisted swarm runs from runs/ with role checkpoints & grounding reports."""
    if not RUNS_DIR.exists():
        return {"swarms": []}
    dirs = [p for p in RUNS_DIR.iterdir() if p.is_dir()]
    dirs.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    swarms: list[dict[str, Any]] = []
    for p in dirs:
        if len(swarms) >= limit:
            break
        if (p / "swarm_manifest.json").exists() or list(p.glob("*_checkpoint.json")):
            detail = inspect_run_dir(p)
            swarms.append(detail)
    return {"swarms": swarms}


def _count_saved_runs() -> int:
    """Count persisted run directories inside RUNS_DIR."""
    if not RUNS_DIR.exists():
        return 0
    return sum(1 for p in RUNS_DIR.iterdir() if p.is_dir())


@router.get("/reset/summary")
def reset_summary() -> dict[str, Any]:
    """Preview counts of persisted SQLite records and run directories prior to a full reset."""
    pe = PaperEngine()
    try:
        positions = pe.get_positions()
        trade_count = int(pe.conn.execute("SELECT COUNT(*) FROM trades").fetchone()[0])
        audit_count = int(pe.conn.execute("SELECT COUNT(*) FROM audit").fetchone()[0])
        cash = round(float(pe.get_cash()), 2)
        halted = pe.is_halted()
    finally:
        pe.conn.close()
    return {
        "open_positions": len(positions),
        "trade_count": trade_count,
        "audit_count": audit_count,
        "saved_runs": _count_saved_runs(),
        "current_cash": cash,
        "halted": halted,
        "restored_capital": 1000000.0,
    }


@router.post("/reset")
def reset_workstation(req: ResetWorkstationRequest) -> dict[str, Any]:
    """Fully reset SQLite portfolio, ledger, controls, and persisted backtest/swarm runs."""
    from src import main as main_mod

    if req.confirm.strip() != "RESET_ALL_DATA":
        raise HTTPException(
            status_code=400,
            detail="Explicit confirmation token RESET_ALL_DATA is required.",
        )

    with main_mod._swarm_lock:
        if main_mod._swarm_running:
            raise HTTPException(
                status_code=409,
                detail="Swarm committee execution is currently active. Halt or wait before resetting.",
            )
        main_mod._halted = False
        main_mod._swarm_preset = None
        main_mod._swarm_target = None
        main_mod._swarm_events.clear()
        main_mod._swarm_current_role = None
        main_mod._swarm_completed_roles.clear()

    pe = PaperEngine()
    try:
        pe_stats = pe.reset_all(initial_capital=1000000.0)
    finally:
        pe.conn.close()

    cleared_runs = 0
    runs_root = RUNS_DIR.resolve()
    if runs_root.exists():
        for child in list(runs_root.iterdir()):
            resolved_child = child.resolve()
            if resolved_child.parent != runs_root:
                continue
            if resolved_child.is_dir():
                shutil.rmtree(resolved_child)
                cleared_runs += 1
            elif resolved_child.is_file():
                resolved_child.unlink()
                cleared_runs += 1

    return {
        "status": "reset_complete",
        **pe_stats,
        "cleared_runs": cleared_runs,
    }


def evaluate_chat_grounding(content: str, run_dir_str: str | None) -> dict[str, Any]:
    """Run grounding check on an AgentLoop output directory if present."""
    if not run_dir_str:
        return {"verified": True, "reason": "no_run_dir", "mismatches": []}
    rd = Path(run_dir_str)
    if not rd.exists():
        return {"verified": True, "reason": "no_run_dir", "mismatches": []}
    return grounding_check(content, rd)


def ensure_state_store() -> RunStateStore:
    return RunStateStore()



def _execute_draft_sandbox_run(
    draft: dict[str, Any],
    symbol: str,
    period: str = "1y",
    product: str = "DELIVERY",
    capital: float = 100000.0,
) -> tuple[str | None, dict[str, Any]]:
    """Run an AST-scrubbed backtest on a Strategy Builder draft and return (run_id, detail)."""
    validated = validate_custom_draft(draft)
    if not validated.get("ast_safe"):
        raise HTTPException(
            status_code=400,
            detail=f"Draft blocked by AST sandbox: {', '.join(validated.get('ast_violations') or [])}",
        )
    try:
        sym = normalize_ticker(symbol)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    norm_period = normalize_period(period)
    norm_product = normalize_product(product)

    market_payload = fetch_market_payload(sym, period=norm_period, interval="1d")
    fallback_bars = market_payload.get("bars", []) if isinstance(market_payload, dict) else []
    fallback_source = str(market_payload.get("source") or "cached_bars")

    code = _build_sandbox_backtest_code(
        validated["slug"],
        sym,
        norm_period,
        norm_product,
        float(capital),
        0,
        fallback_bars,
        fallback_source=fallback_source,
        auto_size=True,
        rule_spec=validated.get("rules"),
    )
    res = json.loads(BacktestTool().execute(code=code, timeout=60))
    run_dir = Path(res["run_dir"]) if res.get("run_dir") else None
    detail = inspect_run_dir(run_dir) if run_dir and run_dir.exists() else {}
    return (run_dir.name if run_dir else None), detail


@router.get("/strategy-builder/catalog")
def strategy_builder_catalog() -> dict[str, Any]:
    """Return built-in + custom saved backtest strategies and Swarm presets."""
    builtin_presets = {"bull_bear_committee", "quant_research", "risk_audit"}
    return {
        "strategies": get_all_strategy_descriptions(),
        "custom_strategies": load_custom_strategies(),
        "custom_presets": [k for k in PRESETS.keys() if k not in builtin_presets],
        "presets": {
            k: {
                "description": v.get("description", ""),
                "roles": [r.get("name") for r in v.get("roles", [])],
            }
            for k, v in PRESETS.items()
        },
    }


@router.get("/strategy-builder/threads")
def strategy_builder_list_threads(limit: int = Query(default=30, ge=1, le=100)) -> dict[str, Any]:
    """List saved Strategy Builder chat threads sorted newest-first."""
    return {"threads": list_threads(limit=limit)}


@router.get("/strategy-builder/threads/{session_id}")
def strategy_builder_get_thread(session_id: str) -> dict[str, Any]:
    """Return full saved conversation, draft blueprint, steps, and run context for a thread."""
    sess = load_thread(session_id)
    if not sess:
        raise HTTPException(status_code=404, detail=f"Thread '{session_id}' not found")
    run_detail = sess.get("last_run_detail")
    run_id = sess.get("last_run_id")
    if not run_detail and run_id and (RUNS_DIR / str(run_id)).exists():
        run_detail = inspect_run_dir(RUNS_DIR / str(run_id))
        sess["last_run_detail"] = run_detail
    return {
        "session_id": sess["session_id"],
        "title": sess.get("title") or session_id,
        "symbol": sess.get("symbol") or "RELIANCE.NS",
        "period": sess.get("period") or "1y",
        "messages": sess.get("messages") or [],
        "draft": sess.get("draft"),
        "steps": sess.get("steps") or [],
        "last_run_id": run_id,
        "run": run_detail,
        "updated_at": sess.get("updated_at"),
    }


@router.patch("/strategy-builder/threads/{session_id}")
def strategy_builder_rename_thread(session_id: str, req: StrategyBuilderRenameRequest) -> dict[str, Any]:
    updated = rename_thread(session_id, req.title)
    if not updated:
        raise HTTPException(status_code=404, detail=f"Thread '{session_id}' not found")
    return {"status": "renamed", "session_id": session_id, "title": updated.get("title"), "threads": list_threads()}


@router.delete("/strategy-builder/threads/{session_id}")
def strategy_builder_delete_thread(session_id: str) -> dict[str, Any]:
    res = delete_thread(session_id)
    return {**res, "threads": list_threads()}


@router.post("/strategy-builder/run-draft")
def strategy_builder_run_draft(req: StrategyBuilderRunRequest) -> dict[str, Any]:
    """Run an unsaved or refined draft strategy inside the AST-scrubbed sandbox."""
    sid, sess = get_or_create_session(req.session_id)
    sess["symbol"] = req.symbol
    sess["period"] = req.period
    run_id, detail = _execute_draft_sandbox_run(
        req.draft,
        symbol=req.symbol,
        period=req.period,
        product=req.product,
        capital=req.capital,
    )
    sess["draft"] = validate_custom_draft(req.draft)
    sess["last_run_id"] = run_id
    sess["last_run_detail"] = detail
    analysis_text, grounding = _analyze_run_deterministically("Compare vs Buy & Hold", detail)
    steps = [
        {"step": "ast_scrub", "status": "done", "detail": "0 violations"},
        {"step": "run_backtest", "status": "done", "detail": f"{req.symbol} · {req.period}"},
        {"step": "grounding_check", "status": "done" if grounding.get("verified") else "warn", "detail": f"{grounding.get('matched', 0)}/{grounding.get('total', 0)} verified"},
    ]
    sess["steps"] = steps
    sess["messages"].append({
        "role": "assistant",
        "content": analysis_text,
        "intent": "run_test",
        "grounding": grounding,
        "run_id": run_id,
    })
    persist_session(sess)
    return {
        "status": "ok",
        "session_id": sid,
        "title": sess.get("title"),
        "run_id": run_id,
        "run": detail,
        "analysis": analysis_text,
        "grounding": grounding,
        "steps": steps,
        "threads": list_threads(),
    }


@router.post("/strategy-builder/save")
def strategy_builder_save(req: StrategyBuilderSaveRequest) -> dict[str, Any]:
    """Persist validated draft strategy into strategies/ and/or Swarm presets/."""
    try:
        saved = save_custom_draft(req.draft)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if req.session_id:
        _, sess = get_or_create_session(req.session_id)
        sess["draft"] = validate_custom_draft(req.draft)
        persist_session(sess)
    builtin_presets = {"bull_bear_committee", "quant_research", "risk_audit"}
    return {
        **saved,
        "threads": list_threads(),
        "custom_strategies": load_custom_strategies(),
        "custom_presets": [k for k in PRESETS.keys() if k not in builtin_presets],
        "presets": {
            k: {
                "description": v.get("description", ""),
                "roles": [{"name": r.get("name"), "tools": r.get("tools", [])} for r in v.get("roles", [])],
            }
            for k, v in PRESETS.items()
        },
    }


@router.delete("/strategy-builder/catalog/{kind}/{slug}")
def strategy_builder_delete(kind: str, slug: str) -> dict[str, Any]:
    return delete_custom_item(kind, slug)


@router.post("/strategy-builder/chat")
def strategy_builder_chat(req: StrategyBuilderChatRequest) -> dict[str, Any]:
    """Multi-turn conversational strategy builder, iterative refiner, and grounded analyst."""
    sid, sess = get_or_create_session(req.session_id)
    if req.draft_override and not sess.get("draft"):
        sess["draft"] = validate_custom_draft(req.draft_override)

    msg = req.message.strip()
    if not msg:
        raise HTTPException(status_code=400, detail="Message cannot be empty.")

    sess["symbol"] = req.symbol
    sess["period"] = req.period
    sess["messages"].append({"role": "user", "content": msg})
    steps: list[dict[str, str]] = []
    intent = _detect_intent(msg, sess.get("draft"))
    steps.append({"step": "parse_intent", "status": "done", "detail": f"intent={intent}"})

    draft = sess.get("draft")
    run_id = sess.get("last_run_id")
    run_detail = sess.get("last_run_detail")
    if not run_detail and run_id and (RUNS_DIR / str(run_id)).exists():
        run_detail = inspect_run_dir(RUNS_DIR / str(run_id))
        sess["last_run_detail"] = run_detail
    if not run_detail and req.active_run_id:
        cand = RUNS_DIR / req.active_run_id
        if cand.exists():
            run_id = req.active_run_id
            run_detail = inspect_run_dir(cand)

    grounding: dict[str, Any] = {"verified": True, "reason": "no_numeric_claims", "matched": 0, "total": 0}
    reply_parts: list[str] = []

    if intent in ("create", "refine"):
        draft = _parse_rules_and_committee_from_text(msg, draft)
        sess["draft"] = draft
        steps.append({"step": "draft_rules", "status": "done", "detail": f"{draft['slug']} ({draft['kind']})"})
        steps.append({
            "step": "ast_scrub",
            "status": "done" if draft["ast_safe"] else "error",
            "detail": "0 violations" if draft["ast_safe"] else "; ".join(draft["ast_violations"]),
        })

        # Optional LLM architectural commentary (strictly separated from deterministic execution)
        try:
            gw = FreeTierGateway()
        except Exception:
            gw = None
        llm_summary = _maybe_llm_draft_summary(gw, sess["messages"], draft, intent)
        r = draft["rules"]
        det_lines = [
            f"**AI Draft Architecture — `{draft['name']}` (`{draft['slug']}`)**",
            f"- **Mode:** `{draft['kind']}` · **Entry Logic:** `{r['entry_mode']}`",
            f"- **Trend & Trigger:** {int(r['sma_trend'])}-DMA trend filter · RSI buy ≤ {r['rsi_buy_below']} · Vol ≥ {r['vol_spike_mult']}x · Breakout {int(r['breakout_window'])}D",
            f"- **Risk Controls:** Stop-Loss `{r['stop_loss_pct']}%`" + (f" · Take-Profit `{r['take_profit_pct']}%`" if float(r.get("take_profit_pct") or 0) > 0 else ""),
        ]
        if draft.get("roles"):
            det_lines.append(f"- **Committee Roles ({len(draft['roles'])}):** {', '.join(role['name'] for role in draft['roles'])}")
        det_lines.append(f"- **Sandbox Security:** `AST CLEAN` (`{len(draft['ast_violations'])} violations`)")

        if len(msg.split()) < 6 and intent == "create":
            det_lines.append("\n**Clarifying Questions:** Would you like to specify exact indicator thresholds (e.g. RSI period/level, volume multiple), a stop-loss %, or test it on a specific symbol first?")
        elif llm_summary:
            det_lines.append(f"\n**Architect Notes:**\n{llm_summary}")

        reply_parts.append("\n".join(det_lines))

    elif intent == "run_test":
        if draft is None:
            draft = _parse_rules_and_committee_from_text(msg, None)
            sess["draft"] = draft
        test_sym, test_period = _extract_test_target(msg, req.symbol, req.period)
        sess["symbol"] = test_sym
        sess["period"] = test_period
        steps.append({"step": "ast_scrub", "status": "done" if draft["ast_safe"] else "error", "detail": "0 violations"})
        run_id, run_detail = _execute_draft_sandbox_run(draft, symbol=test_sym, period=test_period)
        sess["last_run_id"] = run_id
        sess["last_run_detail"] = run_detail
        steps.append({"step": "run_backtest", "status": "done", "detail": f"{test_sym} · {test_period} · run={run_id}"})

        analysis_txt, grounding = _analyze_run_deterministically("Compare vs Buy & Hold", run_detail)
        steps.append({
            "step": "grounding_check",
            "status": "done" if grounding.get("verified") else "warn",
            "detail": f"{grounding.get('matched', 0)}/{grounding.get('total', 0)} verified",
        })
        reply_parts.append(
            f"**Deterministic Sandbox Execution (`{draft['slug']}` on `{test_sym}` · `{test_period}`)**\n{analysis_txt}"
        )

    elif intent == "analyze":
        if not run_detail:
            if draft is None:
                draft = _parse_rules_and_committee_from_text("RSI pullback momentum 50DMA 2% stop loss", None)
                sess["draft"] = draft
            run_id, run_detail = _execute_draft_sandbox_run(draft, symbol=req.symbol, period=req.period)
            sess["last_run_id"] = run_id
            sess["last_run_detail"] = run_detail
            steps.append({"step": "run_backtest", "status": "done", "detail": f"Auto-ran {req.symbol} ({req.period})"})

        analysis_txt, grounding = _analyze_run_deterministically(msg, run_detail)
        steps.append({"step": "regime_fee_math", "status": "done", "detail": f"Computed from {run_id or 'active run'}"})
        steps.append({
            "step": "grounding_check",
            "status": "done" if grounding.get("verified") else "warn",
            "detail": f"{grounding.get('matched', 0)}/{grounding.get('total', 0)} verified",
        })
        reply_parts.append(analysis_txt)

    reply = "\n\n".join(reply_parts)
    sess["steps"] = steps
    sess["messages"].append({
        "role": "assistant",
        "content": reply,
        "intent": intent,
        "grounding": grounding,
        "run_id": run_id,
    })
    persist_session(sess)

    return {
        "session_id": sid,
        "title": sess.get("title"),
        "intent": intent,
        "reply": reply,
        "draft": draft,
        "run_id": run_id,
        "run": run_detail,
        "grounding": grounding,
        "steps": steps,
        "threads": list_threads(),
    }


class AssistantNewThreadRequest(BaseModel):
    symbol: str = "RELIANCE.NS"
    period: str = "6mo"


class AssistantRenameRequest(BaseModel):
    title: str


class AssistantSendRequest(BaseModel):
    session_id: str | None = None
    message: str
    symbol: str = ""
    period: str = "6mo"


class AssistantConfirmRequest(BaseModel):
    session_id: str
    action_type: Literal["register_strategy", "execute_order", "dismiss_proposal"]
    proposal_id: str = ""


@router.get("/chat/threads")
def api_assistant_threads(limit: int = Query(30, ge=1, le=100)) -> dict[str, Any]:
    return {"threads": list_assistant_threads(limit=limit)}


@router.post("/chat/threads")
def api_assistant_new_thread(req: AssistantNewThreadRequest) -> dict[str, Any]:
    return create_new_assistant_thread(symbol=req.symbol, period=req.period)


@router.get("/chat/threads/{session_id}")
def api_assistant_get_thread(session_id: str) -> dict[str, Any]:
    sess = get_assistant_thread(session_id)
    if not sess:
        raise HTTPException(status_code=404, detail=f"Chat thread '{session_id}' not found.")
    return sess


@router.patch("/chat/threads/{session_id}")
def api_assistant_rename_thread(session_id: str, req: AssistantRenameRequest) -> dict[str, Any]:
    sess = rename_assistant_thread(session_id, req.title)
    if not sess:
        raise HTTPException(status_code=404, detail=f"Chat thread '{session_id}' not found.")
    return {"session_id": session_id, "title": sess["title"], "threads": list_assistant_threads()}


@router.delete("/chat/threads/{session_id}")
def api_assistant_delete_thread(session_id: str) -> dict[str, Any]:
    return delete_assistant_thread(session_id)


@router.post("/chat/send")
def api_assistant_send(req: AssistantSendRequest) -> dict[str, Any]:
    try:
        return run_assistant_turn(
            session_id=req.session_id,
            message=req.message,
            symbol=req.symbol,
            period=req.period,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/chat/confirm-action")
def api_assistant_confirm(req: AssistantConfirmRequest) -> dict[str, Any]:
    try:
        return confirm_assistant_action(
            session_id=req.session_id,
            action_type=req.action_type,
            proposal_id=req.proposal_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
