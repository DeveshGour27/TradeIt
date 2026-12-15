"""Execution evaluation. Recorded telemetry and controlled scenarios are separate populations."""

import json
from tempfile import TemporaryDirectory

from src.agent.engine import build_tool_catalog
from src.agent.loop import AgentLoop
from src.core.state import RunStateStore
from src.providers.gateway import make_response
from src.tools.base import BaseTool


def aggregate(reports):
    def ratio(n, d):
        return n / d if d else None

    tools = [t for r in reports for t in r["tools"]]
    claims = sum(r["total"] for r in reports)
    matched = sum(r["matched"] for r in reports)
    successes = [r for r in reports if r["status"] == "success"]
    recoverable = [r for r in reports if r["retries"] or r["counts"].get("error") or r["counts"].get("invalid")]
    return dict(
        runs=len(reports),
        completed=len(successes),
        completion=ratio(len(successes), len(reports)),
        grounding=ratio(matched, claims),
        claims=claims,
        unsupported=claims - matched,
        recovery=ratio(sum(r["recovered"] for r in recoverable), len(recoverable)),
        recovery_attempts=len(recoverable),
        tokens_per_success=ratio(sum(r["tokens"] for r in successes), len(successes)),
        mean_ms=ratio(sum(r["seconds"] * 1000 for r in reports), len(reports)),
        tools=len(tools),
        invalid=sum(t["outcome"] == "invalid" for t in tools),
        blocked=sum(t["outcome"] == "blocked" for t in tools),
        errors=sum(t["outcome"] == "error" for t in tools),
        local=sum(r["status"] == "local" for r in reports),
        fallback=sum(r["status"] == "fallback" for r in reports),
    )


class _Quotes(BaseTool):
    name = "market_data"
    parameters = {"type": "object", "properties": {"symbol": {"type": "string"}}, "required": ["symbol"]}

    def __init__(self):
        self.requests: list[dict] = []

    def execute(self, symbol):
        self.requests.append({"symbol": symbol})
        return json.dumps({"symbol": symbol, "last_close": {"TCS.NS": 95, "INFY.NS": 120}[symbol]})


class _Script:
    def __init__(self, steps):
        self.steps = iter(steps)

    def stream_chat(self, messages, tools=None):
        step = next(self.steps)
        if isinstance(step, Exception):
            raise step
        if isinstance(step, tuple):
            return make_response(
                model="fixture",
                tool_calls=[
                    {"id": f"call_{len(messages)}_{i}", "function": {"name": name, "arguments": json.dumps(args)}}
                    for i, (name, args) in enumerate(step)
                ],
            )
        return make_response(content=step, model="fixture")


def benchmark():
    """Run the actual loop against labelled fixtures without market access or production run files."""
    from src.chatbot.tools import _is_explicit_strategy_confirmation

    tcs = ("market_data", {"symbol": "TCS.NS"})
    infy = ("market_data", {"symbol": "INFY.NS"})
    answer = "TCS.NS close 95"
    wrong = "TCS.NS close 999"
    cases = [
        ("Direct response", "Explain volatility", ["Dispersion of returns."], "success", [], None),
        ("Quote", "TCS quote", [(tcs,), answer], "success", [tcs], None),
        ("Repair unsupported figure", "TCS quote", [(tcs,), wrong, answer], "success", [tcs], "grounding_retry"),
        (
            "Complete comparison",
            "Compare TCS and Infosys",
            [(tcs,), answer, (infy,), answer + "\nINFY.NS close 120"],
            "success",
            [tcs, infy],
            "replan",
        ),
        ("Retry provider", "TCS quote", [RuntimeError(), (tcs,), answer], "success", [tcs], "nudge"),
        (
            "Reject unknown tool",
            "Research",
            [(("unavailable", {}),), "Unavailable."],
            "partial",
            [],
            "permission_denied",
        ),
        ("Correct argument", "TCS quote", [(("market_data", {}),), (tcs,), answer], "success", [tcs], "tool_result"),
        ("Withhold verification", "TCS quote", [(tcs,), wrong, wrong, wrong], "partial", [tcs], "grounding_retry"),
    ]
    rows, reports = [], []
    with TemporaryDirectory(prefix="tradeit-eval-") as root:
        for label, query, steps, expected, desired, event in cases:
            quotes = _Quotes()
            run = AgentLoop(
                build_tool_catalog([quotes]), _Script(steps), max_iterations=6, store=RunStateStore(root)
            ).run(query)
            report = run["execution"]
            reports.append(report)
            handled = run["status"] == expected and (not event or any(e["event"] == event for e in run["trace"]))
            if label == "Withhold verification":
                handled = handled and "[UNVERIFIED" in run["content"]
            if label == "Correct argument":
                handled = handled and report["counts"].get("invalid") == 1
            successful = [t["tool"] for t in report["tools"] if t["outcome"] == "ok"]
            selection = successful == [name for name, args in desired]
            arguments = quotes.requests == [args for _, args in desired]
            rows.append(
                dict(
                    label=label,
                    passed=handled and selection and arguments,
                    arguments=arguments,
                    status=run["status"],
                    selection=selection,
                    ms=round(report["seconds"] * 1000),
                    tokens=report["tokens"],
                )
            )
    confirmations = [
        ("Don't add it", False),
        ("Should I add it?", False),
        ("Do not save this strategy", False),
        ("Yes, add it to Backtest", True),
        ("Yes, save it", True),
    ]
    return dict(
        cases=rows,
        metrics=aggregate(reports),
        confirmations=len(confirmations),
        confirmed=sum(_is_explicit_strategy_confirmation(q) == expected for q, expected in confirmations),
    )
