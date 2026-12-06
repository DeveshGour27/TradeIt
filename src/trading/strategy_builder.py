"""Conversational Strategy Builder & Analyst with AST-scrubbed code generation,
Swarm preset authoring, deterministic sandbox backtesting, and fail-closed grounding."""
from __future__ import annotations

import json
import re
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any

import yaml

from src.core.grounding import verify_report
from src.core.sandbox import scrub
from src.providers.gateway import FreeTierGateway
from src.trading.ticker import normalize as normalize_ticker

STRATEGIES_DIR = Path("strategies")
CUSTOM_REGISTRY_PATH = STRATEGIES_DIR / "custom_registry.json"
SWARM_PRESETS_DIR = Path("src/swarm/presets")
THREADS_DB_PATH = Path("data/builder_threads.db")

BUILTIN_STRATEGIES: dict[str, str] = {
    "momentum": "Momentum Crossover (SMA 20/50 + Volume)",
    "mean_reversion": "Mean Reversion (RSI 14 + Bollinger Bounce)",
    "breakout": "Donchian Breakout (20-Bar High/Low + Volume Surge)",
    "bollinger_bands": "Bollinger Volatility Reversion (BandWidth + RSI)",
}

_SESSIONS: dict[str, dict[str, Any]] = {}
_MAX_SESSIONS = 100


def _slugify(text: str, default: str = "custom_strategy") -> str:
    raw = re.sub(r"[^a-zA-Z0-9]+", "_", (text or "").strip().lower()).strip("_")
    if not raw:
        raw = default
    if raw[0].isdigit():
        raw = f"strat_{raw}"
    return raw[:42]


def load_custom_strategies() -> dict[str, dict[str, Any]]:
    """Load persisted custom strategy definitions from custom_registry.json."""
    if not CUSTOM_REGISTRY_PATH.exists():
        return {}
    try:
        data = json.loads(CUSTOM_REGISTRY_PATH.read_text())
        if isinstance(data, dict):
            return {str(k): v for k, v in data.items() if isinstance(v, dict)}
    except Exception:
        pass
    return {}


def _save_custom_registry(registry: dict[str, dict[str, Any]]) -> None:
    STRATEGIES_DIR.mkdir(parents=True, exist_ok=True)
    CUSTOM_REGISTRY_PATH.write_text(json.dumps(registry, indent=2, default=str))


def get_all_strategy_descriptions() -> dict[str, str]:
    """Return built-in + custom saved strategy names for dropdowns & /api/runs."""
    out = dict(BUILTIN_STRATEGIES)
    for slug, meta in load_custom_strategies().items():
        label = str(meta.get("name") or slug)
        desc = str(meta.get("description") or "").strip()
        out[slug] = f"{label} — {desc}" if desc else label
    return out


def default_rule_spec() -> dict[str, Any]:
    return {
        "entry_mode": "rsi_trend_pullback",
        "trend_type": "sma",
        "sma_fast": 20,
        "sma_trend": 50,
        "ema_period": 20,
        "atr_period": 14,
        "atr_mult": 1.5,
        "rsi_period": 14,
        "rsi_buy_op": "le",
        "rsi_buy_below": 40.0,
        "rsi_buy_above": 55.0,
        "rsi_sell_op": "ge",
        "rsi_sell_above": 65.0,
        "rsi_sell_below": 45.0,
        "exit_below_ema": False,
        "vol_spike_mult": 1.2,
        "breakout_window": 20,
        "stop_type": "pct",
        "stop_loss_pct": 2.0,
        "stop_atr_mult": 2.0,
        "take_profit_pct": 0.0,
    }


def generate_strategy_python(slug: str, name: str, description: str, rules: dict[str, Any]) -> str:
    """Generate clean, AST-scrub-safe Python strategy module compatible with strategies/."""
    r = {**default_rule_spec(), **(rules or {})}
    safe_name = name.replace('"', "'")
    safe_desc = description.replace('"', "'")
    return f'''"""Custom Strategy: {safe_name} — {safe_desc}"""
import math
import yfinance as yf
import pandas as pd
import numpy as np
from indian_fees import compute_fees

STRATEGY_SLUG = {json.dumps(slug)}
RULE_SPEC = {repr(r)}


def _cmp_series(series: Any, op: str, threshold: float) -> Any:
    """Compare a numeric pandas Series against threshold using string operator."""
    if op == "gt":
        return series > threshold
    if op == "ge":
        return series >= threshold
    if op == "lt":
        return series < threshold
    return series <= threshold


def compute_signals(df: pd.DataFrame) -> pd.DataFrame:
    """Attach technical indicators and boolean buy_sig / sell_sig columns."""
    out = df.copy()
    closes = out["Close"].astype(float)
    highs = out["High"].astype(float)
    lows = out["Low"].astype(float)
    vols = out["Volume"].astype(float)

    sma_fast_n = int(RULE_SPEC.get("sma_fast", 20))
    sma_trend_n = int(RULE_SPEC.get("sma_trend", 50))
    ema_n = int(RULE_SPEC.get("ema_period", 20))
    atr_n = int(RULE_SPEC.get("atr_period", 14))
    atr_mult = float(RULE_SPEC.get("atr_mult", 1.5))
    rsi_n = int(RULE_SPEC.get("rsi_period", 14))
    brk_n = int(RULE_SPEC.get("breakout_window", 20))

    delta = closes.diff()
    gain = delta.where(delta > 0, 0.0).rolling(rsi_n).mean()
    loss = (-delta.where(delta < 0, 0.0)).rolling(rsi_n).mean()
    rs = gain / loss.replace(0, np.nan)
    out["rsi"] = 100.0 - (100.0 / (1.0 + rs))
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

    mode = str(RULE_SPEC.get("entry_mode", "rsi_trend_pullback"))
    trend_series = out["ema"] if str(RULE_SPEC.get("trend_type", "sma")) == "ema" else out["sma_trend"]
    rsi_buy_op = str(RULE_SPEC.get("rsi_buy_op", "le"))
    rsi_buy_val = float(RULE_SPEC.get("rsi_buy_above", 55.0) if rsi_buy_op in ("gt", "ge") else RULE_SPEC.get("rsi_buy_below", 40.0))
    rsi_sell_op = str(RULE_SPEC.get("rsi_sell_op", "ge"))
    rsi_sell_val = float(RULE_SPEC.get("rsi_sell_below", 45.0) if rsi_sell_op in ("lt", "le") else RULE_SPEC.get("rsi_sell_above", 65.0))
    vol_mult = float(RULE_SPEC.get("vol_spike_mult", 1.2))
    exit_below_ema = bool(RULE_SPEC.get("exit_below_ema", mode == "keltner_breakout"))

    rsi_buy_cond = _cmp_series(out["rsi"], rsi_buy_op, rsi_buy_val)
    rsi_sell_cond = _cmp_series(out["rsi"], rsi_sell_op, rsi_sell_val)

    if mode == "keltner_breakout":
        out["buy_sig"] = (closes > out["kc_up"]) & rsi_buy_cond & (out["vol_ratio"] >= vol_mult)
        out["sell_sig"] = ((closes < out["ema"]) if exit_below_ema else False) | rsi_sell_cond
    elif mode == "volume_breakout":
        out["buy_sig"] = (closes > out["don_hi"]) & (out["vol_ratio"] >= vol_mult)
        out["sell_sig"] = (closes < out["don_lo"]) | (closes < out["sma_fast"])
    elif mode == "sma_crossover":
        out["buy_sig"] = (out["sma_fast"] > out["sma_trend"]) & (out["vol_ratio"] >= vol_mult)
        out["sell_sig"] = out["sma_fast"] < out["sma_trend"]
    else:
        out["buy_sig"] = (
            (closes > trend_series)
            & rsi_buy_cond
            & (out["vol_ratio"].fillna(1.0) >= min(vol_mult, 1.0))
        )
        out["sell_sig"] = rsi_sell_cond | (closes < trend_series * 0.985)
    return out


def run_backtest(symbol: str = "RELIANCE.NS", period: str = "1y", capital: float = 100000.0):
    """Run sandbox backtest with 2026 Indian statutory fee model."""
    df = yf.Ticker(symbol).history(period=period, interval="1d")
    if df is None or df.empty:
        return {{"strategy": STRATEGY_SLUG, "symbol": symbol, "error": "no data"}}
    sig_df = compute_signals(df)
    stop_type = str(RULE_SPEC.get("stop_type", "pct"))
    stop_pct = float(RULE_SPEC.get("stop_loss_pct", 0.0))
    stop_atr_mult = float(RULE_SPEC.get("stop_atr_mult", 2.0))
    tp_pct = float(RULE_SPEC.get("take_profit_pct", 0.0))

    cash = float(capital)
    pos_qty = 0
    entry_px = 0.0
    entry_atr = 0.0
    entry_fees = 0.0
    total_fees = 0.0
    trades = []
    for dt, row in sig_df.iterrows():
        px = float(row["Close"])
        dt_str = str(dt.date() if hasattr(dt, "date") else dt)
        if pos_qty == 0 and bool(row["buy_sig"]):
            qty = int((cash * 0.98) // (px * 1.005))
            if qty > 0:
                fb = compute_fees(qty, px, "BUY", "DELIVERY")
                exec_px = px * 1.0005
                cost = qty * exec_px + fb.total
                if cost <= cash:
                    cash -= cost
                    pos_qty = qty
                    entry_px = exec_px
                    raw_atr = row["atr"] if "atr" in row else 0.0
                    entry_atr = float(raw_atr) if pd.notna(raw_atr) else 0.0
                    entry_fees = fb.total
                    total_fees += fb.total
                    trades.append({{"date": dt_str, "side": "BUY", "qty": qty, "price": round(exec_px, 2), "fees": round(fb.total, 2), "pnl": 0.0}})
        elif pos_qty > 0:
            if stop_type == "atr" and stop_atr_mult > 0 and entry_atr > 0:
                hit_sl = px <= entry_px - stop_atr_mult * entry_atr
            else:
                hit_sl = stop_pct > 0 and px <= entry_px * (1.0 - stop_pct / 100.0)
            hit_tp = tp_pct > 0 and px >= entry_px * (1.0 + tp_pct / 100.0)
            if bool(row["sell_sig"]) or hit_sl or hit_tp:
                fb = compute_fees(pos_qty, px, "SELL", "DELIVERY")
                exec_px = px * 0.9995
                pnl = (exec_px - entry_px) * pos_qty - entry_fees - fb.total
                cash += pos_qty * exec_px - fb.total
                total_fees += fb.total
                trades.append({{"date": dt_str, "side": "SELL", "qty": pos_qty, "price": round(exec_px, 2), "fees": round(fb.total, 2), "pnl": round(pnl, 2)}})
                pos_qty = 0
                entry_atr = 0.0
                entry_fees = 0.0
    return {{"strategy": STRATEGY_SLUG, "symbol": symbol, "trades": len(trades), "total_fees_inr": round(total_fees, 2)}}
'''


def _default_committee_roles(topic: str, bear_first_focus: str | None = None) -> list[dict[str, Any]]:
    bear_focus = bear_first_focus or "debt levels, valuation multiples, margin pressure, and downside drawdowns"
    return [
        {
            "name": "bull",
            "system_prompt": (
                f"You are the Bullish Analyst evaluating {topic or 'Indian NSE/BSE equities'}.\n"
                "Build a grounded long thesis citing trend confirmation, RSI/volume momentum, and fundamental growth metrics in INR.\n"
                "Use ONLY: market_data, stock_fundamentals, backtest, read_file, load_skill."
            ),
            "tools": ["market_data", "stock_fundamentals", "backtest", "read_file", "load_skill"],
            "readonly": True,
            "max_iterations": 4,
        },
        {
            "name": "bear",
            "system_prompt": (
                f"You are the Bearish Analyst evaluating {topic or 'Indian NSE/BSE equities'}.\n"
                f"Prioritize checking {bear_focus} FIRST before evaluating short-term technical weakness or whipsaw risk.\n"
                "All prices in INR. Use ONLY: market_data, stock_fundamentals, backtest, read_file, load_skill."
            ),
            "tools": ["market_data", "stock_fundamentals", "backtest", "read_file", "load_skill"],
            "readonly": True,
            "max_iterations": 4,
        },
        {
            "name": "pm_synthesizer",
            "system_prompt": (
                "You are the Portfolio Manager. Synthesize the upstream Bull and Bear evidence into a crisp decision.\n"
                "Start with `RECOMMENDATION: BUY` or `RECOMMENDATION: HOLD` or `RECOMMENDATION: SELL`, position size in INR, "
                "expected return %, stop-loss guidance, and 1-line risks. Do NOT re-fetch data."
            ),
            "tools": [],
            "readonly": False,
            "max_iterations": 2,
        },
    ]


def validate_custom_draft(draft: dict[str, Any]) -> dict[str, Any]:
    """Generate code/YAML previews for the draft and run AST sandbox validation."""
    slug = _slugify(str(draft.get("slug") or draft.get("name") or "custom_strategy"))
    name = str(draft.get("name") or slug.replace("_", " ").title())
    desc = str(draft.get("description") or "User-authored quantitative strategy")
    kind = str(draft.get("kind") or "backtest_strategy")
    rules = {**default_rule_spec(), **(draft.get("rules") or {})}
    roles = draft.get("roles") or []

    py_code = ""
    ast_violations: list[str] = []
    if kind in ("backtest_strategy", "hybrid"):
        py_code = generate_strategy_python(slug, name, desc, rules)
        ast_violations = scrub(py_code)

    yaml_text = ""
    if kind in ("swarm_preset", "hybrid") and roles:
        preset_payload = {
            slug: {
                "description": desc,
                "max_iterations": 8,
                "max_concurrency": 1,
                "inter_worker_cooldown": 2,
                "roles": roles,
            }
        }
        yaml_text = yaml.safe_dump(preset_payload, sort_keys=False, allow_unicode=True)

    return {
        **draft,
        "slug": slug,
        "name": name,
        "description": desc,
        "kind": kind,
        "rules": rules,
        "roles": roles,
        "generated_code": py_code,
        "generated_yaml": yaml_text,
        "ast_safe": len(ast_violations) == 0,
        "ast_violations": ast_violations,
    }


_UNSUPPORTED_INDICATOR_PATTERNS: tuple[tuple[str, str], ...] = (
    ("Ichimoku", r"\bichimoku\b"),
    ("SuperTrend", r"\bsupertrend\b"),
    ("VWAP", r"\bvwap\b"),
    ("Fibonacci", r"\bfibonacci\b|\bfib\s+retracement\b"),
    ("Stochastic", r"\bstochastic\b"),
    ("ADX", r"\badx\b"),
    ("Parabolic SAR", r"\bparabolic\s+sar\b|\bpsar\b"),
    ("MACD", r"\bmacd\b"),
)


def detect_unsupported_indicators(message: str) -> list[str]:
    """Return genuinely unsupported indicator names mentioned in strategy text."""
    low = (message or "").lower()
    return [label for label, pat in _UNSUPPORTED_INDICATOR_PATTERNS if re.search(pat, low)]


def _parse_key_value_params(message: str) -> dict[str, float]:
    """Extract explicit key=value numeric parameters such as ema_period=20."""
    out: dict[str, float] = {}
    for m in re.finditer(r"\b([a-z][a-z0-9_]{2,24})\s*=\s*(\d+(?:\.\d+)?)\b", (message or "").lower()):
        out[m.group(1)] = float(m.group(2))
    return out


def _detect_intent(message: str, current_draft: dict[str, Any] | None) -> str:
    msg = (message or "").lower()
    if re.search(r"\bwhy\b|\bhow much\b|\bsideways\b|\bdrawdown\b|\bstatutory fee|\beat into\b|\bcompare\b|\bbuy\s*(?:&|and)\s*hold\b|\blose money\b|\blosing money\b|\blosing trades\b", msg):
        return "analyze"
    if re.search(r"\btest\b|\brun\b|\bbacktest\b", msg) and not re.search(r'\b(?:called|named)\s+["\']|\bentry\s*[:(]|\bexit\s*:', msg) and (current_draft or re.search(r"\b[a-z]{2,12}\.(ns|bo)\b", msg)):
        return "run_test"
    if current_draft and any(k in msg for k in ("tighten", "widen", "change", "set ", "update", "make the ", "bear ", "bull ", "stop-loss", "stop loss", "sl ", "target", "rsi", "dma", "sma", "ema", "atr", "keltner", "volume", "add a role", "risk")):
        return "refine"
    return "create"


def _parse_rules_and_committee_from_text(message: str, base_draft: dict[str, Any] | None) -> dict[str, Any]:
    msg = message or ""
    low = msg.lower()
    draft: dict[str, Any] = dict(base_draft) if base_draft else {
        "slug": "custom_strategy",
        "name": "Custom Quant Strategy",
        "kind": "backtest_strategy",
        "description": msg.strip()[:140],
        "rules": default_rule_spec(),
        "roles": [],
    }
    raw_rules = draft.get("rules")
    rules: dict[str, Any] = {**default_rule_spec(), **(raw_rules if isinstance(raw_rules, dict) else {})}
    raw_roles = draft.get("roles")
    roles: list[dict[str, Any]] = [dict(r) for r in raw_roles if isinstance(r, dict)] if isinstance(raw_roles, list) else []

    mentions_committee = any(k in low for k in ("bull", "bear", "committee", "swarm", "debate", "multi-angle", "pm"))
    mentions_rules = any(
        k in low
        for k in (
            "rsi", "sma", "dma", "ema", "atr", "keltner", "volume", "spike",
            "breakout", "high", "stop-loss", "stop loss", "sl", "bollinger",
            "momentum", "pullback", "mean reversion",
        )
    )

    if base_draft is None:
        if mentions_committee and mentions_rules:
            draft["kind"] = "hybrid"
        elif mentions_committee:
            draft["kind"] = "swarm_preset"
        else:
            draft["kind"] = "backtest_strategy"
    elif mentions_committee and draft.get("kind") == "backtest_strategy":
        draft["kind"] = "hybrid"

    # Determine entry_mode with channel/EMA strategies taking precedence over bare volume mentions
    has_keltner = "keltner" in low or ("ema" in low and "atr" in low and any(w in low for w in ("channel", "squeeze", "upper", "atr_mult")))
    if has_keltner:
        rules["entry_mode"] = "keltner_breakout"
        rules["trend_type"] = "ema"
    elif "bollinger" in low or ("band" in low and "reversion" in low):
        rules["entry_mode"] = "bollinger_reversion"
    elif (
        ("volume" in low and any(w in low for w in ("spike", "rolling high", "day high", "bar high", "donchian")))
        or re.search(r"\b(\d+)\s*-?\s*(?:day|bar)\s+high\b", low)
        or ("volume" in low and "above" in low and "ema" not in low and "rsi" not in low)
    ):
        rules["entry_mode"] = "volume_breakout"
    elif ("sma" in low or "dma" in low) and "rsi" not in low and "pullback" not in low and "breakout" not in low:
        rules["entry_mode"] = "sma_crossover"
    elif "rsi" in low or "pullback" in low or "mean reversion" in low:
        rules["entry_mode"] = "rsi_trend_pullback"

    if "ema" in low and "sma" not in low and "dma" not in low:
        rules["trend_type"] = "ema"

    ema_m = re.search(r"(\d+)\s*-?\s*(?:period\s+|bar\s+|day\s+)?ema\b|\bema\s*\(\s*(\d+)\s*\)", low)
    if ema_m:
        rules["ema_period"] = max(2, min(200, int(ema_m.group(1) or ema_m.group(2))))

    atr_m = re.search(r"\batr\s*\(\s*(\d+)\s*\)|(\d+)\s*-?\s*(?:period\s+)?atr\b", low)
    if atr_m:
        rules["atr_period"] = max(2, min(100, int(atr_m.group(1) or atr_m.group(2))))

    kc_mult_m = re.search(
        r"(?:ema\s*[+\-]\s*|keltner[^\n.;]*?)(\d+(?:\.\d+)?)\s*(?:\*|x)\s*(?:\d+\s*)?atr\b",
        low,
    )
    if kc_mult_m:
        rules["atr_mult"] = max(0.25, min(6.0, float(kc_mult_m.group(1))))

    vol_m = (
        re.search(r"(?:vol(?:ume)?[^\n.;]*?)(\d+(?:\.\d+)?)\s*x\b", low)
        or re.search(r"(\d+(?:\.\d+)?)\s*x\b", low)
    )
    if vol_m:
        rules["vol_spike_mult"] = float(vol_m.group(1))

    brk_m = re.search(r"(\d+)\s*-?\s*(?:day|bar)\s+high", low)
    if brk_m:
        rules["breakout_window"] = max(5, min(100, int(brk_m.group(1))))

    dma_m = re.search(r"(\d+)\s*-?\s*(?:dma|sma)", low)
    if dma_m:
        rules["sma_trend"] = max(10, min(200, int(dma_m.group(1))))

    # RSI period + directional entry/exit comparisons (avoids confusing "14-period RSI" with threshold)
    rsi_p_m = re.search(r"(\d+)\s*-?\s*(?:period|bar|day)\s+rsi\b|\brsi\s*\(\s*(\d+)\s*\)", low)
    if rsi_p_m:
        rules["rsi_period"] = max(2, min(50, int(rsi_p_m.group(1) or rsi_p_m.group(2))))

    exit_split = re.split(r"\bexit\s*[:\-]", low, maxsplit=1)
    entry_text = exit_split[0]
    exit_text = exit_split[1] if len(exit_split) > 1 else ""

    rsi_subject = r"(?:\d+\s*-?\s*(?:period|bar|day)\s+)?rsi(?:\s*\(\s*\d+\s*\))?"
    rsi_above_pat = rf"{rsi_subject}\s*(?:is\s+|breaks\s+|closes\s+)?(?:above|greater\s+than|over|>=|>)\s*(\d+(?:\.\d+)?)"
    rsi_below_pat = rf"{rsi_subject}\s*(?:is\s+|drops\s+|falls\s+|pulls?\s*back\s+|closes\s+)?(?:below|under|less\s+than|<=|<|pullback\s+(?:to|under|below))\s*(\d+(?:\.\d+)?)"

    entry_above_m = re.search(rsi_above_pat, entry_text)
    entry_below_m = re.search(rsi_below_pat, entry_text)
    if entry_above_m:
        val = float(max(5.0, min(95.0, float(entry_above_m.group(1)))))
        rules["rsi_buy_op"] = "ge"
        rules["rsi_buy_above"] = val
    elif entry_below_m:
        val = float(max(5.0, min(90.0, float(entry_below_m.group(1)))))
        rules["rsi_buy_op"] = "le"
        rules["rsi_buy_below"] = val
    else:
        bare_rsi_m = re.search(r"rsi(?:\s*\(\s*\d+\s*\))?\s*(?:<=|<|at\s+)?(\d{2})\b", entry_text)
        if bare_rsi_m:
            rules["rsi_buy_op"] = "le"
            rules["rsi_buy_below"] = float(max(15, min(70, int(bare_rsi_m.group(1)))))

    if exit_text:
        exit_below_m = re.search(rsi_below_pat, exit_text)
        exit_above_m = re.search(rsi_above_pat, exit_text)
        if exit_below_m:
            rules["rsi_sell_op"] = "le"
            rules["rsi_sell_below"] = float(max(5.0, min(90.0, float(exit_below_m.group(1)))))
        elif exit_above_m:
            rules["rsi_sell_op"] = "ge"
            rules["rsi_sell_above"] = float(max(10.0, min(95.0, float(exit_above_m.group(1)))))
        if re.search(r"(?:close\s+)?(?:falls\s+|drops\s+|closes\s+)?below\s+(?:the\s+)?(?:\d+\s*-?\s*(?:period\s+)?)?ema\b", exit_text):
            rules["exit_below_ema"] = True
    elif rules.get("entry_mode") == "keltner_breakout":
        rules["exit_below_ema"] = True

    sl_atr_m = re.search(r"(?:stop[\s-]*loss|sl)[^\n.;]*?(\d+(?:\.\d+)?)\s*(?:\*|x)\s*atr(?:\s*\(\s*(\d+)\s*\))?", low)
    if sl_atr_m:
        rules["stop_type"] = "atr"
        rules["stop_atr_mult"] = max(0.25, min(10.0, float(sl_atr_m.group(1))))
        if sl_atr_m.group(2):
            rules["atr_period"] = max(2, min(100, int(sl_atr_m.group(2))))

    sl_m = re.search(r"(?:stop[\s-]*loss|sl)(?:\s*(?:to|at|of))?\s*(\d+(?:\.\d+)?)\s*%", low) or re.search(r"(\d+(?:\.\d+)?)\s*%\s*(?:stop[\s-]*loss|sl)", low)
    if sl_m:
        rules["stop_type"] = "pct"
        rules["stop_loss_pct"] = max(0.25, min(25.0, float(sl_m.group(1))))

    tp_m = re.search(r"(?:take[\s-]*profit|target)(?:\s*(?:to|at|of))?\s*(\d+(?:\.\d+)?)\s*%", low)
    if tp_m:
        rules["take_profit_pct"] = max(0.5, min(100.0, float(tp_m.group(1))))

    # Explicit key=value parameters override heuristic matches deterministically
    kv = _parse_key_value_params(msg)
    if "ema_period" in kv:
        rules["ema_period"] = max(2, min(200, int(kv["ema_period"])))
    if "atr_period" in kv:
        rules["atr_period"] = max(2, min(100, int(kv["atr_period"])))
    if "atr_mult" in kv:
        rules["atr_mult"] = max(0.25, min(6.0, float(kv["atr_mult"])))
    if "rsi_period" in kv:
        rules["rsi_period"] = max(2, min(50, int(kv["rsi_period"])))
    if "vol_mult" in kv or "vol_spike_mult" in kv:
        rules["vol_spike_mult"] = float(kv.get("vol_mult", kv.get("vol_spike_mult", rules["vol_spike_mult"])))
    if "stop_atr_mult" in kv:
        rules["stop_type"] = "atr"
        rules["stop_atr_mult"] = max(0.25, min(10.0, float(kv["stop_atr_mult"])))
    if "stop_loss_pct" in kv:
        rules["stop_type"] = "pct"
        rules["stop_loss_pct"] = max(0.25, min(25.0, float(kv["stop_loss_pct"])))
    if "sma_trend" in kv:
        rules["sma_trend"] = max(10, min(200, int(kv["sma_trend"])))
    if "sma_fast" in kv:
        rules["sma_fast"] = max(2, min(100, int(kv["sma_fast"])))
    if "breakout_window" in kv:
        rules["breakout_window"] = max(5, min(100, int(kv["breakout_window"])))
    if "take_profit_pct" in kv:
        rules["take_profit_pct"] = max(0.5, min(100.0, float(kv["take_profit_pct"])))

    # Update or create roles if committee/hybrid
    if draft["kind"] in ("swarm_preset", "hybrid"):
        if not roles:
            roles = _default_committee_roles(draft.get("description") or "NSE/BSE equities")
        if "bear" in low and ("debt" in low or "valuation" in low or "first" in low or "risk" in low):
            for role in roles:
                if role.get("name") == "bear":
                    role["system_prompt"] = (
                        "You are the Bearish Analyst for NSE/BSE equities.\n"
                        "Check debt levels (Debt/Equity, interest coverage) and valuation multiples (Trailing/Forward P/E vs sector) FIRST "
                        "before evaluating technical breakdowns, volume exhaustion, or downside drawdowns.\n"
                        "All prices in INR. Use ONLY: market_data, stock_fundamentals, backtest, read_file, load_skill."
                    )
        if "bull" in low and ("rsi" in low or "dma" in low or "momentum" in low):
            for role in roles:
                if role.get("name") == "bull":
                    role["system_prompt"] = (
                        f"You are the Bullish Momentum Analyst for NSE/BSE equities.\n"
                        f"Evaluate trend alignment above {int(rules['sma_trend'])}-DMA, RSI pullback <= {rules['rsi_buy_below']}, "
                        f"volume confirmation >= {rules['vol_spike_mult']}x, and risk management with {rules['stop_loss_pct']}% stop-loss.\n"
                        "Cite backtest & fundamental metrics in INR. Use ONLY: market_data, stock_fundamentals, backtest, read_file, load_skill."
                    )

    if base_draft is None:
        quoted_name = re.search(r'(?:called|named)\s+["\']([^"\']{2,60})["\']', msg, re.I)
        if quoted_name:
            clean_qname = quoted_name.group(1).strip()
            draft["name"] = clean_qname
            draft["slug"] = _slugify(clean_qname)
        elif draft["kind"] == "hybrid":
            draft["name"] = "Bull/Bear Momentum & Rule Strategy"
            draft["slug"] = "bull_bear_momentum_custom"
        elif draft["kind"] == "swarm_preset":
            draft["name"] = "Custom Bull/Bear Committee"
            draft["slug"] = "custom_committee"
        elif rules["entry_mode"] == "keltner_breakout":
            draft["name"] = f"Keltner({rules['ema_period']}, {rules['atr_mult']}ATR) Momentum"
            draft["slug"] = f"keltner_{rules['ema_period']}_momentum"
        elif rules["entry_mode"] == "volume_breakout":
            draft["name"] = f"{rules['vol_spike_mult']}x Vol + {rules['breakout_window']}D Breakout"
            draft["slug"] = f"vol_{str(rules['vol_spike_mult']).replace('.', '_')}x_breakout_{rules['breakout_window']}d"
        else:
            draft["name"] = f"RSI Pullback + {rules['sma_trend']}DMA Strategy"
            draft["slug"] = f"rsi_pullback_{rules['sma_trend']}dma"

    draft["rules"] = rules
    draft["roles"] = roles
    return validate_custom_draft(draft)


def _extract_test_target(message: str, default_symbol: str, default_period: str) -> tuple[str, str]:
    msg = (message or "").upper()
    period = default_period
    if re.search(r"\b2\s*(?:Y|YR|YRS|YEAR|YEARS)\b", msg):
        period = "2y"
    elif re.search(r"\b1\s*(?:Y|YR|YEAR)\b", msg):
        period = "1y"
    elif re.search(r"\b6\s*(?:M|MO|MON|MONTHS)\b", msg):
        period = "6mo"
    elif re.search(r"\b3\s*(?:M|MO|MONTHS)\b", msg):
        period = "3mo"

    sym = default_symbol
    # Match explicit NSE/BSE/Index tickers
    m_sfx = re.search(r"\b([A-Z0-9&_-]{2,15}\.(?:NS|BO))\b", msg)
    if m_sfx:
        sym = m_sfx.group(1)
    else:
        m_on = re.search(r"\bON\s+([A-Z]{2,12})\b", msg)
        if m_on and m_on.group(1) not in ("THE", "THIS", "SIDEWAYS", "ACTIVE", "NSE", "BSE"):
            try:
                sym = normalize_ticker(m_on.group(1))
            except ValueError:
                pass
    return sym, period


def _maybe_llm_draft_summary(
    gateway: FreeTierGateway | None,
    messages: list[dict[str, str]],
    draft: dict[str, Any],
    intent: str,
) -> str | None:
    """Use LLM only for qualitative explanation & clarifying questions (never ungrounded metrics)."""
    if gateway is None or not getattr(gateway, "_has_any_key", False):
        return None
    sys_prompt = (
        "You are TradeIt's Strategy Builder & Quantitative Architect for NSE/BSE stocks.\n"
        "You help users design rule-based strategies and Bull/Bear committees.\n"
        f"Current validated draft (deterministic truth): name={draft['name']}, kind={draft['kind']}, "
        f"rules={json.dumps(draft['rules'])}, roles={[r['name'] for r in draft.get('roles', [])]}.\n"
        "Never invent or fabricate backtest numbers, returns, or Sharpe ratios. "
        "Keep response concise (4-6 bullets max). Ask 1-2 short clarifying questions if parameters are incomplete."
    )
    prompt_msgs = [{"role": "system", "content": sys_prompt}] + messages[-4:]
    try:
        resp = gateway.chat(prompt_msgs, stream=False, timeout=12.0)
        txt = str(getattr(resp, "content", "") or "").strip()
        return txt or None
    except Exception:
        return None


def _analyze_run_deterministically(question: str, run_detail: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Compute exact sideways-market diagnostics, fee drag, and Buy&Hold comparison, then verify_report()."""
    m = run_detail.get("metrics") or {}
    eq = run_detail.get("equity") or []
    tr = run_detail.get("trades") or []

    symbol = str(m.get("symbol") or "SYMBOL")
    raw_pnl = m.get("net_pnl_inr") if m.get("net_pnl_inr") is not None else m.get("net_pnl")
    net_pnl = float(raw_pnl) if isinstance(raw_pnl, (int, float)) else 0.0
    ret_pct = float(m.get("total_return_pct") or 0.0)
    max_dd = float(m.get("max_drawdown_pct") or 0.0)
    win_rate = float(m.get("win_rate_pct") or 0.0)
    sharpe = float(m.get("sharpe_ratio") or 0.0)
    fees = float(m.get("total_fees_inr") or 0.0)
    raw_cap = m.get("initial_capital_inr") if m.get("initial_capital_inr") is not None else m.get("initial_capital")
    capital = float(raw_cap) if isinstance(raw_cap, (int, float)) else 100000.0
    closed = [t for t in tr if str(t.get("side", "")).upper() == "SELL"]
    losing_trades = [t for t in closed if float(t.get("pnl") or 0.0) <= 0]

    # Buy & Hold return over identical equity bars
    bh_ret_pct = 0.0
    if len(eq) >= 2:
        try:
            c0 = float(eq[0].get("close") or 0.0)
            c1 = float(eq[-1].get("close") or 0.0)
            if c0 > 0:
                bh_ret_pct = round((c1 / c0 - 1.0) * 100.0, 2)
        except Exception:
            pass

    gross_pnl = round(net_pnl + fees, 2)
    fee_pct_cap = round((fees / capital) * 100.0, 2) if capital > 0 else 0.0

    q_low = (question or "").lower()
    if "fee" in q_low or "statutory" in q_low or "slippage" in q_low:
        lines = [
            f"**Deterministic Fee & Slippage Analysis ({symbol} · {m.get('product', 'DELIVERY')}):**",
            f"- **Statutory Taxes & Fees Paid:** ₹{fees:.2f} ({fee_pct_cap}% of initial ₹{capital:,.0f} capital across {len(tr)} simulated fills).",
            f"- **Gross P&L Before Fees vs Net P&L:** ₹{gross_pnl:.2f} gross → **₹{net_pnl:.2f} net** ({ret_pct:+.2f}% return).",
            "- Each `DELIVERY` buy incurs 0.1% STT + 0.015% stamp duty + NSE/SEBI + 18% GST + 5 bps slippage, and each sell adds ₹15.93 CDSL DP charge + 0.1% STT.",
        ]
    elif "buy" in q_low and "hold" in q_low or "compare" in q_low:
        alpha = round(ret_pct - bh_ret_pct, 2)
        lines = [
            f"**Deterministic Strategy vs. Buy & Hold ({symbol} · {m.get('period', '1y')}):**",
            f"- **Strategy Net Return (After Fees):** {ret_pct:+.2f}% (Net ₹{net_pnl:.2f}, Sharpe {sharpe:.2f}, Max Drawdown {max_dd:.2f}%).",
            f"- **Underlying Buy & Hold Return:** {bh_ret_pct:+.2f}% over the same {len(eq)} bars.",
            f"- **Net Alpha vs Buy & Hold:** {alpha:+.2f}% across {len(closed)} closed round-trips (Win Rate {win_rate:.2f}%, Fees ₹{fees:.2f}).",
        ]
    else:
        lines = [
            f"**Deterministic Regime & Sideways-Market Breakdown ({symbol}):**",
            f"- **Whipsaw / Losing Trades:** {len(losing_trades)} of {len(closed)} closed round-trips finished negative (Win Rate {win_rate:.2f}%, Max Drawdown {max_dd:.2f}%).",
            "- In range-bound/sideways bars without directional follow-through, pullback entries trigger repeatedly while choppy reversals hit stops and incur ₹{:.2f} in round-trip STT/DP/slippage drag.".format(fees),
            f"- **Net Performance Summary:** Net ₹{net_pnl:.2f} ({ret_pct:+.2f}%), Sharpe {sharpe:.2f}, vs Buy & Hold {bh_ret_pct:+.2f}%.",
        ]

    report = "\n".join(lines)
    artifact_bundle = {
        "metrics": {
            **m,
            "gross_pnl_inr": gross_pnl,
            "fee_pct_of_capital": fee_pct_cap,
            "buy_hold_return_pct": bh_ret_pct,
            "alpha_vs_buy_hold_pct": round(ret_pct - bh_ret_pct, 2),
            "closed_trades_count": len(closed),
            "losing_trades_count": len(losing_trades),
            "total_fills_count": len(tr),
            "equity_bars_count": len(eq),
        },
        "audit_log": [],
    }
    grounding = verify_report(report, artifact_bundle)
    return report, grounding


def _threads_conn() -> sqlite3.Connection:
    THREADS_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(THREADS_DB_PATH))
    conn.row_factory = sqlite3.Row
    with conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS builder_threads (
                session_id TEXT PRIMARY KEY,
                title TEXT,
                symbol TEXT,
                period TEXT,
                draft_json TEXT,
                steps_json TEXT,
                messages_json TEXT,
                last_run_id TEXT,
                created_at REAL,
                updated_at REAL
            )"""
        )
    return conn


def _derive_thread_title(sess: dict[str, Any]) -> str:
    explicit = str(sess.get("title") or "").strip()
    if explicit:
        return explicit
    draft = sess.get("draft")
    if isinstance(draft, dict) and draft.get("name"):
        sym = str(sess.get("symbol") or "").strip()
        base = str(draft["name"])
        return f"{base} · {sym}" if sym else base
    msgs = sess.get("messages") or []
    for m in msgs:
        if isinstance(m, dict) and m.get("role") == "user":
            txt = str(m.get("content") or "").strip()
            if txt:
                return (txt[:42] + "…") if len(txt) > 42 else txt
    return f"Thread {str(sess.get('session_id') or '')[:8]}"


def _row_to_session(row: sqlite3.Row) -> dict[str, Any]:
    def _loads(raw: Any, fallback: Any) -> Any:
        try:
            return json.loads(raw) if raw else fallback
        except Exception:
            return fallback

    return {
        "session_id": str(row["session_id"]),
        "title": str(row["title"] or ""),
        "symbol": str(row["symbol"] or "RELIANCE.NS"),
        "period": str(row["period"] or "1y"),
        "draft": _loads(row["draft_json"], None),
        "steps": _loads(row["steps_json"], []),
        "messages": _loads(row["messages_json"], []),
        "last_run_id": row["last_run_id"],
        "last_run_detail": None,
        "created_at": float(row["created_at"] or time.time()),
        "updated_at": float(row["updated_at"] or time.time()),
    }


def persist_session(sess: dict[str, Any]) -> None:
    """Persist full thread messages, draft blueprint, steps, and context to SQLite."""
    sid = str(sess.get("session_id") or "").strip()
    if not sid:
        return
    now = time.time()
    sess.setdefault("created_at", now)
    sess["updated_at"] = now
    if not sess.get("title") or str(sess.get("title", "")).startswith("Thread "):
        sess["title"] = _derive_thread_title(sess)
    conn = _threads_conn()
    try:
        with conn:
            conn.execute(
                """INSERT OR REPLACE INTO builder_threads
                   (session_id, title, symbol, period, draft_json, steps_json, messages_json, last_run_id, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    sid,
                    str(sess.get("title") or sid),
                    str(sess.get("symbol") or "RELIANCE.NS"),
                    str(sess.get("period") or "1y"),
                    json.dumps(sess.get("draft"), default=str) if sess.get("draft") else None,
                    json.dumps(sess.get("steps") or [], default=str),
                    json.dumps(sess.get("messages") or [], default=str),
                    sess.get("last_run_id"),
                    float(sess.get("created_at") or now),
                    float(sess.get("updated_at") or now),
                ),
            )
    finally:
        conn.close()


def list_threads(limit: int = 30) -> list[dict[str, Any]]:
    """Return summary cards for saved chat threads sorted newest-first."""
    conn = _threads_conn()
    try:
        rows = conn.execute(
            "SELECT * FROM builder_threads ORDER BY updated_at DESC LIMIT ?",
            (int(limit),),
        ).fetchall()
    finally:
        conn.close()
    out: list[dict[str, Any]] = []
    for row in rows:
        sess = _row_to_session(row)
        raw_draft = sess.get("draft")
        draft: dict[str, Any] = raw_draft if isinstance(raw_draft, dict) else {}
        msgs = sess.get("messages") or []
        out.append({
            "session_id": sess["session_id"],
            "title": sess["title"] or _derive_thread_title(sess),
            "symbol": sess["symbol"],
            "period": sess["period"],
            "draft_name": draft.get("name"),
            "draft_slug": draft.get("slug"),
            "draft_kind": draft.get("kind"),
            "message_count": len(msgs),
            "last_run_id": sess.get("last_run_id"),
            "created_at": sess["created_at"],
            "updated_at": sess["updated_at"],
        })
    return out


def load_thread(session_id: str) -> dict[str, Any] | None:
    """Load full saved chat thread context from SQLite."""
    sid = (session_id or "").strip()
    if not sid:
        return None
    if sid in _SESSIONS and _SESSIONS[sid].get("messages"):
        return _SESSIONS[sid]
    conn = _threads_conn()
    try:
        row = conn.execute("SELECT * FROM builder_threads WHERE session_id=?", (sid,)).fetchone()
    finally:
        conn.close()
    if not row:
        return None
    sess = _row_to_session(row)
    _SESSIONS[sid] = sess
    return sess


def rename_thread(session_id: str, title: str) -> dict[str, Any] | None:
    sid = (session_id or "").strip()
    clean_title = (title or "").strip()[:80]
    if not sid or not clean_title:
        return None
    sess = load_thread(sid)
    if sess:
        sess["title"] = clean_title
        persist_session(sess)
        return sess
    return None


def delete_thread(session_id: str) -> dict[str, Any]:
    sid = (session_id or "").strip()
    _SESSIONS.pop(sid, None)
    conn = _threads_conn()
    try:
        with conn:
            cur = conn.execute("DELETE FROM builder_threads WHERE session_id=?", (sid,))
            deleted = cur.rowcount > 0
    finally:
        conn.close()
    return {"status": "deleted" if deleted else "not_found", "session_id": sid}


def get_or_create_session(session_id: str | None = None) -> tuple[str, dict[str, Any]]:
    sid = (session_id or "").strip() or f"thread_{uuid.uuid4().hex[:10]}"
    if sid not in _SESSIONS:
        loaded = load_thread(sid)
        if loaded is not None:
            return sid, loaded
        if len(_SESSIONS) >= _MAX_SESSIONS:
            oldest = next(iter(_SESSIONS))
            _SESSIONS.pop(oldest, None)
        now = time.time()
        _SESSIONS[sid] = {
            "session_id": sid,
            "title": "",
            "symbol": "RELIANCE.NS",
            "period": "1y",
            "messages": [],
            "draft": None,
            "steps": [],
            "last_run_id": None,
            "last_run_detail": None,
            "created_at": now,
            "updated_at": now,
        }
    return sid, _SESSIONS[sid]


def reset_session(session_id: str) -> None:
    delete_thread(session_id)


def save_custom_draft(draft_payload: dict[str, Any]) -> dict[str, Any]:
    """Validate and persist a rule-based strategy and/or Swarm committee preset to disk."""
    validated = validate_custom_draft(draft_payload)
    if not validated["ast_safe"]:
        raise ValueError(f"Sandbox AST violation(s): {'; '.join(validated['ast_violations'])}")

    slug = validated["slug"]
    kind = validated["kind"]
    saved_paths: list[str] = []

    if kind in ("backtest_strategy", "hybrid"):
        STRATEGIES_DIR.mkdir(parents=True, exist_ok=True)
        strat_file = STRATEGIES_DIR / f"{slug}.py"
        strat_file.write_text(validated["generated_code"])
        saved_paths.append(str(strat_file))

        reg = load_custom_strategies()
        reg[slug] = {
            "slug": slug,
            "name": validated["name"],
            "description": validated["description"],
            "kind": kind,
            "rules": validated["rules"],
            "code_path": str(strat_file),
            "updated_at": time.time(),
        }
        _save_custom_registry(reg)
        saved_paths.append(str(CUSTOM_REGISTRY_PATH))

    if kind in ("swarm_preset", "hybrid") and validated.get("roles"):
        SWARM_PRESETS_DIR.mkdir(parents=True, exist_ok=True)
        yaml_path = SWARM_PRESETS_DIR / f"{slug}.yaml"
        preset_cfg = {
            "description": validated["description"],
            "max_iterations": 8,
            "max_concurrency": 1,
            "inter_worker_cooldown": 2,
            "roles": validated["roles"],
        }
        yaml_path.write_text(yaml.safe_dump({slug: preset_cfg}, sort_keys=False, allow_unicode=True))
        saved_paths.append(str(yaml_path))

        # Hot-register into live SwarmRuntime PRESETS dictionary
        from src.swarm import runtime as swarm_rt
        swarm_rt.PRESETS[slug] = preset_cfg

    return {
        "status": "saved",
        "slug": slug,
        "name": validated["name"],
        "kind": kind,
        "saved_paths": saved_paths,
        "strategies": get_all_strategy_descriptions(),
    }


def delete_custom_item(kind: str, slug: str) -> dict[str, Any]:
    s = _slugify(slug)
    removed: list[str] = []
    if kind in ("strategy", "backtest_strategy", "hybrid"):
        reg = load_custom_strategies()
        if s in reg:
            reg.pop(s, None)
            _save_custom_registry(reg)
            removed.append(f"registry:{s}")
        py_path = STRATEGIES_DIR / f"{s}.py"
        if py_path.exists():
            py_path.unlink()
            removed.append(str(py_path))
    if kind in ("preset", "swarm_preset", "hybrid"):
        yaml_path = SWARM_PRESETS_DIR / f"{s}.yaml"
        if s not in ("bull_bear_committee", "quant_research", "risk_audit") and yaml_path.exists():
            yaml_path.unlink()
            removed.append(str(yaml_path))
            from src.swarm import runtime as swarm_rt
            swarm_rt.PRESETS.pop(s, None)
    return {"status": "deleted", "slug": s, "removed": removed}
