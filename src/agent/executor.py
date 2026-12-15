"""Bound tool calls, preserve response order and capture successful evidence."""

import json
from collections import Counter

from src.agent.context import trim_tool_content
from src.agent.protocol import _canonical_args
from src.agent.tool_lifecycle import ToolLifecycle
from src.core.grounding import record_tool_artifacts


class ToolExecutor:
    def __init__(self, catalog):
        self.catalog = catalog
        self.lifecycle = ToolLifecycle(catalog)
        self.attempts: Counter = Counter()
        self.executed_write = False

    def execute(self, calls, messages, plan, run_dir, log, cancelled):
        allowed = []
        blocked = {}
        for i, tc in enumerate(calls):
            name = tc["name"]
            key = (name, _canonical_args(tc["arguments"]))
            tool = self.catalog.get(name)
            if i >= 8 or tool is None:
                log("permission_denied", tool=name)
                blocked[i] = "Denied by tool permissions or batch limit."
            elif self.attempts[key] >= 2:
                log("duplicate_block", tool=name)
                blocked[i] = "Duplicate call blocked. Use available evidence or explain the gap."
            else:
                self.attempts[key] += 1
                allowed.append(tc)
        # Mark a possible side effect before dispatch. An artifact error must not replay it.
        self.executed_write |= any(not self.catalog.get(c["name"]).readonly for c in allowed)
        results = iter(self.lifecycle.execute_batch(allowed, cancelled))
        for i, tc in enumerate(calls):
            name = tc["name"]
            if i in blocked:
                result = {"content": blocked[i]}
                outcome = "blocked"
            else:
                result = next(results)
                outcome = next(
                    (k for k in ("invalid", "error", "cached", "replayed", "coalesced") if result.get(k)), "ok"
                )
                if outcome == "ok":
                    args = json.loads(tc["arguments"])
                    record_tool_artifacts(run_dir, name, result["content"], args)
                    plan.observe(name, result["content"], args)
            log("tool_result", tool=name, outcome=outcome, ms=result.get("ms", 0))
            messages.append(
                {"role": "tool", "tool_call_id": tc["id"], "content": trim_tool_content(name, result["content"])}
            )
