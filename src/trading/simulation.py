"""Single daily-bar simulator shared by scripts, the workstation and research agents."""

import hashlib
import json
import math
import os
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from src.trading.indian_fees import compute_fees


def _cmp_series(series: Any, op: str, threshold: float) -> Any:
    """Compare a numeric pandas Series against threshold using string operator."""
    if op == "gt":
        return series > threshold
    if op == "ge":
        return series >= threshold
    if op == "lt":
        return series < threshold
    return series <= threshold


def compute_signals(df: pd.DataFrame, params: dict, strategy: str = "") -> pd.DataFrame:
    """Attach technical indicators and boolean buy_sig / sell_sig columns."""
    out = df.copy()
    closes = out["Close"].astype(float)
    highs = out["High"].astype(float)
    lows = out["Low"].astype(float)
    vols = out["Volume"].astype(float)

    sma_fast_n = int(params.get("sma_fast", 20))
    sma_trend_n = int(params.get("sma_trend", 50))
    ema_n = int(params.get("ema_period", 20))
    atr_n = int(params.get("atr_period", 14))
    atr_mult = float(params.get("atr_mult", 1.5))
    rsi_n = int(params.get("rsi_period", 14))
    brk_n = int(params.get("breakout_window", 20))

    delta = closes.diff()
    gain = delta.where(delta > 0, 0.0).rolling(rsi_n).mean()
    loss = (-delta.where(delta < 0, 0.0)).rolling(rsi_n).mean()
    rs = gain / loss.replace(0, np.nan)
    out["rsi"] = 100.0 - (100.0 / (1.0 + rs))
    out.loc[(loss == 0) & (gain > 0), "rsi"] = 100.0
    out["sma_fast"] = closes.rolling(sma_fast_n).mean()
    out["sma_trend"] = closes.rolling(sma_trend_n).mean()
    out["ema"] = closes.ewm(span=ema_n, adjust=False).mean()
    prev_c = closes.shift(1)
    tr = pd.concat([(highs - lows), (highs - prev_c).abs(), (lows - prev_c).abs()], axis=1).max(axis=1)
    out["atr"] = tr.rolling(atr_n).mean()
    out["kc_up"] = out["ema"] + atr_mult * out["atr"]
    out["kc_low"] = out["ema"] - atr_mult * out["atr"]
    out["don_hi"] = highs.rolling(brk_n).max().shift(1)
    out["don_lo"] = lows.rolling(brk_n).min().shift(1)
    out["vol_ratio"] = vols / vols.rolling(20).mean().replace(0, np.nan)

    window = int(params.get("bb_window", 20))
    band = closes.rolling(window)
    width = float(params.get("bb_std", 2)) * band.std()
    lower, upper = band.mean() - width, band.mean() + width
    rsi = out["rsi"]
    if strategy == "mean_reversion":
        valid = rsi.notna() & lower.notna()
        out["buy_sig"] = valid & ((rsi < 38) | (closes <= lower))
        out["sell_sig"] = valid & ((rsi > 62) | (closes >= upper))
    elif strategy == "breakout":
        out["buy_sig"] = (closes > out["don_hi"]) & (out["vol_ratio"] > params.get("vol_threshold", 2.0))
        out["sell_sig"] = closes < out["don_lo"]
    elif strategy == "bollinger_bands":
        out["buy_sig"] = (closes <= lower) & (rsi < 35)
        out["sell_sig"] = (closes >= upper) & (rsi > 65)
    elif strategy == "momentum":
        out["buy_sig"] = (out["sma_fast"] > out["sma_trend"]) & (out["vol_ratio"] > params.get("vol_threshold", 1.5))
        out["sell_sig"] = out["sma_fast"] < out["sma_trend"]
    elif strategy:
        raise ValueError("Unknown strategy")
    if strategy:
        return out

    mode = str(params.get("entry_mode", "rsi_trend_pullback"))
    trend_series = out["ema"] if str(params.get("trend_type", "sma")) == "ema" else out["sma_trend"]
    rsi_buy_op = str(params.get("rsi_buy_op", "le"))
    rsi_buy_val = float(
        params.get("rsi_buy_above", 55.0) if rsi_buy_op in ("gt", "ge") else params.get("rsi_buy_below", 40.0)
    )
    rsi_sell_op = str(params.get("rsi_sell_op", "ge"))
    rsi_sell_val = float(
        params.get("rsi_sell_below", 45.0) if rsi_sell_op in ("lt", "le") else params.get("rsi_sell_above", 65.0)
    )
    vol_mult = float(params.get("vol_spike_mult", 1.2))
    exit_below_ema = bool(params.get("exit_below_ema", mode == "keltner_breakout"))

    rsi_buy_cond = _cmp_series(out["rsi"], rsi_buy_op, rsi_buy_val)
    rsi_sell_cond = _cmp_series(out["rsi"], rsi_sell_op, rsi_sell_val)

    volume_ok = (out["vol_ratio"] >= vol_mult) if vol_mult else True
    if mode == "rsi_threshold":
        out["buy_sig"] = rsi_buy_cond & volume_ok
        out["sell_sig"] = rsi_sell_cond
    elif mode == "keltner_breakout":
        out["buy_sig"] = (closes > out["kc_up"]) & rsi_buy_cond & volume_ok
        out["sell_sig"] = ((closes < out["ema"]) if exit_below_ema else False) | rsi_sell_cond
    elif mode == "bollinger_reversion":
        out["buy_sig"] = (closes <= lower) & rsi_buy_cond
        out["sell_sig"] = (closes >= upper) | rsi_sell_cond
    elif mode == "volume_breakout":
        out["buy_sig"] = (closes > out["don_hi"]) & volume_ok
        out["sell_sig"] = (closes < out["don_lo"]) | (closes < out["sma_fast"])
    elif mode == "sma_crossover":
        out["buy_sig"] = (out["sma_fast"] > out["sma_trend"]) & volume_ok
        out["sell_sig"] = out["sma_fast"] < out["sma_trend"]
    else:
        out["buy_sig"] = (closes > trend_series) & rsi_buy_cond & (out["vol_ratio"].fillna(1.0) >= min(vol_mult, 1.0))
        out["sell_sig"] = rsi_sell_cond | (closes < trend_series * 0.985)
    return out


def simulate(
    bars,
    strategy,
    symbol,
    period,
    product="DELIVERY",
    capital=100000.0,
    qty=10,
    auto_size=False,
    rule_spec=None,
    data_source="snapshot",
    parameters=None,
):
    if not bars:
        raise ValueError("No historical bars available")
    params = rule_spec or parameters or {}
    df = pd.DataFrame(bars).rename(columns=str.title)
    df.index = pd.to_datetime(df["Date"])
    if not df.index.is_monotonic_increasing or not df.index.is_unique:
        raise ValueError("Expected ordered, unique daily bars")
    if not np.isfinite(df["Close"]).all() or (df["Close"] <= 0).any():
        raise ValueError("Invalid closing price")
    closes = df["Close"].astype(float)
    signals = compute_signals(df, params, "" if rule_spec else strategy)
    atr = signals["atr"]
    stop_type = str(params.get("stop_type", "pct"))
    stop_pct = float(params.get("stop_loss_pct", 0.0))
    stop_atr_mult = float(params.get("stop_atr_mult", 2.0))
    tp_pct = float(params.get("take_profit_pct", 0.0))

    cash = capital
    pos_qty = 0
    entry_px = 0.0
    entry_atr = 0.0
    entry_fees = 0.0
    total_fees = 0.0
    trades = []
    equity_rows = []
    peak_eq = capital
    skipped_cash = 0
    min_signal_px = None

    for idx, dt in enumerate(df.index):
        px = float(closes.iloc[idx])
        date_str = str(dt.date() if hasattr(dt, "date") else dt)
        buy_sig = pos_qty == 0 and signals["buy_sig"].iloc[idx]
        sell_sig = pos_qty > 0 and signals["sell_sig"].iloc[idx]
        if pos_qty > 0:
            if stop_type == "atr" and stop_atr_mult > 0 and entry_atr > 0:
                sell_sig |= px <= entry_px - stop_atr_mult * entry_atr
            elif stop_pct > 0:
                sell_sig |= px <= entry_px * (1.0 - stop_pct / 100.0)
            if tp_pct > 0:
                sell_sig |= px >= entry_px * (1.0 + tp_pct / 100.0)

        if buy_sig:
            if min_signal_px is None or px < min_signal_px:
                min_signal_px = px
            order_qty = int((cash * 0.98) // (px * 1.005)) if auto_size else qty
            if order_qty > 0 and cash >= px * order_qty:
                fb = compute_fees(order_qty, px, "BUY", product)
                exec_px = px * 1.0005
                cost = order_qty * px + fb.total
                while order_qty > 0 and cost > cash:
                    order_qty -= 1
                    if order_qty > 0:
                        fb = compute_fees(order_qty, px, "BUY", product)
                        cost = order_qty * px + fb.total
                if order_qty > 0 and cost <= cash:
                    cash -= cost
                    pos_qty = order_qty
                    entry_px = exec_px
                    entry_atr = float(atr.iloc[idx]) if pd.notna(atr.iloc[idx]) else 0.0
                    entry_fees = fb.total - fb.slippage
                    total_fees += fb.total
                    trades.append(
                        {
                            "date": date_str,
                            "side": "BUY",
                            "qty": order_qty,
                            "price": round(exec_px, 2),
                            "fees": round(fb.total, 2),
                            "pnl": 0.0,
                        }
                    )
                else:
                    skipped_cash += 1
            else:
                skipped_cash += 1
        elif sell_sig and pos_qty > 0:
            fb = compute_fees(pos_qty, px, "SELL", product)
            exec_px = px * 0.9995
            proceeds = pos_qty * px - fb.total
            pnl = (exec_px - entry_px) * pos_qty - entry_fees - (fb.total - fb.slippage)
            cash += proceeds
            total_fees += fb.total
            trades.append(
                {
                    "date": date_str,
                    "side": "SELL",
                    "qty": pos_qty,
                    "price": round(exec_px, 2),
                    "fees": round(fb.total, 2),
                    "pnl": round(pnl, 2),
                }
            )
            pos_qty = 0
            entry_atr = 0.0
            entry_fees = 0.0

        eq = cash + pos_qty * px
        if eq > peak_eq:
            peak_eq = eq
        dd_pct = ((peak_eq - eq) / peak_eq * 100.0) if peak_eq > 0 else 0.0
        equity_rows.append(
            {"date": date_str, "equity": round(eq, 2), "drawdown_pct": round(dd_pct, 3), "close": round(px, 2)}
        )

    eq_series = pd.Series([r["equity"] for r in equity_rows])
    rets = eq_series.pct_change().dropna()
    sharpe = float((rets.mean() / rets.std()) * math.sqrt(252)) if len(rets) > 1 and rets.std() > 0 else 0.0
    final_eq = float(eq_series.iloc[-1]) if len(eq_series) else capital
    net_pnl = round(final_eq - capital, 2)
    ret_pct = round((final_eq / capital - 1.0) * 100.0, 2)
    max_dd = round(max((r["drawdown_pct"] for r in equity_rows), default=0.0), 2)
    closed_trades = [t for t in trades if t["side"] == "SELL"]
    wins = sum(1 for t in closed_trades if t["pnl"] > 0)
    win_rate = round((wins / len(closed_trades)) * 100.0, 2) if closed_trades else 0.0

    skip_reason = ""
    if not trades:
        if skipped_cash > 0 and min_signal_px is not None:
            needed = round(min_signal_px * max(1, qty), 2)
            if auto_size:
                skip_reason = f"Capital ₹{capital:,.2f} is below 1 share price (~₹{min_signal_px:,.2f})."
            else:
                skip_reason = f"{skipped_cash} BUY signal(s) skipped: {qty} shares @ ~₹{min_signal_px:,.2f} requires ₹{needed:,.2f}, exceeding ₹{capital:,.2f} capital. Use Auto-Fit or increase Capital."
        else:
            skip_reason = f"Strategy conditions for '{strategy}' did not trigger over {len(equity_rows)} bars in this {period} window."

    metrics = {
        "engine_version": 2,
        "snapshot_sha256": hashlib.sha256(json.dumps(bars, sort_keys=True).encode()).hexdigest(),
        "buy_hold_return_pct": round((closes.iloc[-1] / closes.iloc[0] - 1) * 100, 2),
        "total_pnl": net_pnl,
        "win_rate": win_rate,
        "trades": len(trades),
        "symbol": symbol,
        "strategy": strategy,
        "period": period,
        "product": product,
        "auto_size": auto_size,
        "data_source": data_source,
        "initial_capital": capital,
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
    }
    return trades, equity_rows, metrics


def run_strategy(strategy, symbol, period, *, parameters=None, rule_spec=None, capital=100000.0):
    from src.tools.market import MarketDataTool

    data = json.loads(MarketDataTool().execute(symbol=symbol, period=period, interval="1d"))
    if not data.get("bars"):
        return {"status": "error", "reason": data.get("error", "no data")}
    trades, equity, metrics = simulate(
        data["bars"],
        strategy,
        data["symbol"],
        data["period"],
        parameters=parameters,
        rule_spec=rule_spec,
        capital=capital,
        auto_size=bool(rule_spec),
    )
    root = Path(os.environ.get("RUN_DIR", "."))
    pd.DataFrame(trades).to_csv(root / "trades.csv", index=False)
    pd.DataFrame(equity).to_csv(root / "equity.csv", index=False)
    (root / "metrics.json").write_text(json.dumps(metrics, indent=2))
    return metrics
