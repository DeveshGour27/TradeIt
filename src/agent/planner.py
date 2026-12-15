"""Small, capability-aware research plans. Planning never grants tools or executes actions."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from src.trading.symbols import SYMBOL_CATALOG
from src.trading.ticker import KNOWN_GLOBAL_TICKERS, normalize

_ALIASES = {
    s["symbol"].split(".")[0].lower(): s["symbol"]
    for s in SYMBOL_CATALOG
    if s["symbol"].endswith(".NS") and len(s["symbol"]) > 5
}
_ALIASES.update(infosys="INFY.NS", reliance="RELIANCE.NS", tcs="TCS.NS", nifty="^NSEI", sensex="^BSESN")


def symbols_in(text: str) -> list[str]:
    found = []
    for word in re.findall(r"[\w&-]+(?:\.NS|\.BO)?", text, re.I):
        sym = word if word in KNOWN_GLOBAL_TICKERS else _ALIASES.get(word.lower())
        if word.upper().endswith((".NS", ".BO")):
            sym = word.upper()
        if sym and sym not in found:
            found.append(sym)
    return found[:8]


@dataclass
class ResearchPlan:
    intent: str = "direct"
    tasks: dict[str, str] = field(default_factory=dict)
    completed: set[str] = field(default_factory=set)

    @classmethod
    def build(cls, query, available):
        symbols = symbols_in(query)
        q = query.lower()
        plan = cls()
        if re.search(r"\b(?:backtest|simulate)\b", q) and not re.search(r"\b(?:save|register|add|list|explain)\b", q):
            for name in ("run_backtest_action", "backtest"):
                if name in available:
                    plan.intent = "backtest"
                    plan.tasks["Historical simulation"] = name
                    break
            return plan
        compare = len(symbols) >= 2 and re.search(r"\b(compare|comparison|vs|versus|between|rank)\b", q)
        fundamentals = re.search(r"\b(fundamentals?|valuation|revenue|profitability|earnings)\b", q)
        quote = symbols and re.search(r"\b(price|quote|close|trend|rsi|technicals?)\b", q)
        news = re.search(r"\b(news|headlines?|catalysts?)\b", q)
        if re.search(r"\b(draft|place|register|save|propose|swarm|committee)\b", q):
            return plan
        if not (compare or quote or news or (symbols and fundamentals)):
            return plan
        plan.intent = "comparison" if compare else "research"
        for symbol in symbols:
            for label, name, needed in (
                ("Market", "market_data", compare or quote),
                ("Fundamentals", "stock_fundamentals", fundamentals),
            ):
                tool = "fetch_mentioned_data" if "fetch_mentioned_data" in available else name
                if needed and tool in available:
                    plan.tasks[f"{label} · {symbol}"] = tool
        if news:
            for name in ("web_search_action", "web_search"):
                if name in available:
                    plan.tasks["Recent news"] = name
                    break
        return plan

    def observe(self, name, content, args):
        try:
            payload = json.loads(content)
        except (ValueError, TypeError):
            return
        for task, tool in self.tasks.items():
            if name != tool or not payload:
                continue
            label, _, symbol = task.partition(" · ")
            if symbol:
                if not isinstance(payload, dict):
                    continue
                if name == "fetch_mentioned_data":
                    item = (payload.get(label.lower()) or {}).get(symbol)
                else:
                    try:
                        actual = normalize(payload.get("symbol") or args.get("symbol", ""))
                    except ValueError:
                        continue
                    item = payload if actual == symbol else None
                if not isinstance(item, dict) or not item or item.get("error"):
                    continue
                if label == "Fundamentals" and not any(v is not None for v in item.values()):
                    continue
                if label == "Market" and not (
                    item.get("close")
                    or item.get("last_close")
                    or item.get("bars")
                    or (item.get("summary") or {}).get("last_close")
                ):
                    continue
            self.completed.add(task)

    def missing(self):
        return [task for task in self.tasks if task not in self.completed]

    def instruction(self):
        return ", ".join(f"{task} via {self.tasks[task]}" for task in self.missing())

    def report(self):
        return {
            "intent": self.intent,
            "steps": [
                {"task": task, "tool": tool, "done": task in self.completed} for task, tool in self.tasks.items()
            ],
        }
