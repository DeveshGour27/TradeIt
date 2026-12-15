"""Market data, symbol search, watchlist & live AI signal endpoints."""
from __future__ import annotations

import json
from typing import Any, Literal

from fastapi import APIRouter, Query

from src.tools.market import normalize_period
from src.tools.stock_fundamentals import StockFundamentalsTool
from src.trading.symbols import search_symbols
from src.workstation.market_service import _run_live_signal, fetch_market_payload
from src.workstation.schemas import LiveSignalRequest
from src.workstation.utils import _ws_override

router = APIRouter()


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
    fetch_fn = _ws_override("fetch_market_payload", fetch_market_payload)
    tickers = ["RELIANCE.NS", "TCS.NS", "INFY.NS", "HDFCBANK.NS", "TATASTEEL.NS"]
    items = []
    for sym in tickers:
        data = fetch_fn(sym, period="1mo", interval="1d", refresh=refresh)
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
    fetch_fn = _ws_override("fetch_market_payload", fetch_market_payload)
    resolved_interval = interval if interval is not None else ("5m" if normalize_period(period) == "1d" else "1d")
    payload = fetch_fn(symbol=symbol, period=period, interval=resolved_interval, refresh=refresh)
    if include_fundamentals:
        try:
            fraw = StockFundamentalsTool().execute(symbol=payload["symbol"], section="info")
            payload["fundamentals"] = json.loads(fraw)
        except Exception as exc:
            payload["fundamentals"] = {"error": str(exc)}
    return payload


@router.post("/live-signal")
def post_live_signal(req: LiveSignalRequest) -> dict[str, Any]:
    """Evaluate live AI-agent BUY/SELL/HOLD signal on current market data."""
    run_fn = _ws_override("_run_live_signal", _run_live_signal)
    return run_fn(symbol=req.symbol, period=req.period, interval=req.interval, refresh=req.refresh)


@router.get("/evaluation")
def evaluation(horizon: Literal["1", "7", "30"] = "7", demo: bool = False):
    from src.workstation.evaluation import dashboard
    return dashboard(int(horizon), demo)


@router.post("/evaluation/refresh")
def refresh_evaluation(horizon: Literal["1", "7", "30"] = "7"):
    from src.workstation.evaluation import dashboard
    return dashboard(int(horizon), refresh=True)


@router.get("/evaluation/benchmark")
def benchmark():
    from src.workstation.evaluation import evidence_benchmark
    return evidence_benchmark()
