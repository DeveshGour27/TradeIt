"""Offline workstation actions and deterministic research formatting."""

from __future__ import annotations

import json
import re
import time

from src.agent.memory import RECALL, retrieve
from src.agent.planner import symbols_in
from src.agent.tool_lifecycle import failed_result
from src.trading.strategy_builder import (
    BUILTIN_STRATEGIES,
    _analyze_run_deterministically,
)
from src.chatbot.tools import (
    _DetectAndProposeStrategyTool,
    _DraftPaperOrderTool,
    _FetchMentionedDataTool,
    _ListBacktestStrategiesTool,
    _RegisterStrategyTool,
    _RunBacktestActionTool,
    _TurnContext,
    _WebSearchActionTool,
    _extract_tickers,
)


def _deterministic_fallback_turn(ctx: _TurnContext, plan, progress=None) -> str:
    def invoke(tool, **kwargs):
        started = time.monotonic()
        if progress:
            progress("tool_calls", {"tools": [tool.name]})
        output = tool.execute(**kwargs)
        failed = failed_result(output)
        if not failed:
            plan.observe(tool.name, output, kwargs)
        if progress:
            progress("plan_progress", {"remaining": plan.missing()})
        ctx.events.append(
            dict(
                event="tool_result",
                tool=tool.name,
                iter=1,
                outcome="error" if failed else "ok",
                ms=round((time.monotonic() - started) * 1000, 2),
            )
        )
        return output

    msg = ctx.user_message
    low = msg.lower()
    pending_strat = ctx.sess.get("pending_strategy")
    pending_ord = ctx.sess.get("pending_order")

    # 1. Explicit strategy confirmation
    if (
        ctx.explicit_strategy_confirm
        and isinstance(pending_strat, dict)
        and pending_strat.get("status") == "awaiting_confirmation"
    ):
        res = json.loads(invoke(_RegisterStrategyTool(ctx), confirmed=True))
        if res.get("status") == "added":
            return (
                f"**Strategy Added:** Registered **{res['name']}** (`{res['slug']}`) to your Backtest dropdown catalog "
                f"and pre-selected it in Strategy Backtest."
            )
        return f"Could not add strategy: {res.get('error', 'unknown error')}"

    # 2. Explicit order confirmation
    if (
        ctx.explicit_order_confirm
        and isinstance(pending_ord, dict)
        and pending_ord.get("status") == "awaiting_confirmation"
    ):
        return (
            f"Click **Confirm Order** on the {pending_ord['side']} {pending_ord['qty']} {pending_ord['symbol']} "
            f"ticket card below to submit to the Paper Engine."
        )

    if RECALL.search(msg):
        previous = retrieve(ctx.sess["messages"][:-1], msg, 1)
        if previous and not re.search(r"\b(today|now|compare|current|update|refresh)\b", low):
            note = previous[0]
            return f"Earlier research · {note['day']} (historical only)\n\n{note['excerpt']}"

    # 2b. List strategies in Backtest catalog
    if re.search(r"\b(list|show|what|which|available)\b.*\b(strateg\w*|catalog|dropdown)\b", low):
        cat_res = json.loads(invoke(_ListBacktestStrategiesTool(ctx)))
        lines = ["### Strategies in Backtest Catalog"]
        for slug, description in cat_res["all_strategies"].items():
            tag = "Custom" if slug in cat_res["custom_strategies"] else "Built-in"
            lines.append(f"- `{slug}` ({tag}) — {description}")
        return "\n".join(lines)

    # 3. Run backtest intent
    if re.search(r"\b(backtest|test that|test it|run.*time[- ]?machine)\b", low):
        syms = _extract_tickers(msg, ctx.active_symbol)
        per_m = re.search(r"\b(3mo|6mo|1y|2y|1\s*year|2\s*year|6\s*month)\b", low)
        period = "1y"
        if per_m:
            raw_p = per_m.group(1)
            period = "2y" if "2" in raw_p else "6mo" if "6" in raw_p else "3mo" if "3" in raw_p else "1y"
        strat = "pending_draft" if isinstance(pending_strat, dict) else "momentum"
        for k in BUILTIN_STRATEGIES:
            if k.replace("_", " ") in low or k in low:
                strat = k
        bt_res = json.loads(invoke(_RunBacktestActionTool(ctx), strategy=strat, symbol=syms[0], period=period))
        if ctx.last_run_detail:
            txt, _ = _analyze_run_deterministically(msg, ctx.last_run_detail)
            return txt + f"\n\nRun ID: `{bt_res.get('run_id')}`"

    # 4. Strategy description / proposal (NEVER saves without confirmation)
    if re.search(
        r"\b(create|draft|propose|make|strategy|rsi|sma|dma|ema|atr|keltner|breakout|bollinger|stop[- ]?loss|volume spike)\b",
        low,
    ):
        res = json.loads(invoke(_DetectAndProposeStrategyTool(ctx), strategy_text=msg))
        if res.get("already_in_catalog") and res.get("matching_slug"):
            return (
                f"An equivalent strategy (`{res['matching_slug']}`) already exists in your Backtest catalog. "
                f"You can still customize parameters or click **Add to Backtest** below to save a custom variant."
            )
        p = res.get("parameters") or {}
        if p.get("stop_type") == "atr":
            sl_text = f"{p.get('stop_atr_mult', 2.0)} × ATR({p.get('atr_period', 14)})"
        else:
            sl_text = f"{res['stop_loss_pct']}%"
        rsi_buy_op = str(p.get("rsi_buy_op") or "le")
        rsi_buy_sym = (
            ">" if rsi_buy_op == "gt" else ("≥" if rsi_buy_op == "ge" else ("<" if rsi_buy_op == "lt" else "≤"))
        )
        rsi_buy_val = p.get("rsi_buy_above") if rsi_buy_op in ("gt", "ge") else p.get("rsi_buy_below")
        mode = str(p.get("entry_mode") or "rsi_trend_pullback")
        if mode == "keltner_breakout":
            param_line = (
                f"EMA {p.get('ema_period', 20)}, ATR {p.get('atr_period', 14)} ({p.get('atr_mult', 1.5)}x), "
                f"RSI({p.get('rsi_period', 14)}) {rsi_buy_sym} {rsi_buy_val}, Vol ≥ {p.get('vol_spike_mult', 1.2)}x, "
                f"Stop-Loss {sl_text}"
            )
        elif mode == "volume_breakout":
            param_line = (
                f"Donchian {p.get('breakout_window', 20)}D, SMA {p.get('sma_trend', 50)}, "
                f"Vol ≥ {p.get('vol_spike_mult', 1.2)}x, Stop-Loss {sl_text}"
            )
        else:
            trend_txt = (
                f"EMA {p.get('ema_period', 20)}" if p.get("trend_type") == "ema" else f"SMA {p.get('sma_trend', 50)}"
            )
            param_line = (
                f"{trend_txt}, RSI({p.get('rsi_period', 14)}) {rsi_buy_sym} {rsi_buy_val}, "
                f"Vol ≥ {p.get('vol_spike_mult', 1.2)}x, Stop-Loss {sl_text}"
            )
        unsupported = res.get("unsupported_indicators") or []
        warn_block = (
            f"\n\n⚠️ **Engine Mismatch Warning:** Unsupported indicator(s) detected: {', '.join(unsupported)}."
            if unsupported
            else ""
        )
        return (
            f"### Proposed Strategy: {res['name']}\n"
            f"- **Entry:** {'; '.join(res['entry_rules'])}\n"
            f"- **Exit:** {'; '.join(res['exit_rules'])}\n"
            f"- **Stop-Loss:** {sl_text}\n"
            f"- **Parameters:** {param_line}{warn_block}\n\n"
            f"This strategy isn't in your Backtest catalog yet. Would you like me to add it to your Backtest strategy dropdown?"
        )

    # 5. Paper order draft
    ord_m = re.search(r"\b(buy|sell)\s+(\d+)\s+(?:shares\s+of\s+)?([A-Za-z0-9.\^]+)", msg, re.I)
    if ord_m:
        draft_res = json.loads(
            invoke(
                _DraftPaperOrderTool(ctx), symbol=ord_m.group(3), side=ord_m.group(1).upper(), qty=int(ord_m.group(2))
            )
        )
        pr = draft_res.get("proposal", {})
        return (
            f"### Drafted Paper {pr.get('side')} Order (Unconfirmed)\n"
            f"- **Instrument:** {pr.get('qty')} × **{pr.get('symbol')}** @ ₹{pr.get('price', 0):.2f} ({pr.get('product')})\n"
            f"- **Turnover:** ₹{pr.get('turnover', 0):,.2f} · **Est. 2026 Fees + Slippage:** ₹{pr.get('total_fees', 0):,.2f}\n"
            f"- **Net Cash Impact:** ₹{pr.get('net_cash_impact', 0):,.2f}\n\n"
            f"Confirm below before placing this simulated fill."
        )

    wants_market_overview = bool(
        re.search(
            r"\b(today'?s\s+market|indian\s+market|market\s+overview|market\s+today|how\s+is\s+the\s+market|analy[sz]e\s+today'?s\s+market)\b",
            low,
        )
    )

    # 6. Web search for news / macro (skip hijacking broad market overview queries on 'today')
    if not wants_market_overview and re.search(
        r"\b(news|earnings|headline|why did|rbi|fed|sebi|budget|catalyst|today|latest)\b", low
    ):
        raw = json.loads(invoke(_WebSearchActionTool(ctx), query=msg, max_results=4))
        if isinstance(raw, list) and raw:
            lines = [f"- **{r.get('title')}** — {str(r.get('snippet') or '')[:140]}" for r in raw[:4]]
            return "### Live Web Research\n" + "\n".join(lines)

    # 7. Fetch mentioned stock / market overview / portfolio data
    syms = symbols_in(msg) or _extract_tickers(msg)
    wants_portfolio = bool(
        re.search(r"\b(portfolio|cash|nav|position|holding|drawdown|risk|audit|fee|ledger|exposure)\b", low)
    )
    if syms or wants_market_overview or wants_portfolio:
        for offset in range(0, max(1, len(syms)), 3):
            invoke(
                _FetchMentionedDataTool(ctx),
                symbols=syms[offset : offset + 3],
                market_overview=wants_market_overview,
                include_portfolio=wants_portfolio,
                include_audit_log="audit" in low or "fee" in low,
                period="1mo" if wants_market_overview else "6mo",
            )
        fetched = ctx.evidence
        parts: list[str] = []
        for sym, mkt in (fetched.get("market") or {}).items():
            summ = mkt.get("summary") or {}
            close_v = mkt.get("close", summ.get("close", summ.get("last_close")))
            if close_v is not None:
                bdate = mkt.get("bar_date", summ.get("bar_date", ""))
                prev_v = mkt.get("prev_close", summ.get("prev_close"))
                chg_v = mkt.get("change", summ.get("change", summ.get("day_change", 0)))
                chg_pct = mkt.get("change_pct", summ.get("change_pct", summ.get("day_change_pct", 0)))
                open_v = mkt.get("open", summ.get("open"))
                high_v = mkt.get("high", summ.get("high"))
                low_v = mkt.get("low", summ.get("low"))
                ohlc = (
                    f" | O: {open_v}, H: {high_v}, L: {low_v}"
                    if open_v is not None and high_v is not None and low_v is not None
                    else ""
                )
                prev_txt = f" | Prev Close: {prev_v}" if prev_v is not None else ""
                date_txt = f" [{bdate}]" if bdate else ""
                parts.append(
                    f"**{sym}**{date_txt} sits at **{close_v}** (`{float(chg_v):+.2f}` / `{float(chg_pct):+.2f}%` 1D{prev_txt}{ohlc})"
                    + (f" · RSI(14) `{summ['latest_rsi14']}`" if summ.get("latest_rsi14") is not None else "")
                )
            else:
                parts.append(f"**{sym}** · Price unavailable.")
        if RECALL.search(msg):
            previous = retrieve(ctx.sess["messages"][:-1], msg, 1)
            if previous:
                note = previous[0]
                parts.append(f"Earlier research · {note['day']} (historical only)\n\n{note['excerpt']}")
        port = fetched.get("portfolio") or {}
        if port:
            pos_names = ", ".join(f"{p['symbol']} ({p['qty']})" for p in (port.get("positions") or [])) or "None"
            parts.append(
                f"**Paper Portfolio:** NAV ₹{port.get('nav', {}).get('total_nav', 0):,.2f} · "
                f"Cash ₹{port.get('cash', 0):,.2f} · Positions: {pos_names} · Halted: {port.get('halted')}."
            )
        if parts:
            return "\n\n".join(parts)

    return (
        "I'm your global TradeIt workstation assistant — not bound to any single ticker. "
        "Ask about any NSE/BSE/global stock, compare multiple tickers, check your paper portfolio or statutory fees, "
        "search live market news, run sandboxed backtests, or draft a custom rule strategy."
    )
