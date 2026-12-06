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
    ema_n = int((RULE_SPEC or {{}}).get("ema_period", 20))
    atr_n = int((RULE_SPEC or {{}}).get("atr_period", 14))
    atr_mult = float((RULE_SPEC or {{}}).get("atr_mult", 1.5))
    brk_n = int((RULE_SPEC or {{}}).get("breakout_window", 20))
    rsi_n = int((RULE_SPEC or {{}}).get("rsi_period", 14))

    delta = closes.diff()
    gain = delta.where(delta > 0, 0.0).rolling(rsi_n).mean()
    loss = (-delta.where(delta < 0, 0.0)).rolling(rsi_n).mean()
    rs = gain / loss.replace(0, np.nan)
    rsi = 100.0 - (100.0 / (1.0 + rs))
    sma20 = closes.rolling(sma_fast_n).mean()
    sma50 = closes.rolling(sma_trend_n).mean()
    ema = closes.ewm(span=ema_n, adjust=False).mean()
    prev_c = closes.shift(1)
    tr = pd.concat([(highs - lows), (highs - prev_c).abs(), (lows - prev_c).abs()], axis=1).max(axis=1)
    atr = tr.rolling(atr_n).mean()
    kc_up = ema + atr_mult * atr
    kc_low = ema - atr_mult * atr
    std20 = closes.rolling(20).std()
    bb_up = sma20 + 2.0 * std20
    bb_low = sma20 - 2.0 * std20
    don_hi = highs.rolling(brk_n).max().shift(1)
    don_lo = lows.rolling(brk_n).min().shift(1)
    vol_ratio = vols / vols.rolling(20).mean().replace(0, np.nan)

    def _cmp_val(val, op, thr):
        if op == "gt":
            return val > thr
        if op == "ge":
            return val >= thr
        if op == "lt":
            return val < thr
        return val <= thr

    cash = CAPITAL
    pos_qty = 0
    entry_px = 0.0
    entry_atr = 0.0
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
            trend_type = str(RULE_SPEC.get("trend_type", "sma"))
            rsi_buy_op = str(RULE_SPEC.get("rsi_buy_op", "le"))
            rsi_buy = float(RULE_SPEC.get("rsi_buy_above", 55.0) if rsi_buy_op in ("gt", "ge") else RULE_SPEC.get("rsi_buy_below", 40.0))
            rsi_sell_op = str(RULE_SPEC.get("rsi_sell_op", "ge"))
            rsi_sell = float(RULE_SPEC.get("rsi_sell_below", 45.0) if rsi_sell_op in ("lt", "le") else RULE_SPEC.get("rsi_sell_above", 65.0))
            exit_below_ema = bool(RULE_SPEC.get("exit_below_ema", mode == "keltner_breakout"))
            vol_mult = float(RULE_SPEC.get("vol_spike_mult", 1.2))
            stop_type = str(RULE_SPEC.get("stop_type", "pct"))
            stop_pct = float(RULE_SPEC.get("stop_loss_pct", 0.0))
            stop_atr_mult = float(RULE_SPEC.get("stop_atr_mult", 2.0))
            tp_pct = float(RULE_SPEC.get("take_profit_pct", 0.0))
            if mode == "keltner_breakout":
                buy_sig = (
                    pos_qty == 0
                    and pd.notna(kc_up.iloc[idx])
                    and pd.notna(rsi.iloc[idx])
                    and px > kc_up.iloc[idx]
                    and _cmp_val(rsi.iloc[idx], rsi_buy_op, rsi_buy)
                    and (pd.isna(vol_ratio.iloc[idx]) or vol_ratio.iloc[idx] >= vol_mult)
                )
                sell_sig = pos_qty > 0 and (
                    (exit_below_ema and pd.notna(ema.iloc[idx]) and px < ema.iloc[idx])
                    or (pd.notna(rsi.iloc[idx]) and _cmp_val(rsi.iloc[idx], rsi_sell_op, rsi_sell))
                )
            elif mode == "volume_breakout":
                buy_sig = pos_qty == 0 and pd.notna(don_hi.iloc[idx]) and px > don_hi.iloc[idx] and (pd.isna(vol_ratio.iloc[idx]) or vol_ratio.iloc[idx] >= vol_mult)
                sell_sig = pos_qty > 0 and ((pd.notna(don_lo.iloc[idx]) and px < don_lo.iloc[idx]) or (pd.notna(sma20.iloc[idx]) and px < sma20.iloc[idx]))
            elif mode == "sma_crossover":
                buy_sig = pos_qty == 0 and pd.notna(sma20.iloc[idx]) and pd.notna(sma50.iloc[idx]) and sma20.iloc[idx] > sma50.iloc[idx] and (pd.isna(vol_ratio.iloc[idx]) or vol_ratio.iloc[idx] >= vol_mult)
                sell_sig = pos_qty > 0 and pd.notna(sma20.iloc[idx]) and pd.notna(sma50.iloc[idx]) and sma20.iloc[idx] < sma50.iloc[idx]
            else:
                trend_s = ema if trend_type == "ema" else sma50
                buy_sig = (
                    pos_qty == 0
                    and pd.notna(trend_s.iloc[idx])
                    and pd.notna(rsi.iloc[idx])
                    and px > trend_s.iloc[idx]
                    and _cmp_val(rsi.iloc[idx], rsi_buy_op, rsi_buy)
                )
                sell_sig = pos_qty > 0 and (
                    (pd.notna(rsi.iloc[idx]) and _cmp_val(rsi.iloc[idx], rsi_sell_op, rsi_sell))
                    or (pd.notna(trend_s.iloc[idx]) and px < trend_s.iloc[idx] * 0.985)
                )
            if pos_qty > 0 and entry_px > 0:
                if stop_type == "atr" and stop_atr_mult > 0 and entry_atr > 0:
                    if px <= entry_px - stop_atr_mult * entry_atr:
                        sell_sig = True
                elif stop_pct > 0 and px <= entry_px * (1.0 - stop_pct / 100.0):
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
                    entry_atr = float(atr.iloc[idx]) if pd.notna(atr.iloc[idx]) else 0.0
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
            entry_atr = 0.0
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
