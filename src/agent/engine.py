"""Domain-agnostic core agentic loop composition & tool-calling helpers."""
from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from src.agent.loop import AgentLoop
from src.tools.base import BaseTool, ToolCatalog


def build_tool_catalog(tools: Sequence[BaseTool]) -> ToolCatalog:
    """Register a sequence of tools into a fresh ToolCatalog instance."""
    catalog = ToolCatalog()
    for tool in tools:
        catalog.register(tool)
    return catalog


def gateway_has_live_key(gateway: Any) -> bool:
    """Return True if any configured provider in the gateway holds an active API key."""
    return any(getattr(p, "api_key", None) for p in getattr(gateway, "providers", []))


def run_agent_turn(
    *,
    catalog: ToolCatalog,
    gateway: Any,
    user_message: str,
    history: list[dict[str, str]] | None = None,
    system_prompt: str = "",
    session_id: str = "",
    max_iterations: int = 6,
    event_callback=None,
    fallback_fn: Callable[[], str] | None = None,
) -> tuple[str, dict[str, Any]]:
    """Run core AgentLoop when a live LLM key exists, falling back cleanly if offline/mocked."""
    reply_text = ""
    raw_result: dict[str, Any] = {}

    if gateway_has_live_key(gateway):
        loop = AgentLoop(catalog, gateway, max_iterations=max_iterations, event_callback=event_callback)
        raw_result = loop.run(
            user_message,
            history=history or [],
            session_id=session_id,
            system_prompt=system_prompt or None,
        )
        # A fallback may propose or run a backtest. Never replay an attempted write.
        if raw_result.get("status") not in ("failed", "fallback") or raw_result.get("wrote"):
            return str(raw_result.get("content") or ""), raw_result

    if fallback_fn is not None:
        reply_text = fallback_fn()
        raw_result["fallback_used"] = True
    return reply_text, raw_result
