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
    fallback_fn: Callable[[], str] | None = None,
) -> tuple[str, dict[str, Any]]:
    """Run core AgentLoop when a live LLM key exists, falling back cleanly if offline/mocked."""
    reply_text = ""
    raw_result: dict[str, Any] = {}

    if gateway_has_live_key(gateway):
        loop = AgentLoop(catalog, gateway, max_iterations=max_iterations)
        raw_result = loop.run(
            user_message,
            history=history or [],
            session_id=session_id,
            system_prompt=system_prompt or None,
        )
        trace = raw_result.get("trace") or []
        trace_models = [str(t.get("model") or "") for t in trace if isinstance(t, dict) and t.get("model")]
        model_used = str(
            raw_result.get("model")
            or (raw_result.get("llm_usage") or {}).get("model")
            or (trace_models[-1] if trace_models else "")
        )
        if model_used != "mock" and raw_result.get("content"):
            reply_text = str(raw_result["content"])

    if not reply_text and fallback_fn is not None:
        reply_text = fallback_fn()

    return reply_text, raw_result
