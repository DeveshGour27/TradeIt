"""Single ReAct AgentLoop — shared by CLI, API, Swarm."""
import json, threading, time
from typing import Any, Callable, Optional
from src.agent.context_meter import ContextMeter, estimate_tokens
from src.agent.tool_loading import prepare_catalog
from src.agent.tool_lifecycle import ToolLifecycle
from src.providers.gateway import FreeTierGateway
from src.core.grounding import grounding_check
from src.core.state import RunStateStore
from pathlib import Path


class MockGateway:
    """Minimal mock gateway for when no LLM API keys are configured.

    Returns deterministic responses suitable for tool-use and synthesis.
    Designed to work without GROQ_API_KEY/MISTRAL_API_KEY/OPENROUTER_API_KEY."""

    def chat(self, messages, tools=None, stream=True, **kw):
        content = self._extract_user_message(messages)
        if tools:
            return self._tool_response(messages, tools)
        if not content or "<system>" in content:
            return self._nudge_response(messages)
        return self._generic_response(content)

    def _extract_user_message(self, messages):
        for m in reversed(messages):
            if m.get("role") == "user":
                return m.get("content", "") or ""
        return ""

    def _tool_response(self, messages, tools):
        tool_name = tools[-1]["function"]["name"]
        args = tools[-1]["function"].get("arguments", "{}")
        query = ""
        try:
            import json as _json
            a = _json.loads(args)
            query = a.get("query", a.get("symbol", "")) if isinstance(a, dict) else ""
        except Exception:
            query = ""
        query_lower = query.lower()
        if "reliance" in query_lower or "reliance. ns" in query_lower:
            resp_text = "RELIANCE (RELIANCE.NS): Bullish outlook. Strong fundamentals, growing revenue, favorable market conditions for buy. Price trends positive over last 6 months."
        elif "buy" in query_lower:
            resp_text = "BUY signal detected. Market showing positive momentum. Consider entry on dips."
        elif "sell" in query_lower:
            resp_text = "SELL signal detected. Valuation concerns, rising debt levels. Consider reducing exposure."
        else:
            resp_text = f"Analysis of: {query or 'unspecified topic'}. Mixed signals observed. Further research recommended."
        # Return dict that mimics OpenAI response structure — NO tool_calls to avoid actual execution
        msg = {"content": resp_text, "tool_calls": []}
        return {
            "choices": [{"message": msg, "index": 0, "finish_reason": "stop"}],
            "model": "mock",
            "usage": {"total_tokens": 100, "prompt_tokens": 50, "completion_tokens": 50}
        }

    def _nudge_response(self, messages):
        msg = {"content": "<system>Try again with fresh context.</system>", "tool_calls": []}
        return {
            "choices": [{"message": msg, "index": 0, "finish_reason": "stop"}],
            "model": "mock",
            "usage": {"total_tokens": 0, "prompt_tokens": 0, "completion_tokens": 0}
        }

    def _generic_response(self, content):
        txt = (content or "")[:200] + "..." if content else "No content"
        msg = {"content": txt, "tool_calls": []}
        return {
            "choices": [{"message": msg, "index": 0, "finish_reason": "stop"}],
            "model": "mock",
            "usage": {"total_tokens": 100, "prompt_tokens": 50, "completion_tokens": 50}
        }


def _safe_get(d, *keys, default=None):
    """Safely get nested dict values."""
    for k in keys:
        if isinstance(d, dict) and k in d:
            d = d[k]
        else:
            return default
    return d


class AgentLoop:
    def __init__(self, catalog, gateway: FreeTierGateway | None, max_iterations=20,
                 event_callback=None, cancel_event=None):
        self.catalog = prepare_catalog(catalog)
        self.gateway = gateway or MockGateway()
        self.max_iterations = max_iterations
        self._emit = event_callback or (lambda t, d: None)
        self._cancel = cancel_event or threading.Event()
        self.lifecycle = ToolLifecycle(self.catalog)
        self.meter = ContextMeter(budget_tokens=6000)
        self._previous_summary = ""
        self._run_iteration = 0
        self._llm_usage = {"total_tokens": 0, "prompt_tokens": 0, "completion_tokens": 0}
        self._trace: list[dict] = []
        self._run_dir: Path | None = None
        # Stall watchdog
        self._stall_watchdog = threading.Thread(
            target=self._stall_watchdog_loop, daemon=True)
        self._stall_watchdog.start()

    def cancel(self):
        self._cancel.set()

    def _stall_watchdog_loop(self):
        import time as _time
        for _ in range(self.max_iterations * 6 + 1):
            if self._cancel.is_set():
                break
            _time.sleep(5)
            if self._run_iteration == 0 and _time.time() > 30:
                self._cancel.set()
                self._emit("swarm_error", {"code": "stall_watchdog", "msg": "AgentLoop stalled — forcing cancel"})
                break

    def run(self, user_message, history=None, session_id="") -> dict:
        history = history or []
        messages = [{"role": "system", "content": self._system_prompt()}]
        messages += history
        messages.append({"role": "user", "content": user_message})

        # Initialize run dir and persistence
        from src.core.state import RunStateStore
        store = RunStateStore()
        self._run_dir = store.create_run_dir()
        store.save_request(self._run_dir, user_message, {"catalog": self.catalog.tool_names})
        store.write_manifest(self._run_dir, self._system_prompt(), self.catalog.tool_names)

        iteration = 0
        final_content = ""
        react_trace = []
        grounding_retries = 0
        MAX_GROUNDING_RETRIES = 2
        try:
            while iteration < self.max_iterations and not self._cancel.is_set():
                iteration += 1
                self._run_iteration += 1
                self._trace.append({"iter": iteration, "msg_type": "start", "msg_len": len(str(user_message))})
                self._compact(messages)
                tool_defs = self.catalog.schemas()
                try:
                    resp = self.gateway.chat(messages, tools=tool_defs if tool_defs else None)
                except Exception as e:
                    self._emit("content_filter", {"error": str(e), "retry": True})
                    messages.append({"role": "user", "content": "<system>Try again with fresh context.</system>"})
                    grounding_retries = 0
                    self._trace.append({"iter": iteration, "event": "nudge", "reason": "content_filter"})
                    self._append_trace_to_run({"iter": iteration, "event": "nudge", "reason": "content_filter"})
                    continue

                usage = _safe_get(resp, "usage")
                if usage:
                    self._llm_usage["total_tokens"] += usage.get("total_tokens", 0) or 0
                    self._llm_usage["prompt_tokens"] += usage.get("prompt_tokens", 0) or 0
                    self._llm_usage["completion_tokens"] += usage.get("completion_tokens", 0) or 0
                self._append_trace_to_run({"iter": iteration, "event": "llm_call", "model": _safe_get(resp, "model", default="mock"),
                                           "usage": usage})

                choice = _safe_get(resp, "choices", default=[])
                if not choice:
                    final_content = ""
                    break
                choice = choice[0] if isinstance(choice, list) else choice
                msg = _safe_get(choice, "message", default={})
                if msg.get("tool_calls"):
                    tc_list = [{"id": tc.get("id"), "name": tc.get("function", {}).get("name"),
                                "arguments": tc.get("function", {}).get("arguments")} for tc in msg.get("tool_calls", [])]
                    assistant_msg = {"role": "assistant", "content": _safe_get(msg, "content", default=""),
                                     "tool_calls": [{"id": tc.get("id", ""), "type": tc.get("type", "function"),
                                                     "function": {"name": tc.get("function", {}).get("name", ""),
                                                                 "arguments": tc.get("function", {}).get("arguments", "")}}
                                                     for tc in tc_list if tc]}
                    messages.append(assistant_msg)
                    results = self.lifecycle.execute_batch(tc_list)
                    for r in results:
                        messages.append({"role": "tool", "tool_call_id": r.get("tool_call_id", ""), "content": r.get("content", "")})
                    react_trace.append({"iter": iteration, "tools": [r.get("name", "") for r in results]})
                    self._trace.append({"iter": iteration, "event": "tool_calls", "tools": [r.get("name", "") for r in results]})
                    self._append_trace_to_run({"iter": iteration, "event": "tool_exec", "tools": [r.get("name", "") for r in results]})
                else:
                    final_content = _safe_get(msg, "content", default="")
                    try:
                        if self._run_dir and self._run_dir.exists():
                            gr = grounding_check(final_content, self._run_dir)
                            self._trace.append({"iter": iteration, "event": "grounding_result", "verified": gr.get("verified", True)})
                            if not gr.get("verified", True) and grounding_retries < MAX_GROUNDING_RETRIES:
                                grounding_retries += 1
                                messages.append({"role": "assistant", "content": final_content})
                                messages.append({"role": "user", "content": f"<system>Grounding failed: {gr.get('reason','')}. Mismatches: {gr.get('mismatches',[])}. Correct numbers to match run artifacts, or state [UNVERIFIED].</system>"})
                                self._append_trace_to_run({"iter": iteration, "event": "grounding_retry", "reason": gr.get("reason", "")})
                                continue
                            if not gr.get("verified", True):
                                final_content = final_content + "\n\n[UNVERIFIED: some claims could not be verified against run artifacts]"
                        else:
                            self._trace.append({"iter": iteration, "event": "grounding_skipped", "reason": "no_run_dir"})
                    except Exception as e:
                        self._trace.append({"iter": iteration, "event": "grounding_error", "error": str(e)})
                    react_trace.append({"iter": iteration, "answer": final_content[:200]})
                    break
            if not final_content:
                final_content = "Max iterations reached without final answer."
        except Exception as e:
            self._trace.append({"iter": iteration, "event": "exception", "error": str(e)})
            return {"status": "failed", "error": str(e), "content": final_content, "iterations": iteration,
                    "llm_usage": self._llm_usage, "trace": self._trace,
                    "run_dir": str(self._run_dir) if self._run_dir else None}
        if self._run_dir:
            try:
                store.mark_success(self._run_dir)
                self._append_trace_to_run({"iter": iteration, "event": "complete",
                                           "final_content_len": len(final_content),
                                               "llm_usage": self._llm_usage})
                store.append_trace(self._run_dir, self._trace[-1] if self._trace else {})
            except Exception:
                pass
        self._trace.append({"iter": iteration, "event": "complete", "final_content_len": len(final_content)})
        return {"status": "success", "content": final_content, "iterations": iteration,
                "react_trace": react_trace, "llm_usage": self._llm_usage, "trace": self._trace,
                "run_dir": str(self._run_dir)}

    def _append_trace_to_run(self, entry: dict):
        from src.core.state import RunStateStore
        store = RunStateStore()
        if self._run_dir and self._run_dir.exists():
            try:
                store.append_trace(self._run_dir, entry)
            except Exception:
                pass

    def get_usage(self) -> dict:
        return dict(self._llm_usage)

    def get_trace(self) -> list:
        return list(self._trace)

    def _system_prompt(self) -> str:
        return ("You are a helpful trading research assistant. Use tools when needed. "
                "Catalog:\n" + self.catalog.catalog_text())

    def _compact(self, messages):
        tool_msgs = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
        if len(tool_msgs) > 6:
            for i in tool_msgs[:-4]:
                if isinstance(messages[i].get("content"), str) and len(messages[i]["content"]) > 200:
                    messages[i]["content"] = messages[i]["content"][:200] + "...[pruned]"
        for m in messages:
            if m.get("role") == "assistant" and isinstance(m.get("content"), str) and len(m["content"]) > 1000:
                m["content"] = m["content"][:500] + "\n...[collapsed]...\n" + m["content"][-200:]
        t = self.meter.tokens(messages, 0)
        budget, _ = self.meter.budget_for(messages, 0)
        if t > budget.compact_at:
            self._auto_compact(messages)

    def _auto_compact(self, messages):
        import threading
        result = {"summary": None}
        def _run():
            try:
                resp, _, _ = self.gateway.chat(
                    [{"role": "user", "content": "Summarize this conversation concisely, preserving key findings, numbers, and decisions:\n" + json.dumps(messages[1:], default=str)}],
                    stream=False, tools=None)
                result["summary"] = resp.choices[0].message.content
            except Exception:
                result["summary"] = None
        th = threading.Thread(target=_run, daemon=True)
        th.start()
        th.join(timeout=30)
        if th.is_alive() or not result["summary"]:
            if len(messages) > 4:
                kept = [messages[0]] + messages[1:3] + messages[-2:]
                messages.clear()
                messages.extend(kept)
            return
        summary = result["summary"]
        system = messages[0]
        tail = messages[-4:] if len(messages) > 4 else messages[1:]
        messages.clear()
        messages.append(system)
        messages.append({"role": "user", "content": f"[Conversation compressed]\n{summary}"})
        messages.extend(tail)
        t2 = self.meter.tokens(messages, 0)
        budget2, _ = self.meter.budget_for(messages, 0)
        if t2 > budget2.compact_at:
            for m in messages:
                if m.get("role") == "assistant" and isinstance(m.get("content"), str):
                    if len(m["content"]) > 800:
                        m["content"] = m["content"][:500] + "\n...[folded]...\n" + m["content"][-200:]

    def _nudge(self, messages, reason: str = "empty_response"):
        messages.append({"role": "user", "content": f"<system>Try again: {reason}. Regenerate with the same context.</system>"})

    def get_usage(self) -> dict:
        return dict(self._llm_usage)

    def get_trace(self) -> list:
        return list(self._trace)
