"""Deterministic AST-sandboxed backtest script generator and draft runner."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from src.tools.backtest import BacktestTool
from src.tools.market import normalize_period
from src.trading.indian_fees import normalize_product
from src.trading.strategy_builder import validate_custom_draft
from src.trading.ticker import normalize as normalize_ticker
from src.workstation.market_service import fetch_market_payload
from src.workstation.utils import _ws_override, inspect_run_dir

_PRESET_STRATEGIES = {
    "mean_reversion": "Mean Reversion (RSI 14 + Bollinger Bands 20)",
    "momentum": "Momentum (SMA 20/50 Crossover + Volume Confirmation)",
    "breakout": "Donchian Breakout (20-Bar High/Low + Volume Surge)",
    "bollinger_bands": "Bollinger Volatility Reversion (BandWidth + RSI)",
}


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
    snapshot = dict(bars=compact_bars, strategy=strategy, symbol=sym, period=period,
                    product=product, capital=capital, qty=qty, auto_size=auto_size or qty <= 0,
                    rule_spec=rule_spec, data_source=fallback_source)
    return f"""
import json
from src.trading.simulation import simulate

inputs = json.loads({json.dumps(snapshot, allow_nan=False)!r})
trades, equity, metrics = simulate(**inputs)
save_artifacts(trades_df=trades, equity_df=equity, metrics_dict=metrics)
print(json.dumps(metrics))
"""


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

    fetch_fn = _ws_override("fetch_market_payload", fetch_market_payload)
    market_payload = fetch_fn(sym, period=norm_period, interval="1d")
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
