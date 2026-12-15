"""Workstation-specific chatbot tools and proposal builders composing core AgentLoop."""
from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from src.core.grounding import merge_evidence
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
    detect_unsupported_indicators,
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
from src.chatbot.store import _chatbot_override, extract_tickers


_OVERRIDABLE_RULE_KEYS = (
    "entry_mode",
    "trend_type",
    "sma_fast",
    "sma_trend",
    "ema_period",
    "atr_period",
    "atr_mult",
    "rsi_period",
    "rsi_buy_op",
    "rsi_buy_below",
    "rsi_buy_above",
    "rsi_sell_op",
    "rsi_sell_above",
    "rsi_sell_below",
    "exit_below_ema",
    "vol_spike_mult",
    "breakout_window",
    "stop_type",
    "stop_loss_pct",
    "stop_atr_mult",
    "take_profit_pct",
)


def _rsi_op_symbol(op: str, fallback: str = "≤") -> str:
    return {"gt": ">", "ge": "≥", "lt": "<", "le": "≤"}.get(op, fallback)


def _build_strategy_proposal(
    message: str,
    existing_draft: dict[str, Any] | None = None,
    overrides: dict[str, Any] | None = None,
) -> StrategyProposalModel:
    draft = _parse_rules_and_committee_from_text(message, existing_draft)
    if overrides:
        rules = dict(draft.get("rules") or {})
        for key in _OVERRIDABLE_RULE_KEYS:
            if overrides.get(key) is not None:
                rules[key] = overrides[key]
        if overrides.get("vol_mult") is not None and overrides.get("vol_spike_mult") is None:
            rules["vol_spike_mult"] = overrides["vol_mult"]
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
    elif not existing_draft and "keltner" not in lower and "atr" not in lower and "ema" not in lower:
        if "donchian" in lower or ("breakout" in lower and "2x" not in lower and "volume spike" not in lower):
            matching_slug = "breakout"
        elif "mean reversion" in lower or ("bollinger" in lower and "stop" not in lower):
            matching_slug = "mean_reversion" if "mean" in lower else "bollinger_bands"
        elif re.search(r"\b(sma\s*20|momentum crossover)\b", lower) and "rsi" not in lower and "stop" not in lower:
            matching_slug = "momentum"

    mode = str(rules.get("entry_mode") or "rsi_trend_pullback")
    trend_type = str(rules.get("trend_type") or "sma")
    sma = int(rules.get("sma_trend") or 50)
    ema_n = int(rules.get("ema_period") or 20)
    atr_n = int(rules.get("atr_period") or 14)
    atr_mult = float(rules.get("atr_mult") or 1.5)
    rsi_n = int(rules.get("rsi_period") or 14)
    rsi_buy_op = str(rules.get("rsi_buy_op") or "le")
    rsi_buy_sym = _rsi_op_symbol(rsi_buy_op, "≤")
    rsi_buy_val = float(rules.get("rsi_buy_above", 55.0) if rsi_buy_op in ("gt", "ge") else rules.get("rsi_buy_below", 40.0))
    rsi_sell_op = str(rules.get("rsi_sell_op") or "ge")
    rsi_sell_sym = _rsi_op_symbol(rsi_sell_op, "≥")
    rsi_sell_val = float(rules.get("rsi_sell_below", 45.0) if rsi_sell_op in ("lt", "le") else rules.get("rsi_sell_above", 65.0))
    exit_below_ema = bool(rules.get("exit_below_ema", mode == "keltner_breakout"))
    vol = float(rules.get("vol_spike_mult") or 1.2)
    bw = int(rules.get("breakout_window") or 20)
    stop_type = str(rules.get("stop_type") or "pct")
    sl = float(rules.get("stop_loss_pct") or 2.0)
    sl_atr = float(rules.get("stop_atr_mult") or 2.0)
    unsupported = detect_unsupported_indicators(message)

    if mode == "keltner_breakout":
        entry_rules = [
            f"Close > Upper Keltner({ema_n} EMA + {atr_mult:g} × ATR({atr_n}))",
            f"RSI({rsi_n}) {rsi_buy_sym} {rsi_buy_val:g}",
            f"Volume >= {vol:g}x 20D avg",
        ]
        indicators = [f"EMA({ema_n})", f"ATR({atr_n})", f"Keltner({ema_n},{atr_mult:g})", f"RSI({rsi_n})", "VolumeRatio(20)"]
    elif mode == "volume_breakout":
        entry_rules = [
            f"Close breaks above {bw}-bar rolling high",
            f"Volume >= {vol:g}x 20-bar average volume",
            f"Price trades above {sma}-DMA trend filter",
        ]
        indicators = [f"Donchian({bw})", "VolumeRatio(20)", f"SMA({sma})"]
    elif mode == "bollinger_reversion":
        entry_rules = [
            f"Close <= 20-bar lower Bollinger Band with RSI({rsi_n}) {rsi_buy_sym} {rsi_buy_val:g}",
            f"Confirmed above {sma}-DMA baseline",
        ]
        indicators = ["BollingerBands(20,2)", f"RSI({rsi_n})", f"SMA({sma})"]
    elif mode == "sma_crossover":
        entry_rules = [
            f"SMA(20) crosses above {sma}-DMA with positive volume expansion",
        ]
        indicators = ["SMA(20)", f"SMA({sma})"]
    else:
        trend_lbl = f"{ema_n}-EMA" if trend_type == "ema" else f"{sma}-DMA"
        entry_rules = [
            f"Price closes above {trend_lbl} trend filter",
            f"RSI({rsi_n}) {rsi_buy_sym} {rsi_buy_val:g}",
        ]
        if vol > 1.0:
            entry_rules.append(f"Volume >= {vol:g}x 20D avg")
        indicators = [f"EMA({ema_n})" if trend_type == "ema" else f"SMA({sma})", f"RSI({rsi_n})"]

    exit_trend = f"{ema_n}-EMA" if (mode == "keltner_breakout" or exit_below_ema or trend_type == "ema") else f"{sma}-DMA"
    sl_desc = (
        f"ATR Stop-Loss: Entry - {sl_atr:g} × ATR({atr_n})"
        if stop_type == "atr"
        else f"Hard stop-loss exit at -{sl:.2f}% from entry"
    )
    exit_rules = [
        f"Close falls below {exit_trend} or RSI({rsi_n}) {rsi_sell_sym} {rsi_sell_val:g}",
        sl_desc,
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
        unsupported_indicators=unsupported,
        parameters=rules,
        already_in_catalog=bool(matching_slug),
        matching_slug=matching_slug,
        ast_safe=bool(validated.get("ast_safe", True)),
        ast_violations=list(validated.get("ast_violations") or []),
        draft=validated,
        status="awaiting_confirmation",
    )


def _is_explicit_strategy_confirmation(message: str) -> bool:
    return bool(re.fullmatch(
        r"(?:(?:yes|confirm)[, ]+)?(?:please )?(?:save|add|register) "
        r"(?:it|(?:(?:this|the) )?strategy)(?: to (?:the )?backtest)?[.!]*",
        " ".join(message.lower().split()),
    ))


def _is_explicit_order_confirmation(message: str) -> bool:
    return bool(re.fullmatch(
        r"(?:yes[, ]+)?(?:confirm|execute|place) (?:the )?(?:order|trade)[.!]*",
        " ".join(message.lower().split()),
    ))


_extract_tickers = extract_tickers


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
    evidence: dict[str, Any] = field(default_factory=dict)
    events: list[dict] = field(default_factory=list)

    def add_pill(self, label: str) -> None:
        if label and label not in self.tool_pills:
            self.tool_pills.append(label)


class _ListBacktestStrategiesTool(BaseTool):
    parallel_safe = False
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
            "entry_mode": {
                "type": "string",
                "enum": ["rsi_trend_pullback", "volume_breakout", "bollinger_reversion", "sma_crossover", "keltner_breakout"],
            },
            "trend_type": {"type": "string", "enum": ["sma", "ema"]},
            "sma_trend": {"type": "integer"},
            "ema_period": {"type": "integer"},
            "atr_period": {"type": "integer"},
            "atr_mult": {"type": "number"},
            "rsi_period": {"type": "integer"},
            "rsi_buy_op": {"type": "string", "enum": ["lt", "le", "gt", "ge"]},
            "rsi_buy_below": {"type": "number"},
            "rsi_buy_above": {"type": "number"},
            "rsi_sell_op": {"type": "string", "enum": ["lt", "le", "gt", "ge"]},
            "rsi_sell_below": {"type": "number"},
            "rsi_sell_above": {"type": "number"},
            "exit_below_ema": {"type": "boolean"},
            "vol_spike_mult": {"type": "number"},
            "vol_mult": {"type": "number"},
            "breakout_window": {"type": "integer"},
            "stop_type": {"type": "string", "enum": ["pct", "atr"]},
            "stop_loss_pct": {"type": "number"},
            "stop_atr_mult": {"type": "number"},
        },
        "required": ["strategy_text"],
    }
    readonly = False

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
        if proposal.unsupported_indicators:
            instr = (
                f"Warn the user clearly that these indicators are not natively supported and were approximated: "
                f"{', '.join(proposal.unsupported_indicators)}. Summarize the rules and ask before registering."
            )
        else:
            instr = (
                "All requested indicators are natively supported (no engine mismatch). "
                "Summarize these exact entry, exit, stop-loss, and parameter values concisely and ask the user for confirmation "
                "before calling register_strategy_to_backtest."
            )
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
            "indicators": proposal.indicators,
            "unsupported_indicators": proposal.unsupported_indicators,
            "parameters": proposal.parameters,
            "ast_safe": proposal.ast_safe,
            "instruction": instr,
        })


class _RegisterStrategyTool(BaseTool):
    readonly = False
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
        if not isinstance(pending, dict) or pending.get("status") != "awaiting_confirmation" or not pending.get("draft"):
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
    readonly = False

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


def _format_ddmmyyyy(date_val: str) -> str:
    raw = str(date_val or "").strip()
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", raw)
    if not m:
        return raw[:10]
    return f"{m.group(3)}/{m.group(2)}/{m.group(1)}"


INDIAN_MARKET_INDICES: tuple[str, ...] = ("^NSEI", "^BSESN", "^NSEBANK", "^INDIAVIX")


class _FetchMentionedDataTool(BaseTool):
    parallel_safe = False
    name = "fetch_mentioned_data"
    description = (
        "Fetch live OHLCV price/RSI/52W data, stock fundamentals, and Paper Portfolio NAV/cash/positions/audit logs. "
        "Set market_overview=true for broad Indian market queries to fetch ^NSEI, ^BSESN, ^NSEBANK, and ^INDIAVIX in one call."
    )
    parameters = {
        "type": "object",
        "properties": {
            "symbols": {"type": "array", "items": {"type": "string"}},
            "market_overview": {"type": "boolean", "description": "Fetch NIFTY 50, SENSEX, BANKNIFTY, and INDIA VIX snapshot in one call."},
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
        market_overview: bool = False,
        include_portfolio: bool = True,
        include_audit_log: bool = False,
        period: str = "6mo",
        **kw: Any,
    ) -> str:
        fetch_fn = _ws_override("fetch_market_payload", fetch_market_payload)
        pe_cls = _chatbot_override("PaperEngine", PaperEngine)

        raw_syms = symbols if symbols is not None else []
        syms = [normalize_ticker(s) for s in raw_syms if s]
        if market_overview:
            for idx_sym in INDIAN_MARKET_INDICES:
                if idx_sym not in syms:
                    syms.append(idx_sym)
        max_syms = 4 if market_overview else 3

        fetch_period = "1mo" if (market_overview and period == "6mo") else (period or "1mo")
        out: dict[str, Any] = {"market": {}, "fundamentals": {}}
        fund_tool = StockFundamentalsTool()
        for s in syms[:max_syms]:
            try:
                raw_m = dict(fetch_fn(s, period=fetch_period, refresh=True))
                bars = raw_m.pop("bars", None) or []
                latest_bar = bars[-1] if isinstance(bars, list) and bars else {}
                prev_bar = bars[-2] if isinstance(bars, list) and len(bars) >= 2 else {}
                summ = dict(raw_m.get("summary") or {})

                bar_date = _format_ddmmyyyy(str(latest_bar.get("date") or raw_m.get("end_date") or ""))
                close_val = float(latest_bar["close"]) if latest_bar.get("close") is not None else (
                    float(summ["last_close"]) if summ.get("last_close") is not None else None
                )
                open_val = float(latest_bar["open"]) if latest_bar.get("open") is not None else summ.get("open")
                high_val = float(latest_bar["high"]) if latest_bar.get("high") is not None else summ.get("high")
                low_val = float(latest_bar["low"]) if latest_bar.get("low") is not None else summ.get("low")

                prev_close_val: float | None
                if prev_bar.get("close") is not None:
                    prev_close_val = float(prev_bar["close"])
                elif summ.get("prev_close") is not None:
                    prev_close_val = float(summ["prev_close"])
                else:
                    prev_close_val = close_val

                change_val: Any
                change_pct_val: Any
                if close_val is not None and prev_close_val is not None:
                    change_val = round(close_val - prev_close_val, 2)
                    change_pct_val = round((change_val / prev_close_val) * 100.0, 2) if prev_close_val else 0.0
                else:
                    change_val = summ.get("day_change")
                    change_pct_val = summ.get("day_change_pct")

                quote_fields: dict[str, Any] = {
                    "bar_date": bar_date or None,
                    "open": round(open_val, 2) if isinstance(open_val, (int, float)) else open_val,
                    "high": round(high_val, 2) if isinstance(high_val, (int, float)) else high_val,
                    "low": round(low_val, 2) if isinstance(low_val, (int, float)) else low_val,
                    "close": round(close_val, 2) if isinstance(close_val, (int, float)) else close_val,
                    "prev_close": round(prev_close_val, 2) if isinstance(prev_close_val, (int, float)) else prev_close_val,
                    "change": change_val,
                    "change_pct": change_pct_val,
                }
                for k, v in quote_fields.items():
                    if v is not None:
                        summ[k] = v
                        raw_m[k] = v
                raw_m["summary"] = summ
                out["market"][s] = raw_m
            except Exception as exc:
                out["market"][s] = {"error": str(exc)}
            if not s.startswith("^"):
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
        merge_evidence(self.ctx.evidence, out)
        self.ctx.add_pill("Fetched market overview" if market_overview else "Fetched market data")
        return json.dumps(out, default=str)


class _WebSearchActionTool(BaseTool):
    parallel_safe = False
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
    readonly = False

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
    readonly = False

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
