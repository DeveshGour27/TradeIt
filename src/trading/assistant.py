"""Unified Agentic Workstation Chatbot backed by SQLite threads, Pydantic specs,
explicit user-confirmation gates, and deterministic TradeIt tools."""
from __future__ import annotations

import json
import re
import sqlite3
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from src.agent.loop import AgentLoop
from src.core.grounding import verify_report
from src.providers.gateway import FreeTierGateway
from src.tools.backtest import BacktestTool
from src.tools.base import BaseTool, ToolCatalog
from src.tools.stock_fundamentals import StockFundamentalsTool
from src.tools.swarm import SwarmTool
from src.tools.web_search import WebSearchTool
from src.trading.indian_fees import compute_fees
from src.trading.paper_engine import PaperEngine
from src.trading.strategy_builder import (
    BUILTIN_STRATEGIES,
    _analyze_run_deterministically,
    _parse_rules_and_committee_from_text,
    _slugify,
    get_all_strategy_descriptions,
    load_custom_strategies,
    save_custom_draft,
    validate_custom_draft,
)
from src.trading.ticker import normalize as normalize_ticker

ASSISTANT_DB_PATH = Path("data/assistant_chats.db")


class StrategyProposalModel(BaseModel):
    """Pydantic-validated custom strategy proposal awaiting explicit confirmation."""

    proposal_id: str
    slug: str
    name: str
    description: str
    entry_rules: list[str] = Field(default_factory=list)
    exit_rules: list[str] = Field(default_factory=list)
    stop_loss_pct: float = Field(default=2.0, ge=0.1, le=50.0)
    indicators: list[str] = Field(default_factory=list)
    parameters: dict[str, Any] = Field(default_factory=dict)
    already_in_catalog: bool = False
    matching_slug: str | None = None
    ast_safe: bool = True
    ast_violations: list[str] = Field(default_factory=list)
    draft: dict[str, Any] = Field(default_factory=dict)
    status: Literal["awaiting_confirmation", "added", "dismissed"] = "awaiting_confirmation"


class OrderProposalModel(BaseModel):
    """Pydantic-validated paper order draft awaiting explicit user confirmation."""

    proposal_id: str
    symbol: str
    side: Literal["BUY", "SELL"]
    qty: int = Field(gt=0)
    price: float = Field(ge=0.0)
    product: Literal["DELIVERY", "INTRADAY"] = "DELIVERY"
    turnover: float
    total_fees: float
    net_cash_impact: float
    holding_qty: float = 0.0
    cash_available: float = 0.0
    status: Literal["awaiting_confirmation", "executed", "dismissed"] = "awaiting_confirmation"


def _db_conn() -> sqlite3.Connection:
    ASSISTANT_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(ASSISTANT_DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute(
        """CREATE TABLE IF NOT EXISTS assistant_threads (
            session_id TEXT PRIMARY KEY,
            title TEXT,
            symbol TEXT,
            period TEXT,
            messages_json TEXT,
            pending_strategy_json TEXT,
            pending_order_json TEXT,
            last_run_id TEXT,
            created_at REAL,
            updated_at REAL
        )"""
    )
    conn.commit()
    return conn


def _derive_title(sess: dict[str, Any]) -> str:
    pending = sess.get("pending_strategy")
    if isinstance(pending, dict) and pending.get("name"):
        return f"{pending['name']}"[:48]
    for m in sess.get("messages") or []:
        if isinstance(m, dict) and m.get("role") == "user":
            txt = str(m.get("content") or "").strip()
            if txt:
                return (txt[:44] + "…") if len(txt) > 44 else txt
    return f"Chat {str(sess.get('session_id') or '')[:8]}"


def _row_to_thread(row: sqlite3.Row) -> dict[str, Any]:
    def _loads(raw: Any, fallback: Any) -> Any:
        try:
            return json.loads(raw) if raw else fallback
        except Exception:
            return fallback

    return {
        "session_id": str(row["session_id"]),
        "title": str(row["title"] or ""),
        "symbol": str(row["symbol"] or "RELIANCE.NS"),
        "period": str(row["period"] or "6mo"),
        "messages": _loads(row["messages_json"], []),
        "pending_strategy": _loads(row["pending_strategy_json"], None),
        "pending_order": _loads(row["pending_order_json"], None),
        "last_run_id": row["last_run_id"],
        "created_at": float(row["created_at"] or time.time()),
        "updated_at": float(row["updated_at"] or time.time()),
    }


def persist_assistant_thread(sess: dict[str, Any]) -> None:
    sid = str(sess.get("session_id") or "").strip()
    if not sid:
        return
    now = time.time()
    sess.setdefault("created_at", now)
    sess["updated_at"] = now
    if not sess.get("title") or str(sess.get("title", "")).startswith("Chat "):
        sess["title"] = _derive_title(sess)
    conn = _db_conn()
    try:
        with conn:
            conn.execute(
                """INSERT OR REPLACE INTO assistant_threads
                   (session_id, title, symbol, period, messages_json, pending_strategy_json, pending_order_json, last_run_id, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    sid,
                    str(sess.get("title") or sid),
                    str(sess.get("symbol") or "RELIANCE.NS"),
                    str(sess.get("period") or "6mo"),
                    json.dumps(sess.get("messages") or [], default=str),
                    json.dumps(sess.get("pending_strategy"), default=str) if sess.get("pending_strategy") else None,
                    json.dumps(sess.get("pending_order"), default=str) if sess.get("pending_order") else None,
                    sess.get("last_run_id"),
                    float(sess.get("created_at") or now),
                    float(sess.get("updated_at") or now),
                ),
            )
    finally:
        conn.close()


def list_assistant_threads(limit: int = 30) -> list[dict[str, Any]]:
    conn = _db_conn()
    try:
        rows = conn.execute(
            "SELECT * FROM assistant_threads ORDER BY updated_at DESC LIMIT ?",
            (int(limit),),
        ).fetchall()
    finally:
        conn.close()
    out: list[dict[str, Any]] = []
    for row in rows:
        sess = _row_to_thread(row)
        msgs = sess.get("messages") or []
        if not msgs:
            continue
        out.append({
            "session_id": sess["session_id"],
            "title": sess["title"] or _derive_title(sess),
            "symbol": sess["symbol"],
            "period": sess["period"],
            "message_count": len(msgs),
            "has_pending_strategy": bool(
                isinstance(sess.get("pending_strategy"), dict)
                and sess["pending_strategy"].get("status") == "awaiting_confirmation"
            ),
            "created_at": sess["created_at"],
            "updated_at": sess["updated_at"],
        })
    return out


def get_assistant_thread(session_id: str) -> dict[str, Any] | None:
    sid = (session_id or "").strip()
    if not sid:
        return None
    conn = _db_conn()
    try:
        row = conn.execute("SELECT * FROM assistant_threads WHERE session_id=?", (sid,)).fetchone()
    finally:
        conn.close()
    return _row_to_thread(row) if row else None


def get_or_create_assistant_thread(session_id: str | None = None, symbol: str = "RELIANCE.NS", period: str = "6mo") -> dict[str, Any]:
    sid = (session_id or "").strip() or f"chat_{uuid.uuid4().hex[:10]}"
    existing = get_assistant_thread(sid)
    if existing is not None:
        return existing
    now = time.time()
    return {
        "session_id": sid,
        "title": "",
        "symbol": normalize_ticker(symbol or "RELIANCE.NS"),
        "period": period or "6mo",
        "messages": [],
        "pending_strategy": None,
        "pending_order": None,
        "last_run_id": None,
        "created_at": now,
        "updated_at": now,
    }


def create_new_assistant_thread(symbol: str = "RELIANCE.NS", period: str = "6mo") -> dict[str, Any]:
    sess = get_or_create_assistant_thread(None, symbol=symbol, period=period)
    sess["title"] = "New Chat"
    persist_assistant_thread(sess)
    return sess


def rename_assistant_thread(session_id: str, title: str) -> dict[str, Any] | None:
    sess = get_assistant_thread(session_id)
    clean = (title or "").strip()[:80]
    if not sess or not clean:
        return None
    sess["title"] = clean
    persist_assistant_thread(sess)
    return sess


def delete_assistant_thread(session_id: str) -> dict[str, Any]:
    sid = (session_id or "").strip()
    conn = _db_conn()
    try:
        with conn:
            cur = conn.execute("DELETE FROM assistant_threads WHERE session_id=?", (sid,))
            deleted = cur.rowcount > 0
    finally:
        conn.close()
    return {"status": "deleted" if deleted else "not_found", "session_id": sid, "threads": list_assistant_threads()}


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
        from src.api_workstation import (
            _build_sandbox_backtest_code,
            _execute_draft_sandbox_run,
            fetch_market_payload,
            inspect_run_dir,
        )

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
            mkt = fetch_market_payload(sym, period=per, interval="1d")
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
        from src.api_workstation import fetch_market_payload

        raw_syms = symbols if symbols is not None else []
        syms = [normalize_ticker(s) for s in raw_syms if s]
        out: dict[str, Any] = {"market": {}, "fundamentals": {}}
        fund_tool = StockFundamentalsTool()
        for s in syms[:3]:
            try:
                raw_m = dict(fetch_market_payload(s, period=period or "6mo"))
                raw_m.pop("bars", None)
                out["market"][s] = raw_m
            except Exception as exc:
                out["market"][s] = {"error": str(exc)}
            try:
                out["fundamentals"][s] = json.loads(fund_tool.execute(symbol=s))
            except Exception:
                pass
        if include_portfolio:
            pe = PaperEngine()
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
        return WebSearchTool().execute(query=query, max_results=max_results)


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
        from src.api_workstation import _latest_cached_prices, fetch_market_payload

        sym = normalize_ticker(symbol or self.ctx.active_symbol)
        s_clean: Literal["BUY", "SELL"] = "SELL" if str(side).upper() == "SELL" else "BUY"
        p_clean: Literal["DELIVERY", "INTRADAY"] = "INTRADAY" if str(product).upper() == "INTRADAY" else "DELIVERY"
        q_int = max(1, int(qty or 1))
        px = float(price or 0.0)
        if px <= 0:
            cached = _latest_cached_prices([sym])
            px = float(cached.get(sym) or 0.0)
        if px <= 0:
            mkt = fetch_market_payload(sym, period="5d", interval="1d")
            px = float((mkt.get("summary") or {}).get("last_close") or 0.0)
        fees = compute_fees(q_int, px, s_clean, p_clean)
        turnover = round(q_int * px, 2)
        net_impact = round(turnover + fees.total, 2) if s_clean == "BUY" else round(max(0.0, turnover - fees.total), 2)

        pe = PaperEngine()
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


class _SwitchWorkstationViewTool(BaseTool):
    name = "switch_workstation_view"
    description = "Instruct the UI to switch active stock symbol, view (research/trading), or analytical tab."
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
    cat = ToolCatalog()
    for tool in (
        _ListBacktestStrategiesTool(ctx),
        _DetectAndProposeStrategyTool(ctx),
        _RegisterStrategyTool(ctx),
        _RunBacktestActionTool(ctx),
        _FetchMentionedDataTool(ctx),
        _WebSearchActionTool(ctx),
        _DraftPaperOrderTool(ctx),
        _SwitchWorkstationViewTool(ctx),
        SwarmTool(),
    ):
        cat.register(tool)
    return cat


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
    if re.search(r"\b(create|draft|propose|make|strategy|rsi|sma|dma|breakout|bollinger|stop[- ]?loss|volume spike)\b", low):
        res = json.loads(_DetectAndProposeStrategyTool(ctx).execute(strategy_text=msg))
        if res.get("already_in_catalog") and res.get("matching_slug"):
            return (
                f"An equivalent strategy (`{res['matching_slug']}`) already exists in your Backtest catalog. "
                f"You can still customize parameters or click **Add to Backtest** below to save a custom variant."
            )
        return (
            f"### Proposed Strategy: {res['name']}\n"
            f"- **Entry:** {'; '.join(res['entry_rules'])}\n"
            f"- **Exit:** {'; '.join(res['exit_rules'])}\n"
            f"- **Stop-Loss:** {res['stop_loss_pct']}%\n"
            f"- **Parameters:** SMA {res['parameters'].get('sma_trend')}, RSI <= {res['parameters'].get('rsi_buy_below')}, "
            f"Vol >= {res['parameters'].get('vol_spike_mult')}x\n\n"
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

    # 6. Web search for news / macro
    if re.search(r"\b(news|earnings|headline|why did|rbi|fed|sebi|budget|catalyst|today|latest)\b", low):
        raw = json.loads(_WebSearchActionTool(ctx).execute(query=msg, max_results=4))
        if isinstance(raw, list) and raw:
            lines = [f"- **{r.get('title')}** — {str(r.get('snippet') or '')[:140]}" for r in raw[:4]]
            return "### Live Web Research\n" + "\n".join(lines)

    # 7. Fetch mentioned stock / portfolio data & deliver unbounded trading/general summary
    syms = _extract_tickers(msg)
    wants_portfolio = bool(
        re.search(r"\b(portfolio|cash|nav|position|holding|drawdown|risk|audit|fee|ledger|exposure)\b", low)
    )
    if syms or wants_portfolio:
        fetched = json.loads(
            _FetchMentionedDataTool(ctx).execute(
                symbols=syms,
                include_portfolio=True,
                include_audit_log="audit" in low or "fee" in low,
            )
        )
        parts: list[str] = []
        for sym, mkt in (fetched.get("market") or {}).items():
            summ = mkt.get("summary") or {}
            if summ.get("last_close") is not None:
                parts.append(
                    f"**{sym}** sits at **₹{summ['last_close']}** (`{summ.get('day_change_pct', 0):+.2f}%` 1D) "
                    f"with RSI(14) `{summ.get('latest_rsi14', '--')}` and period range "
                    f"`₹{summ.get('period_low', '--')} – ₹{summ.get('period_high', '--')}`."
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
    gw = FreeTierGateway()
    has_live_key = any(getattr(p, "api_key", None) for p in getattr(gw, "providers", []))

    reply_text = ""
    if has_live_key and not (
        (ctx.explicit_strategy_confirm and isinstance(sess.get("pending_strategy"), dict))
        or (ctx.explicit_order_confirm and isinstance(sess.get("pending_order"), dict))
    ):
        pe = PaperEngine()
        try:
            pos_list = pe.get_positions()
            cash_val = pe.get_cash()
            nav_val = pe.get_nav({p["symbol"]: p["avg_price"] for p in pos_list})
        finally:
            pe.conn.close()

        pending_info = ""
        if isinstance(sess.get("pending_strategy"), dict) and sess["pending_strategy"].get("status") == "awaiting_confirmation":
            pending_info = f"Pending strategy awaiting confirmation: {sess['pending_strategy']['name']} (slug={sess['pending_strategy']['slug']}). "
        sys_context = (
            f"[Workstation State] Paper Portfolio NAV: ₹{nav_val['total_nav']:,.2f} | "
            f"Cash: ₹{cash_val:,.2f} | Open Positions: {len(pos_list)} | "
            f"Strategies in Backtest catalog: {list(get_all_strategy_descriptions().keys())}. {pending_info}\n"
            f"Guidelines: You are TradeIt's global, unbounded quantitative analyst & workstation agent. "
            f"Do NOT restrict or tie your answers to any single UI symbol. Answer general finance/trading questions freely, "
            f"fetch/analyze any ticker(s) mentioned by the user, run backtests, search the web, inspect portfolio/fees, "
            f"or draft strategies/orders. Be sharp, concise, and risk-aware. "
            f"NEVER call register_strategy_to_backtest unless user explicitly confirmed adding it."
        )
        loop = AgentLoop(catalog, gw, max_iterations=6)
        history = [{"role": m["role"], "content": str(m.get("content") or "")} for m in sess["messages"][-8:-1]]
        res = loop.run(clean_msg, history=history, session_id=sess["session_id"], system_prompt=sys_context)
        model_used = str((res.get("llm_usage") or {}).get("model") or "")
        if model_used != "mock" and res.get("content"):
            reply_text = str(res["content"])

    if not reply_text:
        reply_text = _deterministic_fallback_turn(ctx)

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
        return {"status": "dismissed", "session_id": sess["session_id"], "threads": list_assistant_threads()}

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
        pe = PaperEngine()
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
            "messages": sess["messages"],
            "threads": list_assistant_threads(),
        }

    raise ValueError(f"Unsupported action_type '{action_type}'")
