"""Read-only, deterministic portfolio scenarios in Assistant conversations."""

import math
import re
import time
from typing import Any

from src.chatbot.store import (
    get_or_create_assistant_thread,
    list_assistant_threads,
    persist_assistant_thread,
)
from src.trading.indian_fees import compute_fees
from src.trading.paper_engine import read_portfolio_snapshot
from src.trading.ticker import normalize

INTRO = r"(?:what (?:(?:happens|would happen) (?:to my portfolio )?)?if|suppose|imagine|simulate)"
PREFIX = rf"(?:{INTRO}\s+)?"
TICKER = r"[a-z0-9][a-z0-9&-]{0,23}(?:\.(?:ns|bo))?"
TRADE = re.compile(
    PREFIX + rf"(?:i\s+)?(buy|bought|sell|sold)\s+(\d{{1,8}})\s+(?:shares?\s+(?:of\s+)?)?({TICKER})(?:\s+shares?)?"
)
MOVE = re.compile(
    rf"(?:the |my )?({TICKER}|all (?:my )?(?:stocks|holdings|positions)|largest (?:stock|holding|position)|whole portfolio)"
    r"\s+(?:(falls?|drops?|declines?|loses?|crash(?:es)?|go(?:es)? down|down|rises?|gains?|jumps?|go(?:es)? up|up)\s+(?:by )?)?"
    r"([+-]?\d{1,4}(?:\.\d{1,4})?)\s*%"
)
HELP = "Try “What if all holdings fall 10%?”, “TCS -5% and INFY +3%” or “What if I buy 10 RELIANCE?”"


def is_hypothesis(message: str) -> bool:
    text = message.strip().lower()
    return bool(
        re.match(INTRO + r"\b", text)
        and re.search(r"%|\b(?:buy|sell|bought|sold|holdings?|portfolio|positions?)\b", text)
    )


def parse_question(message: str) -> dict:
    text = " ".join(message.lower().replace("−", "-").strip(" .!?\n").split())
    trade = TRADE.fullmatch(text)
    if trade:
        symbol = normalize(trade[3])
        qty = int(trade[2])
        if qty < 1 or not symbol.endswith((".NS", ".BO")):
            raise ValueError("Use a positive whole share count and an NSE or BSE ticker.")
        return {"side": "BUY" if trade[1] in ("buy", "bought") else "SELL", "symbol": symbol, "qty": qty}
    text = re.sub("^" + PREFIX, "", text, count=1)
    moves: dict[str, float] = {}
    for part in re.split(r"\s*(?:,|\band\b)\s*", text):
        m = MOVE.fullmatch(part)
        if not m:
            raise ValueError(HELP)
        subject, verb, raw = m.groups()
        if subject in (
            "portfolio",
            "whole portfolio",
            "stocks",
            "holdings",
            "positions",
            "market",
            "everything",
        ) or subject.startswith("all "):
            key = "all"
        elif subject.startswith("largest "):
            key = "largest"
        else:
            key = subject.upper()
        if not verb and not raw.startswith(("+", "-")):
            raise ValueError("Specify a direction, such as +5% or -5%.")
        down = verb and verb.startswith(("fall", "drop", "declin", "los", "crash", "go down", "goes down", "down"))
        if verb and ((down and raw.startswith("+")) or (not down and raw.startswith("-"))):
            raise ValueError("The sign and direction conflict. Use a signed percentage alone.")
        change = -abs(float(raw)) if down else float(raw)
        if not -100 <= change <= 1000 or key in moves:
            raise ValueError("Use one change per holding between -100% and +1000%.")
        moves[key] = change
    if len(moves) > 1 and ("all" in moves or "largest" in moves):
        raise ValueError("Use named stocks for a combined scenario.")
    return {"moves": moves}


def snapshot(scenario: dict) -> tuple[float, list, dict]:
    from src.workstation.market_service import _latest_cached_prices

    cash, positions = read_portfolio_snapshot()
    symbols = {p["symbol"] for p in positions}
    if "symbol" in scenario:
        symbols.add(scenario["symbol"])
    return cash, positions, _latest_cached_prices(sorted(symbols))


def evaluate(scenario: dict, cash: float, positions: list, prices: dict) -> dict[str, Any]:
    held = {p["symbol"]: p for p in positions}
    if "symbol" in scenario:
        held.setdefault(scenario["symbol"], {"qty": 0, "product": "DELIVERY"})
    rows: dict[str, dict] = {}
    for symbol, p in held.items():
        mark = prices.get(symbol)
        fallback = not mark or not math.isfinite(mark) or mark <= 0
        price = float(p.get("avg_price", 0) if fallback else (mark or 0))
        if not math.isfinite(price) or price <= 0:
            raise ValueError(f"No reference price for {symbol}. Try another ticker.")
        rows[symbol] = dict(
            symbol=symbol,
            qty=p["qty"],
            after_qty=p["qty"],
            price=price,
            after_price=price,
            fallback=fallback,
            before=price * p["qty"],
        )
    fees = 0.0
    after_cash = cash
    if "side" in scenario:
        symbol, qty, side = scenario["symbol"], scenario["qty"], scenario["side"]
        row = rows[symbol]
        if side == "SELL" and qty > row["qty"]:
            raise ValueError(f"You only hold {row['qty']:g} shares of {symbol}.")
        product = held[symbol].get("product") if side == "SELL" else "DELIVERY"
        fees = compute_fees(qty, row["price"], side, product or "DELIVERY").total
        delta = qty if side == "BUY" else -qty
        after_cash = cash - delta * row["price"] - fees
        if after_cash < 0:
            raise ValueError(f"This scenario needs ₹{-after_cash:,.2f} more cash after costs.")
        row["after_qty"] += delta
        title = f"{side.title()} {qty} {symbol}"
    else:
        changes: dict[str, float] = {}
        labels = []
        for target, change in scenario["moves"].items():
            if target == "all":
                symbols = list(rows)
                label = "All holdings"
            elif not rows:
                raise ValueError("Your portfolio is all cash. Try “What if I buy 10 RELIANCE?”")
            elif target == "largest":
                symbols = [max(rows, key=lambda s: rows[s]["before"])]
                label = symbols[0]
            else:
                symbols = [s for s in rows if target in (s, s.split(".")[0])]
                if len(symbols) != 1:
                    raise ValueError(f"Choose one held ticker for {target}. Holdings include {', '.join(rows)}.")
                label = symbols[0]
            labels.append(f"{label} {change:+g}%")
            for s in symbols:
                if s in changes:
                    raise ValueError(f"Use one move for {s}.")
                changes[s] = change
                rows[s]["after_price"] *= 1 + change / 100
        title = " · ".join(labels)
    before = cash + sum(row["before"] for row in rows.values())
    for row in rows.values():
        row["after"] = row["after_qty"] * row["after_price"]
    after = after_cash + sum(row["after"] for row in rows.values())
    for row in rows.values():
        row["weight"] = round(row["before"] / before * 100, 2) if before else 0
        row["after_weight"] = round(row["after"] / after * 100, 2) if after else 0
        for key in ("price", "after_price", "before", "after"):
            row[key] = round(row[key], 2)
    return dict(
        title=title,
        before=round(before, 2),
        after=round(after, 2),
        cash=round(cash, 2),
        after_cash=round(after_cash, 2),
        delta=round(after - before, 2),
        pct=round((after - before) / before * 100, 3) if before else None,
        fees=round(fees, 2),
        trade="side" in scenario,
        rows=sorted(rows.values(), key=lambda r: -r["after"]),
    )


def hypothesis_turn(session_id: str | None, message: str) -> dict:
    sess = get_or_create_assistant_thread(session_id)
    messages = sess["messages"]
    if not message.strip() or len(message) > 500:
        raise ValueError(HELP)
    scenario = parse_question(message)
    result = evaluate(scenario, *snapshot(scenario))
    delta = result["delta"]
    direction = "gain" if delta > 0 else "lose"
    reply = (
        f"Your paper portfolio would {direction} ₹{abs(delta):,.2f}."
        if delta
        else "Your portfolio value would stay the same."
    )
    if not result["rows"]:
        reply = "Your portfolio is all cash, so stock moves have no effect. Try a hypothetical purchase."
    elif result["trade"]:
        reply += " At the same reference price, only estimated trading costs change net value."
    messages.extend(
        [
            {"role": "user", "content": message, "ts": time.time()},
            {"role": "assistant", "content": reply, "hypothesis": result, "ts": time.time()},
        ]
    )
    persist_assistant_thread(sess)
    return {
        "session_id": sess["session_id"],
        "title": sess["title"],
        "messages": messages,
        "reply": reply,
        "hypothesis": result,
        "threads": list_assistant_threads(),
        "ui_actions": [],
    }
