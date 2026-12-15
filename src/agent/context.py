"""Bound context without splitting an assistant request from its tool responses."""

import json


def compact(messages, meter, schemas, summarize, force=False):
    tool_msgs = [m for m in messages if m.get("role") == "tool"]
    for m in tool_msgs[:-4] if len(tool_msgs) > 6 else []:
        if len(m.get("content", "")) > 200:
            m["content"] = m["content"][:200] + "...[pruned]"
    for m in messages:
        if m.get("role") == "assistant" and len(m.get("content") or "") > 1000:
            m["content"] = m["content"][:500] + "\n...[collapsed]...\n" + m["content"][-200:]
    budget, size = meter.budget_for(messages, len(json.dumps(schemas)))
    if not force and size <= budget.compact_at:
        return

    # Group consecutive tool results with the assistant that requested them.
    groups: list[list[dict]] = []
    for msg in messages[1:]:
        if msg["role"] == "tool":
            if groups and groups[-1][0].get("tool_calls"):
                groups[-1].append(msg)
        else:
            groups.append([msg])
    if not groups:
        return
    tail = groups.pop()
    while groups and len(tail) < 4 and meter.tokens(groups[-1] + tail) < budget.tail_tokens:
        tail = groups.pop() + tail
    if groups:
        prefix = [m for group in groups for m in group]
        summary = summarize(prefix)
        if summary:
            tail.insert(0, {"role": "user", "content": "[Earlier context, reference only]\n" + summary[:2400]})
        else:
            # Keep the last actual request even if summarization failed.
            last = next((m for m in reversed(prefix) if m["role"] == "user"), None)
            if last:
                tail.insert(0, last)
    messages[:] = [messages[0], *tail]


def trim_tool_content(tool_name: str, raw_content: str) -> str:
    """Keep long OHLCV/statement JSON compact in prompt context so free-tier 8k TPM providers don't 413."""
    if not raw_content or len(raw_content) <= 2600:
        return raw_content
    if tool_name == "market_data":
        try:
            data = json.loads(raw_content)
            bars = data.get("bars") or []
            if isinstance(bars, list) and len(bars) > 10:
                closes = [float(b["close"]) for b in bars if isinstance(b.get("close"), (int, float))]
                highs = [float(b["high"]) for b in bars if isinstance(b.get("high"), (int, float))]
                lows = [float(b["low"]) for b in bars if isinstance(b.get("low"), (int, float))]
                compact = {
                    "symbol": data.get("symbol"),
                    "period": data.get("period"),
                    "interval": data.get("interval"),
                    "bar_count": len(bars),
                    "start_date": data.get("start_date"),
                    "end_date": data.get("end_date"),
                    "last_close": data.get("last_close"),
                    "period_high": round(max(highs), 2) if highs else None,
                    "period_low": round(min(lows), 2) if lows else None,
                    "period_return_pct": round(((closes[-1] - closes[0]) / closes[0]) * 100.0, 2)
                    if len(closes) >= 2 and closes[0]
                    else None,
                    "recent_bars_tail_8": bars[-8:],
                }
                return json.dumps(compact, default=str)
        except Exception:
            pass
    if tool_name == "stock_fundamentals":
        try:
            data = json.loads(raw_content)
            cols = list(data.get("columns") or [])[:2]
            stmt = data.get("data") or {}
            if cols and isinstance(stmt, dict):
                trimmed = {
                    col: {
                        k: v for k, v in list((stmt.get(col) or {}).items())[:18] if v is not None and str(v) != "nan"
                    }
                    for col in cols
                }
                return json.dumps({"columns": cols, "data": trimmed}, default=str)[:2600]
        except Exception:
            pass
    return raw_content[:2400] + "...[truncated]"
