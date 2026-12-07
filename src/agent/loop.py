"""Single ReAct AgentLoop — shared by CLI, API, Swarm."""
import json
import threading
import time
from pathlib import Path
from typing import Any
from src.agent.context_meter import ContextMeter
from src.agent.tool_loading import prepare_catalog
from src.agent.tool_lifecycle import ToolLifecycle
from src.providers.gateway import FreeTierGateway
from src.core.grounding import grounding_check, record_tool_artifacts
from src.core.state import RunStateStore


class MockGateway:
    """Minimal mock gateway for when no LLM API keys are configured."""

    def stream_chat(self, messages, tools=None, **kw):
        return self.chat(messages, tools=tools, stream=True, **kw)

    def chat(self, messages, tools=None, stream=True, **kw):
        content = self._extract_user_message(messages)
        if tools:
            return self._tool_response(content)
        if not content:
            return self._nudge_response()
        return self._generic_response(content)

    def _extract_user_message(self, messages):
        for m in reversed(messages):
            if m.get("role") == "user":
                return m.get("content", "") or ""
        return ""

    def _tool_response(self, query: str):
        query_lower = (query or "").lower()
        if "reliance" in query_lower:
            resp_text = "RELIANCE (RELIANCE.NS): Bullish outlook. Strong fundamentals, growing revenue, favorable market conditions for buy. Price trends positive over last 6 months."
        elif "buy" in query_lower:
            resp_text = "BUY signal detected. Market showing positive momentum. Consider entry on dips."
        elif "sell" in query_lower:
            resp_text = "SELL signal detected. Valuation concerns, rising debt levels. Consider reducing exposure."
        else:
            resp_text = f"Analysis of: {query[:80] if query else 'unspecified topic'}. Mixed signals observed. Further research recommended."
        return {
            "choices": [{"message": {"content": resp_text, "tool_calls": []}, "index": 0, "finish_reason": "stop"}],
            "model": "mock",
            "usage": {"total_tokens": 100, "prompt_tokens": 50, "completion_tokens": 50},
        }

    def _nudge_response(self):
        return {
            "choices": [{"message": {"content": "No query provided.", "tool_calls": []}, "index": 0, "finish_reason": "stop"}],
            "model": "mock",
            "usage": {"total_tokens": 0, "prompt_tokens": 0, "completion_tokens": 0},
        }

    def _generic_response(self, content):
        txt = (content or "")[:200] + "..." if content and len(content) > 200 else (content or "No content")
        return {
            "choices": [{"message": {"content": txt, "tool_calls": []}, "index": 0, "finish_reason": "stop"}],
            "model": "mock",
            "usage": {"total_tokens": 100, "prompt_tokens": 50, "completion_tokens": 50},
        }


def _safe_get(obj: Any, *keys, default=None):
    """Safely read nested keys/attributes from dicts or response objects."""
    cur = obj
    for k in keys:
        if isinstance(cur, dict):
            if k in cur:
                cur = cur[k]
            else:
                return default
        elif hasattr(cur, k):
            cur = getattr(cur, k)
        else:
            return default
    return cur if cur is not None else default


def _unpack_response(raw: Any):
    """Normalize gateway output whether 3-tuple (resp, provider, model) or single resp."""
    if isinstance(raw, tuple) and len(raw) >= 1:
        return raw[0]
    return raw


def _extract_usage(resp: Any) -> dict:
    usage = _safe_get(resp, "usage")
    if isinstance(usage, dict):
        return {
            "total_tokens": int(usage.get("total_tokens", 0) or 0),
            "prompt_tokens": int(usage.get("prompt_tokens", 0) or 0),
            "completion_tokens": int(usage.get("completion_tokens", 0) or 0),
        }
    if usage is not None:
        return {
            "total_tokens": int(getattr(usage, "total_tokens", 0) or 0),
            "prompt_tokens": int(getattr(usage, "prompt_tokens", 0) or 0),
            "completion_tokens": int(getattr(usage, "completion_tokens", 0) or 0),
        }
    return {"total_tokens": 0, "prompt_tokens": 0, "completion_tokens": 0}


def _normalize_tool_calls(raw_tcs: Any) -> list[dict]:
    out = []
    for i, tc in enumerate(raw_tcs or []):
        if isinstance(tc, dict):
            fn = tc.get("function") or {}
            name = tc.get("name") or fn.get("name", "")
            args = tc.get("arguments") if "arguments" in tc else fn.get("arguments", "{}")
            tc_id = tc.get("id") or f"call_{i}"
        else:
            fn = getattr(tc, "function", None)
            name = getattr(fn, "name", "") if fn else getattr(tc, "name", "")
            args = getattr(fn, "arguments", "{}") if fn else getattr(tc, "arguments", "{}")
            tc_id = getattr(tc, "id", None) or f"call_{i}"
        if not isinstance(args, str):
            args = json.dumps(args, default=str)
        out.append({"id": tc_id, "name": name, "arguments": args})
    return out


def _canonical_args(args: Any) -> str:
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except Exception:
            return args.strip()
    if isinstance(args, dict):
        return json.dumps(args, sort_keys=True, default=str)
    return json.dumps(args, sort_keys=True, default=str)


class AgentLoop:
    def __init__(self, catalog, gateway: FreeTierGateway | None, max_iterations=8,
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
        self._last_model = ""
        self._llm_usage = {"total_tokens": 0, "prompt_tokens": 0, "completion_tokens": 0}
        self._trace: list[dict] = []
        self._run_dir: Path | None = None
        self._tool_call_history: dict[tuple[str, str], int] = {}

    def cancel(self):
        self._cancel.set()

    def _call_gateway(self, messages, tools=None):
        if hasattr(self.gateway, "stream_chat"):
            raw = self.gateway.stream_chat(messages, tools=tools)
        else:
            raw = self.gateway.chat(messages, tools=tools, stream=False)
        return _unpack_response(raw)

    def _fallback_summary(self, messages: list[dict], react_trace: list[dict], error: str = "") -> str:
        tool_notes = []
        for m in messages:
            if m.get("role") == "tool":
                tool_notes.append(str(m.get("content", ""))[:300])
        parts = ["Summary of execution (synthesized from gathered tool results):"]
        if react_trace:
            steps = [f"iter {t.get('iter')}: {', '.join(t.get('tools', []))}" for t in react_trace if t.get("tools")]
            if steps:
                parts.append("Steps executed: " + "; ".join(steps))
        if tool_notes:
            parts.append("Tool outputs:\n- " + "\n- ".join(tool_notes[-5:]))
        else:
            parts.append("No tool outputs were produced.")
        if error:
            parts.append(f"Errors encountered: {error}")
        return "\n".join(parts)

    def run(self, user_message, history=None, session_id="", system_prompt: str | None = None) -> dict:
        history = history or []
        if system_prompt:
            sys_prompt = system_prompt
            real_tools = [n for n in self.catalog.tool_names if n != "load_tools"]
            if real_tools and "Catalog:" not in sys_prompt and "Available tools:" not in sys_prompt:
                sys_prompt = sys_prompt.rstrip() + "\n\nAvailable tools:\n" + self.catalog.catalog_text()
        else:
            sys_prompt = self._system_prompt()
        messages: list[dict[str, Any]] = [{"role": "system", "content": sys_prompt}]
        messages += history
        messages.append({"role": "user", "content": user_message})

        store = RunStateStore()
        self._run_dir = store.create_run_dir()
        store.save_request(self._run_dir, user_message, {"catalog": self.catalog.tool_names})
        store.write_manifest(self._run_dir, sys_prompt, self.catalog.tool_names)

        self._tool_call_history = {}
        self._llm_usage = {"total_tokens": 0, "prompt_tokens": 0, "completion_tokens": 0}
        self._trace = []
        self._run_iteration = 0
        self.lifecycle.reset()
        iteration = 0
        final_content = ""
        react_trace: list[dict[str, Any]] = []
        grounding_retries = 0
        MAX_GROUNDING_RETRIES = 2
        last_error = ""

        # Run-scoped stall watchdog (uses run_cancel so it never poisons future turns)
        stop_watchdog = threading.Event()
        run_cancel = threading.Event()
        last_progress = [0, time.monotonic()]

        def _watchdog():
            while not stop_watchdog.is_set() and not self._cancel.is_set() and not run_cancel.is_set():
                stop_watchdog.wait(5)
                if stop_watchdog.is_set():
                    break
                if self._run_iteration == last_progress[0] and (time.monotonic() - last_progress[1]) > 120:
                    run_cancel.set()
                    self._emit("swarm_error", {"code": "stall_watchdog", "msg": "AgentLoop stalled — forcing cancel"})
                    break
                if self._run_iteration != last_progress[0]:
                    last_progress[0] = self._run_iteration
                    last_progress[1] = time.monotonic()

        watchdog = threading.Thread(target=_watchdog, daemon=True)
        watchdog.start()

        try:
            while iteration < self.max_iterations and not self._cancel.is_set() and not run_cancel.is_set():
                iter_idx = iteration
                iteration += 1
                self._run_iteration += 1
                last_progress[0] = self._run_iteration
                last_progress[1] = time.monotonic()

                self._trace.append({"iter": iteration, "msg_type": "start", "msg_len": len(str(user_message))})
                self._compact(messages)

                is_final_iter = (iter_idx >= self.max_iterations - 1)
                self._emit("iter_start", {"iter": iteration, "max_iterations": self.max_iterations, "final": is_final_iter})

                if is_final_iter:
                    self._emit("final_synthesis", {"iter": iteration, "max_iterations": self.max_iterations})
                    has_real_tools = any(n != "load_tools" for n in self.catalog.tool_names)
                    if self.max_iterations > 1 and (has_real_tools or any(m.get("role") == "tool" for m in messages)):
                        messages.append({
                            "role": "user",
                            "content": (
                                "Tool budget reached. Do NOT call any more tools. "
                                "Provide a concise final text summary of what succeeded, key numbers/results observed, "
                                "and any errors encountered."
                            ),
                        })
                    try:
                        resp = self._call_gateway(messages, tools=None)
                        if self._cancel.is_set() or run_cancel.is_set():
                            break
                        usage = _extract_usage(resp)
                        for k in self._llm_usage:
                            self._llm_usage[k] += usage.get(k, 0)
                        choice0 = (_safe_get(resp, "choices", default=[]) or [{}])[0]
                        msg = _safe_get(choice0, "message", default={})
                        resp_model = _safe_get(resp, "model", default="mock")
                        self._last_model = str(resp_model or "")
                        candidate = (_safe_get(msg, "content", default="") or "").strip()
                        if resp_model in ("mock", "deterministic") and any(m.get("role") == "tool" for m in messages):
                            candidate = self._fallback_summary(messages, react_trace, last_error)
                        elif candidate.startswith("Tool budget reached"):
                            candidate = self._fallback_summary(messages, react_trace, last_error)
                        final_content = candidate
                        self._trace.append({
                            "iter": iteration, "event": "final_synthesis",
                            "model": resp_model, "usage": usage,
                        })
                        self._append_trace_to_run({
                            "iter": iteration, "event": "final_synthesis",
                            "model": resp_model, "usage": usage,
                        })
                    except Exception as e:
                        last_error = str(e)
                    if not final_content:
                        final_content = self._fallback_summary(messages, react_trace, last_error)
                    react_trace.append({"iter": iteration, "answer": final_content[:200]})
                    break

                tool_defs = [s for s in self.catalog.schemas() if s.get("function", {}).get("name") != "load_tools" or any(n not in self.catalog._loaded and n != "load_tools" for n in self.catalog.tool_names)]
                try:
                    resp = self._call_gateway(messages, tools=tool_defs if tool_defs else None)
                except Exception as e:
                    last_error = str(e)
                    self._emit("nudge", {"iter": iteration, "max_iterations": self.max_iterations, "reason": str(e)})
                    messages.append({"role": "user", "content": "<system>Try again with fresh context.</system>"})
                    grounding_retries = 0
                    self._trace.append({"iter": iteration, "event": "nudge", "reason": str(e)})
                    self._append_trace_to_run({"iter": iteration, "event": "nudge", "reason": str(e)})
                    continue

                if self._cancel.is_set() or run_cancel.is_set():
                    break
                last_progress[1] = time.monotonic()

                usage = _extract_usage(resp)
                for k in self._llm_usage:
                    self._llm_usage[k] += usage.get(k, 0)
                resp_model = _safe_get(resp, "model", default="mock")
                self._last_model = str(resp_model or "")
                self._trace.append({
                    "iter": iteration, "event": "llm_call",
                    "model": resp_model, "usage": usage,
                })
                self._append_trace_to_run({
                    "iter": iteration, "event": "llm_call",
                    "model": resp_model, "usage": usage,
                })

                choices = _safe_get(resp, "choices", default=[])
                if not choices:
                    final_content = self._fallback_summary(messages, react_trace, last_error)
                    break
                choice = choices[0] if isinstance(choices, list) else choices
                msg = _safe_get(choice, "message", default={})
                raw_tcs = _safe_get(msg, "tool_calls", default=[]) or []

                if raw_tcs:
                    tc_list = _normalize_tool_calls(raw_tcs)
                    assistant_msg = {
                        "role": "assistant",
                        "content": _safe_get(msg, "content", default="") or "",
                        "tool_calls": [
                            {"id": tc["id"], "type": "function", "function": {"name": tc["name"], "arguments": tc["arguments"]}}
                            for tc in tc_list
                        ],
                    }
                    messages.append(assistant_msg)

                    executable_tcs = []
                    blocked_results = []
                    for tc in tc_list:
                        key = (tc["name"], _canonical_args(tc["arguments"]))
                        count = self._tool_call_history.get(key, 0)
                        if count >= 2:
                            self._trace.append({"iter": iteration, "event": "duplicate_block", "tool": tc["name"]})
                            self._append_trace_to_run({"iter": iteration, "event": "duplicate_block", "tool": tc["name"]})
                            blocked_results.append({
                                "tool_call_id": tc["id"],
                                "name": tc["name"],
                                "content": (
                                    f"Error: Duplicate call to '{tc['name']}' with identical arguments blocked after 2 attempts. "
                                    "Do not retry this exact call; synthesize your final answer from existing results or errors."
                                ),
                            })
                        else:
                            self._tool_call_history[key] = count + 1
                            executable_tcs.append(tc)

                    self._emit("tool_calls", {
                        "iter": iteration, "max_iterations": self.max_iterations,
                        "tools": [tc["name"] for tc in tc_list],
                    })

                    if self._cancel.is_set() or run_cancel.is_set():
                        break
                    exec_results = self.lifecycle.execute_batch(executable_tcs) if executable_tcs else []
                    last_progress[1] = time.monotonic()
                    all_results = exec_results + blocked_results
                    for r in all_results:
                        raw_out = r.get("content", "")
                        if r in exec_results:
                            record_tool_artifacts(self._run_dir, r.get("name", ""), raw_out)
                        messages.append({
                            "role": "tool",
                            "tool_call_id": r.get("tool_call_id", ""),
                            "content": self._trim_tool_content_for_prompt(r.get("name", ""), raw_out),
                        })
                    react_trace.append({"iter": iteration, "tools": [r.get("name", "") for r in all_results]})
                    self._trace.append({"iter": iteration, "event": "tool_calls", "tools": [r.get("name", "") for r in all_results]})
                    self._append_trace_to_run({"iter": iteration, "event": "tool_exec", "tools": [r.get("name", "") for r in all_results]})
                else:
                    final_content = _safe_get(msg, "content", default="") or ""
                    try:
                        if self._run_dir and self._run_dir.exists():
                            gr = grounding_check(final_content, self._run_dir)
                            self._trace.append({"iter": iteration, "event": "grounding_result", "verified": gr.get("verified", True)})
                            if gr.get("reason") != "no_artifacts":
                                if not gr.get("verified", True) and grounding_retries < MAX_GROUNDING_RETRIES:
                                    grounding_retries += 1
                                    messages.append({"role": "assistant", "content": final_content})
                                    messages.append({"role": "user", "content": f"<system>Grounding failed: {gr.get('reason','')}. Mismatches: {gr.get('mismatches',[])}. Correct numbers to match run artifacts, or state [UNVERIFIED].</system>"})
                                    self._append_trace_to_run({"iter": iteration, "event": "grounding_retry", "reason": gr.get("reason", "")})
                                    continue
                                if not gr.get("verified", True):
                                    final_content = final_content + "\n\n[UNVERIFIED: some claims could not be verified against run artifacts]"
                    except Exception as e:
                        self._trace.append({"iter": iteration, "event": "grounding_error", "error": str(e)})
                    react_trace.append({"iter": iteration, "answer": final_content[:200]})
                    break

            if not final_content:
                final_content = self._fallback_summary(messages, react_trace, last_error)
        except Exception as e:
            self._trace.append({"iter": iteration, "event": "exception", "error": str(e)})
            return {
                "status": "failed", "error": str(e),
                "content": final_content or self._fallback_summary(messages, react_trace, str(e)),
                "iterations": iteration, "llm_usage": self._llm_usage,
                "trace": self._trace, "run_dir": str(self._run_dir) if self._run_dir else None,
            }
        finally:
            stop_watchdog.set()

        if self._run_dir:
            try:
                store.mark_success(self._run_dir)
                self._append_trace_to_run({
                    "iter": iteration, "event": "complete",
                    "final_content_len": len(final_content), "llm_usage": self._llm_usage,
                })
            except Exception:
                pass
        self._trace.append({"iter": iteration, "event": "complete", "final_content_len": len(final_content)})
        return {
            "status": "success", "content": final_content, "iterations": iteration,
            "model": self._last_model,
            "react_trace": react_trace, "llm_usage": self._llm_usage,
            "trace": self._trace, "run_dir": str(self._run_dir),
        }

    def _append_trace_to_run(self, entry: dict):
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
        loaded = ", ".join(s["function"]["name"] for s in self.catalog.schemas())
        return (
            "You are a helpful trading research assistant. Use tools when needed. "
            f"Pre-loaded tools ready to call directly (do NOT call load_tools for these): {loaded}.\n"
            "Catalog:\n" + self.catalog.catalog_text()
        )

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
        result = {"summary": None}

        def _run():
            try:
                raw = self.gateway.chat(
                    [{"role": "user", "content": "Summarize this conversation concisely, preserving key findings, numbers, and decisions:\n" + json.dumps(messages[1:], default=str)}],
                    stream=False, tools=None,
                )
                resp = _unpack_response(raw)
                choice0 = (_safe_get(resp, "choices", default=[]) or [{}])[0]
                msg = _safe_get(choice0, "message", default={})
                result["summary"] = _safe_get(msg, "content", default=None)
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
                if m.get("role") == "assistant" and isinstance(m.get("content"), str) and len(m["content"]) > 800:
                    m["content"] = m["content"][:500] + "\n...[folded]...\n" + m["content"][-200:]

    def _trim_tool_content_for_prompt(self, tool_name: str, raw_content: str) -> str:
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
                        "period_return_pct": round(((closes[-1] - closes[0]) / closes[0]) * 100.0, 2) if len(closes) >= 2 and closes[0] else None,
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
                            k: v
                            for k, v in list((stmt.get(col) or {}).items())[:18]
                            if v is not None and str(v) != "nan"
                        }
                        for col in cols
                    }
                    return json.dumps({"columns": cols, "data": trimmed}, default=str)[:2600]
            except Exception:
                pass
        return raw_content[:2400] + "...[truncated]"

    def _nudge(self, messages, reason: str = "empty_response"):
        messages.append({"role": "user", "content": f"<system>Try again: {reason}. Regenerate with the same context.</system>"})
