"""Conversational rule editing and reproducible daily simulations for Assistant threads."""

import hashlib
import json
import re
import time
import uuid
from typing import Any, Literal

from pydantic import BaseModel, Field

from src.chatbot.store import get_or_create_assistant_thread, list_assistant_threads, persist_assistant_thread
from src.trading.simulation import simulate
from src.trading.strategy_builder import default_rule_spec, detect_unsupported_indicators, validate_custom_draft
from src.trading.ticker import normalize


class LabRequest(BaseModel):
    session_id: str | None = None
    proposal_id: str = ""
    action: Literal["draft", "refine", "test"]
    message: str = Field(min_length=1, max_length=1000)
    symbol: str = Field(default="RELIANCE.NS", pattern=r"^[a-zA-Z0-9&.-]{1,28}$")
    period: Literal["6mo", "1y", "2y", "5y"] = "1y"
    capital: int = Field(default=100000, ge=1000, le=100000000)


MODES = {"rsi_threshold": "RSI thresholds", "sma_crossover": "SMA trend", "volume_breakout": "Volume breakout"}
OPS = {"gt": ">", "ge": "≥", "lt": "<", "le": "≤"}


def parse_rules(message: str, previous: dict | None = None) -> dict:
    """Parse supported clauses without submitting the user's text as executable code."""
    text = message.lower().replace("×", "x")
    unsupported = detect_unsupported_indicators(text)
    if unsupported or re.search(r"\b(short|options?|trailing|intraday|ema|atr|bollinger|keltner|leverage)\b", text):
        raise ValueError("This lab supports long-only daily RSI, two SMAs or volume breakouts. Try an example.")
    rules = dict(previous or {**default_rule_spec(), "vol_spike_mult": 0.0})
    high = re.search(r"(\d+)\s*-?\s*(?:day|bar|session)s?\s+high", text)
    breakout = high or "breakout" in text
    sma = re.search(r"\b(?:sma|dma|simple moving average)s?\b", text)
    rsi = re.search(r"\brsi\b", text)
    if sum(map(bool, (breakout, sma, rsi))) > 1:
        raise ValueError("Choose one entry family per draft. You can add a volume filter and percentage exits.")
    mode = "volume_breakout" if breakout else "sma_crossover" if sma else "rsi_threshold" if rsi else None
    if previous and mode and mode != previous["entry_mode"]:
        raise ValueError("Select New draft to switch the entry rules.")
    if not previous and not mode:
        raise ValueError("Describe an RSI entry, a pair of SMAs or a breakout above a prior high.")
    mode = mode or rules["entry_mode"]
    rules["entry_mode"] = mode
    if high:
        rules["breakout_window"] = int(high[1])
    if mode == "volume_breakout" and not previous:
        rules["vol_spike_mult"] = 1.2
    if sma:
        periods = re.findall(r"(\d+)\s*(?:-?\s*day\s*)?(?:sma|dma|simple moving average)", text)
        if len(periods) < 2:
            pair = re.search(r"(?:smas?\s*)?(\d+)\s*(?:/|and|,|over)\s*(\d+)", text)
            periods = list(pair.groups()) if pair else re.findall(r"sma\s*\(?\s*(\d+)", text)
        if len(periods) < 2 or not 2 <= int(periods[0]) < int(periods[1]) <= 250:
            raise ValueError("Give two SMA periods in ascending order, such as 10 SMA and 50 SMA (2–250).")
        rules["sma_fast"], rules["sma_trend"] = map(int, periods[:2])
    if mode == "rsi_threshold":
        period = re.search(r"rsi\s*\((\d+)\)|(\d+)[ -]?(?:period|day)\s+rsi", text)
        if period:
            rules["rsi_period"] = int(period[1] or period[2])
        # A volume multiple or a percentage is never an RSI threshold.
        clauses = re.split(r"\b(?:exit|sell)\b", text, maxsplit=1)
        for side, clause in zip(("buy", "sell"), clauses):
            match = re.search(
                r"(>=|<=|>|<|above|below|under|over|greater than|less than|at least|at most)\s*(\d+(?:\.\d+)?)(?![\d.]*\s*[%x])",
                clause,
            )
            if not match:
                if previous and re.search(r"\brsi\b", clause):
                    threshold_match = re.search(r"\bto\s+(\d+(?:\.\d+)?)(?![\d.]*\s*[%x])", clause)
                    if threshold_match and not re.search(r"stop|target|volume|period", clause):
                        threshold = float(threshold_match[1])
                        if not 0 < threshold < 100:
                            raise ValueError("RSI thresholds must be between 0 and 100.")
                        direction = "above" if rules[f"rsi_{side}_op"].startswith("g") else "below"
                        rules[f"rsi_{side}_{direction}"] = threshold
                        continue
                if side == "buy" and not previous:
                    raise ValueError("Give an entry threshold, for example buy when RSI falls below 30.")
                continue
            op = {
                "at least": "ge",
                ">=": "ge",
                "at most": "le",
                "<=": "le",
                ">": "gt",
                "above": "gt",
                "over": "gt",
                "greater than": "gt",
            }.get(match[1], "lt")
            threshold = float(match[2])
            if not 0 < threshold < 100:
                raise ValueError("RSI thresholds must be between 0 and 100.")
            rules[f"rsi_{side}_op"] = op
            rules[f"rsi_{side}_" + ("above" if op.startswith("g") else "below")] = threshold
        if (
            rules["rsi_buy_op"].startswith("l")
            and rules["rsi_sell_op"].startswith("g")
            and rules["rsi_buy_below"] >= rules["rsi_sell_above"]
        ):
            raise ValueError("The RSI entry and exit overlap. Give a higher sell threshold.")
    for key, label, unit, limit in [
        ("stop_loss_pct", r"stop(?:[ -]?loss)?|sl", "%", 100),
        ("take_profit_pct", r"take[ -]?profit|profit target|target", "%", 1000),
        ("vol_spike_mult", r"volume", "x", 50),
    ]:
        match = re.search(
            rf"\b(?:{label})\b\s*(?:is|to|at|of|above|over|>=|>|=|:)?\s*(\d+(?:\.\d+)?)\s*{unit}|(\d+(?:\.\d+)?)\s*{unit}\s*(?:{label})\b",
            text,
        )
        if re.search(rf"\b(?:remove|no|disable) (?:the )?(?:{label})\b", text):
            rules[key] = 0.0
        elif match:
            value = float(match[1] or match[2])
            if not 0 < value <= limit:
                raise ValueError(f"Choose a positive value up to {limit}{unit}.")
            rules[key] = value
        elif re.search(rf"\b(?:{label})\b", text) and key != "vol_spike_mult":
            raise ValueError("Give the stop and target as percentages, such as 2% stop and 6% target.")
    if not 2 <= rules["rsi_period"] <= 100 or not 2 <= rules["breakout_window"] <= 250:
        raise ValueError("Use 2–100 sessions for RSI or 2–250 for the breakout window.")
    if rules == previous:
        raise ValueError("I couldn't identify a change. Try ‘change the stop to 3%’ or ‘remove the target’.")
    return rules


def summarize(r: dict) -> dict:
    mode = r["entry_mode"]
    if mode == "rsi_threshold":

        def threshold(side):
            op = r[f"rsi_{side}_op"]
            value = r[f"rsi_{side}_" + ("above" if op.startswith("g") else "below")]
            return f"RSI({r['rsi_period']}) {OPS[op]} {value:g}"

        entry, exit_rule = threshold("buy"), threshold("sell")
    elif mode == "sma_crossover":
        entry = f"SMA({r['sma_fast']}) > SMA({r['sma_trend']})"
        exit_rule = entry.replace(">", "<")
    else:
        entry = f"Close above prior {r['breakout_window']}-day high"
        exit_rule = f"Close below prior {r['breakout_window']}-day low or SMA({r['sma_fast']})"
    if r["vol_spike_mult"]:
        entry += f" and volume ≥ {r['vol_spike_mult']:g}× 20-day average"
    stop = f"{r['stop_loss_pct']:g}% stop" if r["stop_loss_pct"] else "No stop"
    target = f"{r['take_profit_pct']:g}% target" if r["take_profit_pct"] else "no target"
    return {"Entry": entry, "Exit": exit_rule, "Risk": f"{stop} · {target}"}


def run_test(req: LabRequest, draft: dict, messages: list) -> dict:
    from src.workstation.market_service import fetch_market_payload

    symbol = normalize(req.symbol)
    if not symbol.endswith((".NS", ".BO")):
        raise ValueError("Choose an NSE or BSE stock for the INR account.")
    market = fetch_market_payload(symbol, req.period, "1d")
    bars = market.get("bars") or []
    if not bars:
        raise ValueError("No daily prices available. Check the ticker or change the window.")
    _, equity, metrics = simulate(
        bars,
        draft["slug"],
        symbol,
        req.period,
        capital=req.capital,
        auto_size=True,
        rule_spec=draft["rules"],
        data_source=market.get("source", "unknown"),
    )
    metrics["curve"] = [row["equity"] for row in equity]
    metrics["dates"] = [equity[0]["date"], equity[-1]["date"]]
    for msg in reversed(messages):
        last = (msg.get("lab") or {}).get("result")
        if last and all(last.get(k) == metrics[k] for k in ("symbol", "period", "initial_capital", "snapshot_sha256")):
            metrics["change"] = round(metrics["total_return_pct"] - last["total_return_pct"], 2)
            break
    return metrics


def lab_turn(req: LabRequest) -> dict[str, Any]:
    sess = get_or_create_assistant_thread(req.session_id)
    messages = sess["messages"]
    pending = sess.get("pending_strategy") or {}
    if req.action != "draft" and (
        not pending.get("lab")
        or pending.get("status") != "awaiting_confirmation"
        or pending["proposal_id"] != req.proposal_id
    ):
        raise ValueError("This draft has changed. Reopen the conversation to use the latest rules.")
    result = None
    if req.action == "test":
        draft = pending["draft"]
        result = run_test(req, draft, messages)
        pending["settings"] = req.model_dump(include={"symbol", "period", "capital"})
        reply = "Backtest complete. Compare the net return with buy and hold."
    else:
        refining = req.action == "refine"
        rules = parse_rules(req.message, pending["draft"]["rules"] if refining else None)
        version = pending["version"] + 1 if refining else 1
        digest = hashlib.sha256(json.dumps(rules, sort_keys=True).encode()).hexdigest()[:10]
        name = MODES[rules["entry_mode"]]
        draft = validate_custom_draft(
            {
                "slug": f"lab_{digest}",
                "name": name,
                "rules": rules,
                "description": " · ".join(summarize(rules).values()),
            }
        )
        if not draft["ast_safe"]:
            raise ValueError("The rule preview failed validation.")
        pending = {
            "proposal_id": uuid.uuid4().hex,
            "lab": True,
            "version": version,
            "settings": pending.get("settings", {}) if refining else {},
            "status": "awaiting_confirmation",
            "draft": draft,
            "name": name,
            "slug": draft["slug"],
            "ast_safe": True,
        }
        sess["pending_strategy"] = pending
        reply = "Review the rules before testing. You can revise them in the message box."
    for msg in messages:
        msg["pending_strategy"] = None
    card = {"name": draft["name"], "version": pending["version"], "rules": summarize(draft["rules"]), "result": result}
    card["settings"] = pending.get("settings", {})
    messages.extend(
        [
            {"role": "user", "content": req.message, "ts": time.time()},
            {"role": "assistant", "content": reply, "lab": card, "pending_strategy": pending, "ts": time.time()},
        ]
    )
    persist_assistant_thread(sess)
    return {
        "session_id": sess["session_id"],
        "title": sess["title"],
        "messages": messages,
        "threads": list_assistant_threads(),
    }
