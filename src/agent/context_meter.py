"""Estimate prompt size separately from provider-reported token consumption."""

import json
from dataclasses import dataclass


def estimate_tokens(messages, tool_schema_tokens=0):
    return (sum(len(json.dumps(m, default=str)) for m in messages) // 4) + (tool_schema_tokens // 4)


@dataclass
class CompactionBudget:
    window: int
    micro_at: int  # prune old results first
    collapse_at: int  # fold long text blocks
    compact_at: int  # LLM auto summary
    tail_tokens: int = 2500  # provider-aware tail (free-tier default)


class ContextMeter:
    def __init__(self, budget_tokens=6000, tail_tokens=2500):
        self.budget = budget_tokens
        self.static_tokens = 0
        self.learned_window = None
        self.tail_tokens = tail_tokens

    def tokens(self, messages, tool_schema_tokens=0):
        return estimate_tokens(messages, tool_schema_tokens) + self.static_tokens

    def budget_for(self, messages, tool_schema_tokens=0, tail_tokens=None):
        t = self.tokens(messages, tool_schema_tokens)
        tt = tail_tokens or self.tail_tokens
        window = self.learned_window or self.budget
        return CompactionBudget(
            window=window,
            micro_at=int(window * 0.70),
            collapse_at=int(window * 0.80),
            compact_at=int(window * 0.95),
            tail_tokens=tt,
        ), t

    def should_microcompact(self, current, target):
        return current > target

    def learn_window(self, stated):
        self.learned_window = stated
