"""Workstation-specific chatbot tools and proposal builders composing core AgentLoop."""
from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from src.agent.engine import build_tool_catalog
from src.tools.backtest import BacktestTool
from src.tools.base import BaseTool, ToolCatalog
from src.tools.stock_fundamentals import StockFundamentalsTool
from src.tools.swarm import SwarmTool
from src.tools.web_search import WebSearchTool
from src.trading.indian_fees import compute_fees
from src.trading.paper_engine import PaperEngine
from src.trading.strategy_builder import (
    BUILTIN_STRATEGIES,
    _parse_rules_and_committee_from_text,
    _slugify,
    get_all_strategy_descriptions,
    load_custom_strategies,
    save_custom_draft,
    validate_custom_draft,
)
from src.trading.ticker import normalize as normalize_ticker
from src.workstation.backtest_builder import _build_sandbox_backtest_code, _execute_draft_sandbox_run
from src.workstation.market_service import _latest_cached_prices, fetch_market_payload
from src.workstation.utils import _ws_override, inspect_run_dir
from src.chatbot.schemas import OrderProposalModel, StrategyProposalModel
from src.chatbot.store import _chatbot_override


def _build_strategy_proposal(
    message: str,
    existing_draft: dict[str, Any] | None = None,
    overrides: dict[str, Any] | None = None,
) -> StrategyProposalModel:
    draft = _parse_rules_and_committee_from_text(message, existing_draft)
    if overrides:
        rules = dict(draft.get("rules") or {})
        for key in ("entry_mode", "sma_trend", "rsi_buy_below", "vol_spike_mult", "breakout_window", "stop_loss_pct"):
            if overrides.get(key) is not None:
                rules[key] = overrides[key]
        draft["rules"] = rules
        if overrides.get("name"):
            draft["name"] = str(overrides["name"]).strip()
            draft["slug"] = _slugify(draft["name"])
        if overrides.get("description"):
            draft["description"] = str(overrides["description"]).strip()
    draft["kind"] = "backtest_strategy"
    validated = validate_custom_draft(draft)

    catalog = get_all_strategy_descriptions()
    rules = validated.get("rules") or {}
    matching_slug: str | None = None
    lower = (message or "").lower()
    if validated["slug"] in catalog:
        matching_slug = validated["slug"]
    elif not existing_draft:
        if "donchian" in lower or ("breakout" in lower and "2x" not in lower and "volume spike" not in lower):
            matching_slug = "breakout"
        elif "mean reversion" in lower or ("bollinger" in lower and "stop" not in lower):
            matching_slug = "mean_reversion" if "mean" in lower else "bollinger_bands"
        elif re.search(r"\b(sma\s*20|momentum crossover)\b", lower) and "rsi" not in lower and "stop" not in lower:
            matching_slug = "momentum"

    mode = str(rules.get("entry_mode") or "rsi_trend_pullback")
    sma = int(rules.get("sma_trend") or 50)
    rsi = float(rules.get("rsi_buy_below") or 40)
    vol = float(rules.get("vol_spike_mult") or 2.0)
    bw = int(rules.get("breakout_window") or 20)
    sl = float(rules.get("stop_loss_pct") or 2.0)

    if mode == "volume_breakout":
        entry_rules = [
            f"Close breaks above {bw}-bar rolling high",
            f"Volume >= {vol}x 20-bar average volume",
            f"Price trades above {sma}-DMA trend filter",
        ]
        indicators = [f"Donchian({bw})", "VolumeRatio(20)", f"SMA({sma})"]
    elif mode == "bollinger_reversion":
        entry_rules = [
            f"Close <= 20-bar lower Bollinger Band with RSI(14) <= {rsi}",
            f"Confirmed above {sma}-DMA baseline",
        ]
        indicators = ["BollingerBands(20,2)", "RSI(14)", f"SMA({sma})"]
    elif mode == "sma_crossover":
        entry_rules = [
            f"SMA(20) crosses above {sma}-DMA with positive volume expansion",
        ]
        indicators = ["SMA(20)", f"SMA({sma})"]
    else:
        entry_rules = [
            f"Price closes above {sma}-DMA trend filter",
            f"RSI(14) pulls back <= {rsi} into oversold zone",
        ]
        indicators = [f"SMA({sma})", "RSI(14)"]

    exit_rules = [
        "Exit on momentum exhaustion (RSI(14) >= 68) or close below 20-DMA",
        f"Hard stop-loss exit at -{sl:.2f}% from entry",
    ]
    return StrategyProposalModel(
        proposal_id=f"strat_{uuid.uuid4().hex[:8]}",
        slug=validated["slug"],
        name=validated["name"],
        description=validated["description"],
        entry_rules=entry_rules,
        exit_rules=exit_rules,
        stop_loss_pct=sl,
        indicators=indicators,
        parameters=rules,
        already_in_catalog=bool(matching_slug),
        matching_slug=matching_slug,
        ast_safe=bool(validated.get("ast_safe", True)),
        ast_violations=list(validated.get("ast_violations") or []),
        draft=validated,
        status="awaiting_confirmation",
    )


def _is_explicit_strategy_confirmation(message: str) -> bool:
    low = (message or "").strip().lower()
    if not low:
        return False
    explicit_phrases = (
        r"\badd it\b",
        r"\byes[, ]+(add|save|register)\b",
        r"\bconfirm[, ]+(add|save|register|it)\b",
        r"\b(add|save|register)\s+(this|the)?\s*strategy(\s+to\s+(the\s+)?backtest)?\b",
        r"\badd to backtest\b",
        r"^(yes|yep|confirm|go ahead|do it|save it|add please)[\.!]*$",
    )
    return any(re.search(pat, low) for pat in explicit_phrases)


def _is_explicit_order_confirmation(message: str) -> bool:
    low = (message or "").strip().lower()
    return bool(
        re.search(r"^(yes|confirm|execute|place)\b.*\b(order|trade|buy|sell)?\b", low)
        or re.search(r"\b(confirm order|execute order|place the order)\b", low)
    )


def _extract_tickers(message: str, default_sym: str = "") -> list[str]:
    candidates = re.findall(r"\b([A-Z]{2,12}(?:\.NS|\.BO)?|\^[A-Z]{3,10}|[0-9]{6}\.BO)\b", message or "")
    ignore = {
        "NSE", "BSE", "RSI", "SMA", "DMA", "EMA", "MACD", "NAV", "MTM", "INR", "USD",
        "BUY", "SELL", "HOLD", "STOP", "LOSS", "AST", "JSON", "API", "SQL", "PE", "PB", "ROE",
        "AI", "PM", "LLM", "PDF", "CSV", "ETF", "SEBI", "RBI", "GDP", "IPO", "FII", "DII",
        "OK", "US", "UK", "IT", "CEO", "CFO", "FY", "YOY", "QOQ", "ATR", "ADX", "CNC", "MIS",
    }
    found: list[str] = []
    for raw in candidates:
        if raw in ignore:
            continue
        norm = normalize_ticker(raw)
        if norm and norm not in found:
            found.append(norm)
    if not found and default_sym:
        found.append(normalize_ticker(default_sym))
    return found[:3]


@dataclass
class _TurnContext:
    sess: dict[str, Any]
    user_message: str
    active_symbol: str
    active_period: str
    explicit_strategy_confirm: bool = False
    explicit_order_confirm: bool = False
    tool_pills: list[str] = field(default_factory=list)
    ui_actions: list[dict[str, Any]] = field(default_factory=list)
    last_run_detail: dict[str, Any] | None = None

    def add_pill(self, label: str) -> None:
        if label and label not in self.tool_pills:
            self.tool_pills.append(label)


class _ListBacktestStrategiesTool(BaseTool):
    name = "list_backtest_strategies"
    description = "Inspect all built-in and custom saved strategies currently in the Backtest dropdown catalog."
    parameters = {"type": "object", "properties": {}}
    readonly = True

    def __init__(self, ctx: _TurnContext):
        self.ctx = ctx

    def execute(self, **kw: Any) -> str:
        self.ctx.add_pill("Checked catalog")
        return json.dumps({
            "builtin_strategies": BUILTIN_STRATEGIES,
            "custom_strategies": list(load_custom_strategies().keys()),
            "all_strategies": get_all_strategy_descriptions(),
        })


class _DetectAndProposeStrategyTool(BaseTool):
    name = "detect_and_propose_strategy"
    description = (
        "Parse a described/pasted trading strategy, check if it exists in Backtest catalog, "
        "validate rules & AST safety, and store a confirmation-gated proposal WITHOUT saving to disk."
    )
    parameters = {
        "type": "object",
        "properties": {
            "strategy_text": {"type": "string", "description": "Natural language description of the strategy"},
            "name": {"type": "string"},
            "entry_mode": {"type": "string", "enum": ["rsi_trend_pullback", "volume_breakout", "bollinger_reversion", "sma_crossover"]},
            "sma_trend": {"type": "integer"},
            "rsi_buy_below": {"type": "number"},
            "vol_spike_mult": {"type": "number"},
            "breakout_window": {"type": "integer"},
            "stop_loss_pct": {"type": "number"},
        },
        "required": ["strategy_text"],
    }
    readonly = True

    def __init__(self, ctx: _TurnContext):
        self.ctx = ctx

    def execute(self, strategy_text: str = "", **overrides: Any) -> str:
        self.ctx.add_pill("Checked catalog")
        existing = (
            self.ctx.sess["pending_strategy"].get("draft")
            if isinstance(self.ctx.sess.get("pending_strategy"), dict)
            else None
        )
        proposal = _build_strategy_proposal(strategy_text or self.ctx.user_message, existing_draft=existing, overrides=overrides)
        self.ctx.sess["pending_strategy"] = proposal.model_dump()
        self.ctx.add_pill("Prepared strategy proposal")
        return json.dumps({
            "status": "awaiting_confirmation",
            "proposal_id": proposal.proposal_id,
            "slug": proposal.slug,
            "name": proposal.name,
            "already_in_catalog": proposal.already_in_catalog,
            "matching_slug": proposal.matching_slug,
            "entry_rules": proposal.entry_rules,
            "exit_rules": proposal.exit_rules,
            "stop_loss_pct": proposal.stop_loss_pct,
            "parameters": proposal.parameters,
            "ast_safe": proposal.ast_safe,
            "instruction": "Summarize these rules concisely and explicitly ask the user for confirmation before calling register_strategy_to_backtest.",
        })


class _RegisterStrategyTool(BaseTool):
    name = "register_strategy_to_backtest"
    description = (
        "Persist a proposed custom strategy into the Backtest catalog dropdown. "
        "STRICTLY CONFIRMATION-GATED: only call after the user explicitly says to add/save the strategy."
    )
    parameters = {
        "type": "object",
        "properties": {
            "confirmed": {"type": "boolean", "description": "Must be true and match explicit user confirmation"},
        },
        "required": ["confirmed"],
    }

    def __init__(self, ctx: _TurnContext):
        self.ctx = ctx

    def execute(self, confirmed: bool = False, **kw: Any) -> str:
        if not confirmed or not self.ctx.explicit_strategy_confirm:
            return json.dumps({
                "status": "confirmation_required",
                "error": "Refused: User has not explicitly confirmed adding this strategy yet. Ask permission first.",
            })
        pending = self.ctx.sess.get("pending_strategy")
        if not isinstance(pending, dict) or not pending.get("draft"):
            return json.dumps({"status": "error", "error": "No pending strategy proposal found in this thread."})
        saved = save_custom_draft(pending["draft"])
        pending["status"] = "added"
        self.ctx.sess["pending_strategy"] = pending
        self.ctx.add_pill("Added to Backtest")
        self.ctx.ui_actions.append({"type": "select_strategy", "slug": saved["slug"], "strategies": saved["strategies"]})
        return json.dumps({"status": "added", "slug": saved["slug"], "name": saved["name"]})


class _RunBacktestActionTool(BaseTool):
    name = "run_backtest_action"
    description = "Run a deterministic sandbox backtest on a built-in strategy, saved custom strategy, or pending draft strategy."
    parameters = {
        "type": "object",
        "properties": {
            "strategy": {"type": "string", "description": "Strategy slug or 'pending_draft'"},
            "symbol": {"type": "string"},
            "period": {"type": "string", "enum": ["3mo", "6mo", "1y", "2y"]},
            "capital": {"type": "number"},
            "product": {"type": "string", "enum": ["DELIVERY", "INTRADAY"]},
        },
    }
    readonly = True

    def __init__(self, ctx: _TurnContext):
        self.ctx = ctx

    def execute(
        self,
        strategy: str = "pending_draft",
        symbol: str = "",
        period: str = "1y",
        capital: float = 100000.0,
        product: str = "DELIVERY",
        **kw: Any,
    ) -> str:
        sym = normalize_ticker(symbol or self.ctx.active_symbol or "RELIANCE.NS")
        per = period if period in ("3mo", "6mo", "1y", "2y") else "1y"
        prod = "INTRADAY" if str(product).upper() == "INTRADAY" else "DELIVERY"
        pending = self.ctx.sess.get("pending_strategy")
        all_desc = get_all_strategy_descriptions()

        if (strategy == "pending_draft" or strategy not in all_desc) and isinstance(pending, dict) and pending.get("draft"):
            run_id, detail = _execute_draft_sandbox_run(
                pending["draft"], symbol=sym, period=per, product=prod, capital=float(capital or 100000.0)
            )
        else:
            strat_slug = strategy if strategy in all_desc else "momentum"
            custom_spec = load_custom_strategies().get(strat_slug)
            rule_spec = custom_spec.get("rules") if isinstance(custom_spec, dict) else None
            fetch_fn = _ws_override("fetch_market_payload", fetch_market_payload)
            mkt = fetch_fn(sym, period=per, interval="1d")
            bars = mkt.get("bars", []) if isinstance(mkt, dict) else []
            source = str(mkt.get("source") or "cached_bars")
            code = _build_sandbox_backtest_code(
                strat_slug,
                sym,
                per,
                prod,
                float(capital or 100000.0),
                0,
                bars,
                fallback_source=source,
                auto_size=True,
                rule_spec=rule_spec,
            )
            res = json.loads(BacktestTool().execute(code=code, timeout=60))
            run_dir = Path(res["run_dir"]) if res.get("run_dir") else None
            run_id = run_dir.name if run_dir else None
            detail = inspect_run_dir(run_dir) if run_dir and run_dir.exists() else {}

        self.ctx.last_run_detail = detail
        if run_id:
            self.ctx.sess["last_run_id"] = run_id
            self.ctx.ui_actions.append({"type": "backtest_completed", "run_id": run_id, "symbol": sym})
        self.ctx.add_pill(f"Backtested {sym}")
        return json.dumps({"run_id": run_id, "metrics": detail.get("metrics", {})}, default=str)


class _FetchMentionedDataTool(BaseTool):
    name = "fetch_mentioned_data"
    description = "Fetch live OHLCV price/RSI/52W data, stock fundamentals, and Paper Portfolio NAV/cash/positions/audit logs."
    parameters = {
        "type": "object",
        "properties": {
            "symbols": {"type": "array", "items": {"type": "string"}},
            "include_portfolio": {"type": "boolean"},
            "include_audit_log": {"type": "boolean"},
            "period": {"type": "string"},
        },
    }
    readonly = True

    def __init__(self, ctx: _TurnContext):
        self.ctx = ctx

    def execute(
        self,
        symbols: list[str] | None = None,
        include_portfolio: bool = True,
        include_audit_log: bool = False,
        period: str = "6mo",
        **kw: Any,
    ) -> str:
        fetch_fn = _ws_override("fetch_market_payload", fetch_market_payload)
        pe_cls = _chatbot_override("PaperEngine", PaperEngine)

        raw_syms = symbols if symbols is not None else []
        syms = [normalize_ticker(s) for s in raw_syms if s]
        out: dict[str, Any] = {"market": {}, "fundamentals": {}}
        fund_tool = StockFundamentalsTool()
        for s in syms[:3]:
            try:
                raw_m = dict(fetch_fn(s, period=period or "6mo"))
                raw_m.pop("bars", None)
                out["market"][s] = raw_m
            except Exception as exc:
                out["market"][s] = {"error": str(exc)}
            try:
                out["fundamentals"][s] = json.loads(fund_tool.execute(symbol=s))
            except Exception:
                pass
        if include_portfolio:
            pe = pe_cls()
            try:
                pos = pe.get_positions()
                nav = pe.get_nav({p["symbol"]: p["avg_price"] for p in pos})
                out["portfolio"] = {
                    "cash": pe.get_cash(),
                    "positions": pos,
                    "nav": nav,
                    "halted": pe.is_halted(),
                }
                if include_audit_log:
                    out["audit_log"] = (pe.get_audit_log() or [])[-15:]
            finally:
                pe.conn.close()
        self.ctx.add_pill("Fetched market data")
        return json.dumps(out, default=str)


class _WebSearchActionTool(BaseTool):
    name = "web_search_action"
    description = "Search live web for market news, earnings, RBI/macro updates, SEBI tax rules, or external strategy concepts."
    parameters = {
        "type": "object",
        "properties": {"query": {"type": "string"}, "max_results": {"type": "integer"}},
        "required": ["query"],
    }
    readonly = True

    def __init__(self, ctx: _TurnContext):
        self.ctx = ctx

    def execute(self, query: str = "", max_results: int = 5, **kw: Any) -> str:
        self.ctx.add_pill("Web search")
        ws_cls = _chatbot_override("WebSearchTool", WebSearchTool)
        return ws_cls().execute(query=query, max_results=max_results)


class _DraftPaperOrderTool(BaseTool):
    name = "draft_paper_order"
    description = "Preview a paper BUY/SELL order with 2026 Indian taxes & slippage, awaiting explicit user confirmation."
    parameters = {
        "type": "object",
        "properties": {
            "symbol": {"type": "string"},
            "side": {"type": "string", "enum": ["BUY", "SELL"]},
            "qty": {"type": "integer"},
            "price": {"type": "number"},
            "product": {"type": "string", "enum": ["DELIVERY", "INTRADAY"]},
        },
        "required": ["symbol", "side", "qty"],
    }
    readonly = True

    def __init__(self, ctx: _TurnContext):
        self.ctx = ctx

    def execute(self, symbol: str = "", side: str = "BUY", qty: int = 1, price: float = 0.0, product: str = "DELIVERY", **kw: Any) -> str:
        fetch_fn = _ws_override("fetch_market_payload", fetch_market_payload)
        pe_cls = _chatbot_override("PaperEngine", PaperEngine)

        sym = normalize_ticker(symbol or self.ctx.active_symbol)
        s_clean: Literal["BUY", "SELL"] = "SELL" if str(side).upper() == "SELL" else "BUY"
        p_clean: Literal["DELIVERY", "INTRADAY"] = "INTRADAY" if str(product).upper() == "INTRADAY" else "DELIVERY"
        q_int = max(1, int(qty or 1))
        px = float(price or 0.0)
        if px <= 0:
            cached = _latest_cached_prices([sym])
            px = float(cached.get(sym) or 0.0)
        if px <= 0:
            mkt = fetch_fn(sym, period="5d", interval="1d")
            px = float((mkt.get("summary") or {}).get("last_close") or 0.0)
        fees = compute_fees(q_int, px, s_clean, p_clean)
        turnover = round(q_int * px, 2)
        net_impact = round(turnover + fees.total, 2) if s_clean == "BUY" else round(max(0.0, turnover - fees.total), 2)

        pe = pe_cls()
        try:
            cash = pe.get_cash()
            pos = next((x for x in pe.get_positions() if x["symbol"] == sym), None)
            holding_qty = float(pos["qty"]) if pos else 0.0
        finally:
            pe.conn.close()

        proposal = OrderProposalModel(
            proposal_id=f"ord_{uuid.uuid4().hex[:8]}",
            symbol=sym,
            side=s_clean,
            qty=q_int,
            price=px,
            product=p_clean,
            turnover=turnover,
            total_fees=round(fees.total, 2),
            net_cash_impact=net_impact,
            holding_qty=holding_qty,
            cash_available=round(cash, 2),
        )
        self.ctx.sess["pending_order"] = proposal.model_dump()
        self.ctx.add_pill("Drafted paper order")
        return json.dumps({
            "status": "awaiting_confirmation",
            "proposal": proposal.model_dump(),
            "instruction": "Show exact trade cost & tax impact and ask user to click Execute Paper Order to confirm.",
        })


class _SwitchViewTool(BaseTool):
    name = "switch_workstation_view"
    description = "Sync active UI ticker and optionally switch between Terminal, Backtest, Swarm, and Paper Ledger."
    parameters = {
        "type": "object",
        "properties": {
            "symbol": {"type": "string"},
            "view": {"type": "string", "enum": ["research", "trading"]},
            "deck": {"type": "string", "enum": ["live-signal", "backtest", "swarm"]},
        },
    }
    readonly = True

    def __init__(self, ctx: _TurnContext):
        self.ctx = ctx

    def execute(self, symbol: str = "", view: str = "", deck: str = "", **kw: Any) -> str:
        action: dict[str, Any] = {"type": "navigate"}
        if symbol:
            action["symbol"] = normalize_ticker(symbol)
        if view in ("research", "trading"):
            action["view"] = view
        if deck in ("live-signal", "backtest", "swarm"):
            action["deck"] = deck
        self.ctx.ui_actions.append(action)
        self.ctx.add_pill("Prepared UI jump")
        return json.dumps({"queued_ui_action": action})


def _build_assistant_catalog(ctx: _TurnContext) -> ToolCatalog:
    return build_tool_catalog([
        _ListBacktestStrategiesTool(ctx),
        _DetectAndProposeStrategyTool(ctx),
        _RegisterStrategyTool(ctx),
        _RunBacktestActionTool(ctx),
        _FetchMentionedDataTool(ctx),
        _WebSearchActionTool(ctx),
        _DraftPaperOrderTool(ctx),
        _SwitchViewTool(ctx),
        SwarmTool(),
    ])
