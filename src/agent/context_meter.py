"""Real token metering + compaction budget for free-tier limits."""
import json
from dataclasses import dataclass

def estimate_tokens(messages, tool_schema_tokens=0):
    return (sum(len(json.dumps(m, default=str)) for m in messages) // 4) + (tool_schema_tokens // 4)

@dataclass
class CompactionBudget:
    window: int
    micro_at: int
    collapse_at: int
    compact_at: int

class ContextMeter:
    def __init__(self, budget_tokens=6000):
        self.budget = budget_tokens
        self.static_tokens = 0
        self.learned_window = None

    def tokens(self, messages, tool_schema_tokens=0):
        return estimate_tokens(messages, tool_schema_tokens) + self.static_tokens

    def budget_for(self, messages, tool_schema_tokens=0):
        t = self.tokens(messages, tool_schema_tokens)
        return CompactionBudget(
            window=self.learned_window or self.budget,
            micro_at=int(self.budget * 0.75),
            collapse_at=int(self.budget * 0.85),
            compact_at=int(self.budget * 0.95),
        ), t

    def should_microcompact(self, current, target):
        return current > target

    def learn_window(self, stated):
        self.learned_window = stated
