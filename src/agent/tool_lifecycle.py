"""Tool execution: parallel readonly, serial mutating, dedup, replay cache."""
import json
import threading
import concurrent.futures
from src.tools.base import ToolCatalog

class ToolLifecycle:
    def __init__(self, catalog: ToolCatalog):
        self.catalog = catalog
        self._called_ok: set = set()
        self._replay_cache: dict = {}
        self._lock = threading.Lock()

    def reset(self):
        with self._lock:
            self._called_ok.clear()
            self._replay_cache.clear()

    def execute_batch(self, tool_calls: list) -> list[dict]:
        """Execute a batch of tool calls. Readonly in parallel, mutating serial."""
        readonly = [tc for tc in tool_calls if (tool := self.catalog.get(tc["name"])) is not None and tool.readonly]
        mutating = [tc for tc in tool_calls if (tool := self.catalog.get(tc["name"])) is None or not tool.readonly]
        results: list[dict] = [{} for _ in tool_calls]
        # parallel readonly
        if readonly:
            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
                futs = {ex.submit(self._exec_one, tc): tc for tc in readonly}
                for f in concurrent.futures.as_completed(futs):
                    tc = futs[f]
                    idx = tool_calls.index(tc)
                    results[idx] = f.result()
        # serial mutating
        for tc in mutating:
            idx = tool_calls.index(tc)
            results[idx] = self._exec_one(tc)
        return results

    def _exec_one(self, tc: dict) -> dict:
        name = tc["name"]
        args = tc.get("arguments", {})
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except Exception:
                args = {}
        tool = self.catalog.get(name)
        if not tool:
            return {"tool_call_id": tc.get("id"), "name": name, "content": f"Unknown tool: {name}", "error": True}
        key = tool.canonical_key(args)
        # dedup: already succeeded?
        with self._lock:
            if key in self._called_ok:
                return {"tool_call_id": tc.get("id"), "name": name, "content": "[dedup] already executed successfully", "cached": True}
            # replay cache
            if key in self._replay_cache:
                return {"tool_call_id": tc.get("id"), "name": name, "content": self._replay_cache[key], "replayed": True}
        try:
            result = tool.execute(**args)
        except Exception as e:
            return {"tool_call_id": tc.get("id"), "name": name, "content": f"Error: {e}", "error": True}
        failed = isinstance(result, str) and result.startswith("Error")
        if not failed and isinstance(result, str) and result.lstrip().startswith("{"):
            try:
                parsed = json.loads(result)
                if isinstance(parsed, dict) and (parsed.get("status") in ("error", "blocked", "timeout") or "error" in parsed):
                    failed = True
            except Exception:
                pass
        with self._lock:
            if not failed:
                self._called_ok.add(key)
                if tool.readonly:
                    self._replay_cache[key] = result
        return {"tool_call_id": tc.get("id"), "name": name, "content": result}
