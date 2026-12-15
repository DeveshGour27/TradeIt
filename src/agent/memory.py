"""Retrieve prior research from the current conversation only. Old text is never current evidence."""

import re
from datetime import datetime, timezone

from src.agent.planner import symbols_in

RECALL = re.compile(
    r"\b(previous(?:ly)?|last (?:time|week|month|report)|earlier|recall|remember|since then|before)\b", re.I
)


def retrieve(messages, query, limit=3):
    """Rank completed research turns by ticker, topic and recency without a second datastore."""
    symbols = set(symbols_in(query))
    terms = set(re.findall(r"\b[a-z]{5,}\b", query.lower()))
    ranked = []
    for i, (prompt, answer) in enumerate(zip(messages, messages[1:])):
        if prompt.get("role") != "user" or answer.get("role") != "assistant":
            continue
        if answer.get("pending_order") or answer.get("pending_strategy"):
            continue
        content = answer.get("content", "")
        if answer.get("execution", {}).get("status") in ("failed", "timeout", "cancelled") or not content:
            continue
        question = prompt.get("content", "")
        prior_symbols = set(symbols_in(question))
        overlap = symbols & prior_symbols
        if symbols and not overlap:
            continue
        shared = terms.intersection(re.findall(r"\b[a-z]{5,}\b", question.lower()))
        if not (overlap or shared or RECALL.search(query)):
            continue
        if not prior_symbols and not re.search(r"analysis|research|backtest|portfolio|market|risk", question, re.I):
            continue
        ts = answer.get("ts")
        day = datetime.fromtimestamp(ts, timezone.utc).date().isoformat() if ts else "Earlier turn"
        ranked.append(
            (len(overlap) * 10 + len(shared), i, dict(day=day, question=question[:180], excerpt=content[:650]))
        )
    return [row[2] for row in sorted(ranked, reverse=True)[:limit]]


def history_for(messages, query):
    # Recent exchanges are already included verbatim. Retrieve older relevant turns separately.
    cutoff = max(0, len(messages) - 6)
    memory = retrieve(messages[:cutoff], query)
    history = [
        {"role": m["role"], "content": m["content"]}
        for m in messages[cutoff:]
        if m.get("role") in ("user", "assistant")
    ]
    return history, memory
