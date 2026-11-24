"""Single ReAct AgentLoop — shared by CLI, API, Swarm."""
import json, threading, time
from typing import Any, Callable, Optional
from src.agent.context_meter import ContextMeter, estimate_tokens
from src.agent.tool_loading import prepare_catalog
from src.agent.tool_lifecycle import ToolLifecycle
from src.providers.gateway import FreeTierGateway

class AgentLoop:
    def __init__(self, catalog, gateway: FreeTierGateway, max_iterations=20,
                 event_callback=None, cancel_event=None):
        self.catalog = prepare_catalog(catalog)
        self.gateway = gateway
        self.max_iterations = max_iterations
        self._emit = event_callback or (lambda t, d: None)
        self._cancel = cancel_event or threading.Event()
        self.lifecycle = ToolLifecycle(self.catalog)
        self.meter = ContextMeter(budget_tokens=6000)
        self._previous_summary = ""
        self._run_iteration = 0

    def cancel(self):
        self._cancel.set()

    def run(self, user_message, history=None, session_id="") -> dict:
        history = history or []
        messages = [{"role": "system", "content": self._system_prompt()}]
        messages += history
        messages.append({"role": "user", "content": user_message})

        iteration = 0
        final_content = ""
        react_trace = []
        grounding_retries = 0
        MAX_GROUNDING_RETRIES = 2
        run_dir = None
        try:
            while iteration < self.max_iterations and not self._cancel.is_set():
                iteration += 1
                self._run_iteration += 1
                # context compaction
                self._compact(messages)
                # tool defs (deferred)
                tool_defs = self.catalog.schemas()  # loaded schemas
                # LLM call
                resp, pname, mdl = self.gateway.chat(messages, tools=tool_defs if tool_defs else None)
                choice = resp.choices[0]
                msg = choice.message
                # account usage
                usage = getattr(resp, "usage", None)
                # tool calls?
                if msg.tool_calls:
                    tc_list = [{"id": tc.id, "name": tc.function.name,
                                "arguments": tc.function.arguments} for tc in msg.tool_calls]
                    assistant_msg = {"role": "assistant", "content": msg.content or "", "tool_calls": [
                        {"id": tc["id"], "type": "function", "function": {"name": tc["name"], "arguments": tc["arguments"]}} for tc in tc_list]}
                    messages.append(assistant_msg)
                    results = self.lifecycle.execute_batch(tc_list)
                    for r in results:
                        messages.append({"role": "tool", "tool_call_id": r["tool_call_id"], "content": r["content"]})
                    react_trace.append({"iter": iteration, "tools": [r["name"] for r in results]})
                else:
                    final_content = msg.content or ""
                    # Fail-closed grounding check with retry cap
                    try:
                        from src.core.grounding import grounding_check
                        from pathlib import Path
                        runs = sorted(Path("runs").glob("*"), reverse=True) if Path("runs").exists() else []
                        if runs:
                            gr = grounding_check(final_content, runs[0])
                            if not gr.get("verified", True) and grounding_retries < MAX_GROUNDING_RETRIES:
                                grounding_retries += 1
                                messages.append({"role": "assistant", "content": final_content})
                                messages.append({"role": "user", "content": f"<system>Grounding failed: {gr.get('reason','')}. Mismatches: {gr.get('mismatches',[])}. Correct numbers to match run artifacts, or state [UNVERIFIED].</system>"})
                                continue
                            if not gr.get("verified", True):
                                final_content = final_content + "\n\n[UNVERIFIED: some claims could not be verified against run artifacts]"
                    except Exception:
                        pass
                    react_trace.append({"iter": iteration, "answer": final_content[:200]})
                    break
            if not final_content:
                final_content = "Max iterations reached without final answer."
        except Exception as e:
            return {"status": "failed", "error": str(e), "content": final_content, "iterations": iteration}
        return {"status": "success", "content": final_content, "iterations": iteration,
                "react_trace": react_trace}

    def _system_prompt(self) -> str:
        return ("You are a helpful trading research assistant. Use tools when needed. "
                "Catalog:\n" + self.catalog.catalog_text())

    def _compact(self, messages):
        # Layer 1: microcompact — prune old tool outputs
        tool_msgs = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
        if len(tool_msgs) > 6:
            for i in tool_msgs[:-4]:
                if isinstance(messages[i].get("content"), str) and len(messages[i]["content"]) > 200:
                    messages[i]["content"] = messages[i]["content"][:200] + "...[pruned]"
        # Layer 2: context collapse — fold long assistant text
        for m in messages:
            if m.get("role") == "assistant" and isinstance(m.get("content"), str) and len(m["content"]) > 1000:
                m["content"] = m["content"][:500] + "\n...[collapsed]...\n" + m["content"][-200:]
        # Layer 3: auto-compact if over budget
        t = self.meter.tokens(messages, 0)
        budget, _ = self.meter.budget_for(messages, 0)
        if t > budget.compact_at:
            self._auto_compact(messages)

    def _auto_compact(self, messages):
        # LLM summary with timeout degrading to truncation
        import threading
        result = {"summary": None}
        def _run():
            try:
                resp, _, _ = self.gateway.chat(
                    [{"role": "user", "content": "Summarize this conversation concisely, preserving key findings, numbers, and decisions:\n" + json.dumps(messages[1:])}],
                    stream=False)
                result["summary"] = resp.choices[0].message.content
            except Exception:
                result["summary"] = None
        th = threading.Thread(target=_run, daemon=True)
        th.start()
        th.join(timeout=30)
        if th.is_alive() or not result["summary"]:
            # degrade: hard truncation
            if len(messages) > 4:
                messages[2:-2] = [{"role": "user", "content": "[compacted: earlier turns truncated]"}]
            return
        summary = result["summary"]
        system = messages[0]
        tail = messages[-4:] if len(messages) > 4 else messages[1:]
        messages.clear()
        messages.append(system)
        messages.append({"role": "user", "content": f"[Conversation compressed]\n{summary}"})
        messages.extend(tail)
