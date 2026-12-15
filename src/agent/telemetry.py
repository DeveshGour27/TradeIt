"""Stable public execution metrics, excluding raw arguments and tool output."""

from collections import Counter


def execution_report(status, trace, usage, grounding, plan, seconds, model):
    tools = [event for event in trace if event.get("event") == "tool_result"]
    counts = Counter(t["outcome"] for t in tools)
    retries = sum(e.get("event") in ("nudge", "grounding_retry", "replan") for e in trace)
    return {
        "status": status,
        "model": model,
        "seconds": round(seconds, 3),
        "iterations": max((e.get("iter", 0) for e in trace), default=0),
        "tokens": usage.get("total_tokens", 0),
        "estimated": any(e.get("estimated") for e in trace),
        "retries": retries,
        "recovered": bool(retries or counts["error"] or counts["invalid"]) and status == "success",
        "matched": grounding.get("matched", 0),
        "total": grounding.get("total", 0),
        "tools": tools,
        "counts": dict(counts),
        "plan": plan.report(),
        "events": [
            {"iter": e.get("iter"), "event": e["event"]}
            for e in trace
            if e.get("event") in ("nudge", "grounding_retry", "replan", "compaction", "token_budget_exhausted")
        ],
    }
