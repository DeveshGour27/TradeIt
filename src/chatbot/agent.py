"""Workstation chatbot orchestration composing core `src.agent` with TradeIt tools."""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from src.agent import run_agent_turn as run_core_agent_turn
from src.core.grounding import verify_report
from src.providers.gateway import FreeTierGateway
from src.trading.paper_engine import PaperEngine
from src.trading.strategy_builder import (
    BUILTIN_STRATEGIES,
    _analyze_run_deterministically,
    get_all_strategy_descriptions,
    load_custom_strategies,
    save_custom_draft,
)
from src.trading.ticker import normalize as normalize_ticker
from src.chatbot.store import (
    _chatbot_override,
    get_assistant_thread,
    get_or_create_assistant_thread,
    list_assistant_threads,
    persist_assistant_thread,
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
    _build_assistant_catalog,
    _extract_tickers,
    _is_explicit_order_confirmation,
    _is_explicit_strategy_confirmation,
)


def _deterministic_fallback_turn(ctx: _TurnContext) -> str:
    msg = ctx.user_message
    low = msg.lower()
    pending_strat = ctx.sess.get("pending_strategy")
    pending_ord = ctx.sess.get("pending_order")

    # 1. Explicit strategy confirmation
    if ctx.explicit_strategy_confirm and isinstance(pending_strat, dict) and pending_strat.get("status") == "awaiting_confirmation":
        res = json.loads(_RegisterStrategyTool(ctx).execute(confirmed=True))
        if res.get("status") == "added":
            return (
                f"**Strategy Added:** Registered **{res['name']}** (`{res['slug']}`) to your Backtest dropdown catalog "
                f"and pre-selected it in Strategy Time-Machine."
            )
        return f"Could not add strategy: {res.get('error', 'unknown error')}"

    # 2. Explicit order confirmation
    if ctx.explicit_order_confirm and isinstance(pending_ord, dict) and pending_ord.get("status") == "awaiting_confirmation":
        return (
            f"Click **Confirm Order** on the {pending_ord['side']} {pending_ord['qty']} {pending_ord['symbol']} "
            f"ticket card below to submit to the Paper Engine."
        )

    # 2b. List strategies in Backtest catalog
    if re.search(r"\b(list|show|what|which|available)\b.*\b(strateg\w*|catalog|dropdown)\b", low):
        cat_res = json.loads(_ListBacktestStrategiesTool(ctx).execute())
        lines = ["### Strategies in Backtest Catalog"]
        for s in cat_res.get("strategies") or []:
            tag = "Custom" if s.get("custom") else "Built-in"
            lines.append(f"- `{s.get('slug')}` ({tag}) — {s.get('description')}")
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
        bt_res = json.loads(_RunBacktestActionTool(ctx).execute(strategy=strat, symbol=syms[0], period=period))
        if ctx.last_run_detail:
            txt, _ = _analyze_run_deterministically(msg, ctx.last_run_detail)
            return txt + f"\n\nRun ID: `{bt_res.get('run_id')}`"

    # 4. Strategy description / proposal (NEVER saves without confirmation)
    if re.search(r"\b(create|draft|propose|make|strategy|rsi|sma|dma|ema|atr|keltner|breakout|bollinger|stop[- ]?loss|volume spike)\b", low):
        res = json.loads(_DetectAndProposeStrategyTool(ctx).execute(strategy_text=msg))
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
        rsi_buy_sym = ">" if rsi_buy_op == "gt" else ("≥" if rsi_buy_op == "ge" else ("<" if rsi_buy_op == "lt" else "≤"))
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
            trend_txt = f"EMA {p.get('ema_period', 20)}" if p.get("trend_type") == "ema" else f"SMA {p.get('sma_trend', 50)}"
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
            _DraftPaperOrderTool(ctx).execute(symbol=ord_m.group(3), side=ord_m.group(1).upper(), qty=int(ord_m.group(2)))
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
        re.search(r"\b(today'?s\s+market|indian\s+market|market\s+overview|market\s+today|how\s+is\s+the\s+market|analy[sz]e\s+today'?s\s+market)\b", low)
    )

    # 6. Web search for news / macro (skip hijacking broad market overview queries on 'today')
    if not wants_market_overview and re.search(r"\b(news|earnings|headline|why did|rbi|fed|sebi|budget|catalyst|today|latest)\b", low):
        raw = json.loads(_WebSearchActionTool(ctx).execute(query=msg, max_results=4))
        if isinstance(raw, list) and raw:
            lines = [f"- **{r.get('title')}** — {str(r.get('snippet') or '')[:140]}" for r in raw[:4]]
            return "### Live Web Research\n" + "\n".join(lines)

    # 7. Fetch mentioned stock / market overview / portfolio data
    syms = _extract_tickers(msg)
    wants_portfolio = bool(
        re.search(r"\b(portfolio|cash|nav|position|holding|drawdown|risk|audit|fee|ledger|exposure)\b", low)
    )
    if syms or wants_market_overview or wants_portfolio:
        fetched = json.loads(
            _FetchMentionedDataTool(ctx).execute(
                symbols=syms,
                market_overview=wants_market_overview,
                include_portfolio=True,
                include_audit_log="audit" in low or "fee" in low,
                period="1mo" if wants_market_overview else "6mo",
            )
        )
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


def run_assistant_turn(
    *,
    session_id: str | None,
    message: str,
    symbol: str = "",
    period: str = "6mo",
) -> dict[str, Any]:
    """Execute one full multi-tool turn in the unified Agentic Workstation Chatbot."""
    sess = get_or_create_assistant_thread(session_id, symbol=symbol or "RELIANCE.NS", period=period)
    if symbol:
        sess["symbol"] = normalize_ticker(symbol)
    sess["period"] = period or sess.get("period") or "6mo"
    clean_msg = (message or "").strip()
    if not clean_msg:
        raise ValueError("Empty chat message")

    ctx = _TurnContext(
        sess=sess,
        user_message=clean_msg,
        active_symbol=sess["symbol"],
        active_period=sess["period"],
        explicit_strategy_confirm=_is_explicit_strategy_confirmation(clean_msg),
        explicit_order_confirm=_is_explicit_order_confirmation(clean_msg),
    )

    sess["messages"].append({"role": "user", "content": clean_msg, "ts": time.time()})
    catalog = _build_assistant_catalog(ctx)

    gw_cls = _chatbot_override("FreeTierGateway", FreeTierGateway)
    pe_cls = _chatbot_override("PaperEngine", PaperEngine)
    gw = gw_cls()

    is_explicit_pending_confirm = (
        (ctx.explicit_strategy_confirm and isinstance(sess.get("pending_strategy"), dict))
        or (ctx.explicit_order_confirm and isinstance(sess.get("pending_order"), dict))
    )

    if is_explicit_pending_confirm:
        reply_text = _deterministic_fallback_turn(ctx)
    else:
        pe = pe_cls()
        try:
            pos_list = pe.get_positions()
            cash_val = pe.get_cash()
            nav_val = pe.get_nav({p["symbol"]: p["avg_price"] for p in pos_list})
        finally:
            pe.conn.close()

        pending_info = ""
        if isinstance(sess.get("pending_strategy"), dict) and sess["pending_strategy"].get("status") == "awaiting_confirmation":
            pending_info = f"Pending strategy awaiting confirmation: {sess['pending_strategy']['name']} (slug={sess['pending_strategy']['slug']}). "
        catalog_keys = ", ".join(get_all_strategy_descriptions().keys()) or "none"
        nav_note = " (entry-valued; call fetch_mentioned_data for live MTM)" if pos_list else ""

        ist_now = datetime.now(timezone(timedelta(hours=5, minutes=30))).strftime("%A, %d/%m/%Y %H:%M IST")
        sys_context = (
            f"You are TradeIt's global quantitative analyst and tool-calling workstation agent.\n\n"
            f"[Live Workstation State]\n"
            f"- Current Date/Time (IST): {ist_now}\n"
            f"- Paper Portfolio NAV: ₹{nav_val['total_nav']:,.2f}{nav_note} | Available Cash: ₹{cash_val:,.2f} | Open Positions: {len(pos_list)}\n"
            f"- Backtest Strategies: [{catalog_keys}]\n"
            f"- Pending Confirmation: {pending_info or 'None'}\n\n"
            f"[Core Operating Rules]\n"
            f"1. Unbounded Scope: Never lock or bias responses toward any single UI ticker. Analyze any NSE/BSE/global ticker(s) mentioned by the user, or answer general finance, macro, and trading questions directly.\n"
            f"2. Grounded Data Only: Before citing live prices, index levels, indicators, portfolio holdings, fees, or backtest metrics, call `fetch_mentioned_data` (pass `market_overview=true` for broad Indian market queries like 'analyse today\\'s market' to get `^NSEI`, `^BSESN`, `^NSEBANK`, and `^INDIAVIX` in one call) or `run_backtest_action`. Report exact `bar_date` (dd/mm/yyyy), `close`, `prev_close`, `change`, and `change_pct` values from the tool output without guessing dates or numbers, and format all dates as dd/mm/yyyy. Use `web_search_action` when queries involve recent news, earnings, corporate actions, or regulatory/tax changes.\n"
            f"3. Custom Strategy Workflow: When the user describes or discusses a trading strategy not already in Backtest Strategies, call `detect_and_propose_strategy` to map its entry, exit, stop-loss, and parameters (natively supports EMA, ATR, Keltner Channels, RSI >/< comparisons, SMA/DMA, Bollinger Bands, Donchian Channels, and Volume Ratio), then ask if they want to add it to Backtest. Only warn about indicator mismatch when `unsupported_indicators` in the tool output is non-empty.\n"
            f"4. Strict Confirmation Gates: Use `draft_paper_order` only to preview an unconfirmed ticket. NEVER call `register_strategy_to_backtest` or execute a paper order unless the user has explicitly confirmed that exact action in the conversation.\n"
            f"5. Trading Rigor: Frame trade setups and strategy evaluations with clear entry/exit logic, invalidation/stop-loss levels, position sizing or drawdown risk, and regime/failure-mode caveats.\n\n"
            f"[Response Style]\n"
            f"- Scale length to the question: 1-3 direct sentences for simple lookups; structured headings, bold key terms, bullets, or complete compact Markdown tables for multi-stock/strategy analysis.\n"
            f"- Lead with the key takeaway first, keep paragraphs concise, and never truncate tables mid-row."
        )
        history = [{"role": m["role"], "content": str(m.get("content") or "")} for m in sess["messages"][-8:-1]]
        reply_text, _ = run_core_agent_turn(
            catalog=catalog,
            gateway=gw,
            user_message=clean_msg,
            history=history,
            system_prompt=sys_context,
            session_id=sess["session_id"],
            max_iterations=6,
            fallback_fn=lambda: _deterministic_fallback_turn(ctx),
        )

    grounding: dict[str, Any] = {"verified": True, "matched": 0, "total": 0}
    if ctx.last_run_detail:
        grounding = verify_report(reply_text, {"metrics": ctx.last_run_detail.get("metrics", {})})

    pending_strat_for_msg = (
        sess["pending_strategy"]
        if isinstance(sess.get("pending_strategy"), dict) and sess["pending_strategy"].get("status") == "awaiting_confirmation"
        else None
    )
    pending_ord_for_msg = (
        sess["pending_order"]
        if isinstance(sess.get("pending_order"), dict) and sess["pending_order"].get("status") == "awaiting_confirmation"
        else None
    )

    sess["messages"].append({
        "role": "assistant",
        "content": reply_text,
        "tool_pills": ctx.tool_pills,
        "pending_strategy": pending_strat_for_msg,
        "pending_order": pending_ord_for_msg,
        "grounding": grounding,
        "ts": time.time(),
    })
    persist_assistant_thread(sess)

    return {
        "session_id": sess["session_id"],
        "title": sess["title"],
        "reply": reply_text,
        "tool_pills": ctx.tool_pills,
        "pending_strategy": pending_strat_for_msg,
        "pending_order": pending_ord_for_msg,
        "ui_actions": ctx.ui_actions,
        "grounding": grounding,
        "messages": sess["messages"],
        "threads": list_assistant_threads(),
    }


def confirm_assistant_action(
    *,
    session_id: str,
    action_type: Literal["register_strategy", "execute_order", "dismiss_proposal"],
    proposal_id: str = "",
) -> dict[str, Any]:
    """Commit a confirmation-gated pending strategy registration or paper order (never auto-runs)."""
    sess = get_assistant_thread(session_id)
    if not sess:
        raise ValueError(f"Chat session '{session_id}' not found")

    if action_type == "dismiss_proposal":
        if isinstance(sess.get("pending_strategy"), dict):
            sess["pending_strategy"]["status"] = "dismissed"
        if isinstance(sess.get("pending_order"), dict):
            sess["pending_order"]["status"] = "dismissed"
        for m in reversed(sess["messages"]):
            if m.get("role") == "assistant":
                m["pending_strategy"] = None
                m["pending_order"] = None
                break
        persist_assistant_thread(sess)
        return {"status": "dismissed", "session_id": sess["session_id"], "title": sess.get("title") or "New Chat", "threads": list_assistant_threads()}

    if action_type == "register_strategy":
        pending = sess.get("pending_strategy")
        if not isinstance(pending, dict) or not pending.get("draft"):
            raise ValueError("No pending strategy proposal to register")
        if proposal_id and pending.get("proposal_id") != proposal_id:
            raise ValueError("Proposal ID mismatch")
        saved = save_custom_draft(pending["draft"])
        pending["status"] = "added"
        sess["pending_strategy"] = pending
        for m in sess["messages"]:
            if isinstance(m.get("pending_strategy"), dict) and m["pending_strategy"].get("proposal_id") == pending.get("proposal_id"):
                m["pending_strategy"] = None
        sess["messages"].append({
            "role": "assistant",
            "content": f"**Confirmed & Registered:** `{saved['slug']}` (**{saved['name']}**) is now active in the Backtest strategy dropdown.",
            "tool_pills": ["Added to Backtest"],
            "ts": time.time(),
        })
        persist_assistant_thread(sess)
        return {
            "status": "added",
            "session_id": sess["session_id"],
            "title": sess.get("title") or "New Chat",
            "slug": saved["slug"],
            "name": saved["name"],
            "strategies": saved["strategies"],
            "custom_strategies": load_custom_strategies(),
            "messages": sess["messages"],
            "threads": list_assistant_threads(),
        }

    if action_type == "execute_order":
        pending = sess.get("pending_order")
        if not isinstance(pending, dict):
            raise ValueError("No pending paper order proposal to execute")
        if proposal_id and pending.get("proposal_id") != proposal_id:
            raise ValueError("Order proposal ID mismatch")
        pe_cls = _chatbot_override("PaperEngine", PaperEngine)
        pe = pe_cls()
        try:
            res = pe.place_order(
                pending["symbol"],
                pending["side"],
                int(pending["qty"]),
                float(pending["price"]),
                product=pending.get("product", "DELIVERY"),
            )
        finally:
            pe.conn.close()
        pending["status"] = "executed" if res.get("status") == "filled" else "dismissed"
        sess["pending_order"] = pending
        for m in sess["messages"]:
            if isinstance(m.get("pending_order"), dict) and m["pending_order"].get("proposal_id") == pending.get("proposal_id"):
                m["pending_order"] = None
        summary = (
            f"**Order Filled:** {res.get('side')} {res.get('qty')} {res.get('symbol')} @ ₹{res.get('exec_price', 0):.2f} "
            f"(Fees ₹{res.get('total_fees', 0):.2f} · Cash ₹{res.get('cash', 0):,.2f})."
            if res.get("status") == "filled"
            else f"**Order Rejected:** {res.get('reason', 'Risk check failed')}"
        )
        sess["messages"].append({
            "role": "assistant",
            "content": summary,
            "tool_pills": ["Executed paper order"] if res.get("status") == "filled" else ["Order rejected"],
            "ts": time.time(),
        })
        persist_assistant_thread(sess)
        return {
            "status": res.get("status"),
            "order_result": res,
            "session_id": sess["session_id"],
            "title": sess.get("title") or "New Chat",
            "messages": sess["messages"],
            "threads": list_assistant_threads(),
        }

    raise ValueError(f"Unsupported action_type '{action_type}'")
