"""Run-local tool scheduler. Every write is a barrier between groups of independent reads."""

import json
import math
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from src.tools.base import ToolCatalog


def failed_result(content: str) -> bool:
    if content.lstrip().lower().startswith("error"):
        return True
    try:
        data = json.loads(content)
    except (ValueError, TypeError):
        return False
    return isinstance(data, dict) and (
        bool(data.get("error"))
        or data.get("status")
        in ("error", "failed", "blocked", "timeout", "cancelled", "rejected", "confirmation_required")
    )


def valid_argument(value, schema):
    """Validate the JSON schema subset used by the registered tools."""
    kind = schema.get("type")
    types = {
        "boolean": (bool,),
        "integer": (int,),
        "number": (int, float),
        "array": (list,),
        "object": (dict,),
        "string": (str,),
    }
    if kind in types and type(value) not in types[kind]:
        return False
    if "enum" in schema and value not in schema["enum"]:
        return False
    if type(value) is float and not math.isfinite(value):
        return False
    if isinstance(value, list) and "items" in schema:
        return all(valid_argument(item, schema["items"]) for item in value)
    if isinstance(value, dict):
        props = schema.get("properties", {})
        if set(schema.get("required", [])) - value.keys():
            return False
        if schema.get("additionalProperties") is False and value.keys() - props.keys():
            return False
        return all(valid_argument(v, props.get(k, {})) for k, v in value.items())
    return True


class ToolLifecycle:
    def __init__(self, catalog: ToolCatalog):
        self.catalog = catalog
        self._writes: set[tuple] = set()
        self._replay_cache: dict[tuple, str] = {}

    def reset(self):
        self._writes.clear()
        self._replay_cache.clear()

    @staticmethod
    def _invoke(tool, args) -> dict:
        started = time.monotonic()
        try:
            content = tool.execute(**args)
            if not isinstance(content, str):
                content = json.dumps(content, default=str)
            failed = failed_result(content)
        except Exception as exc:
            content, failed = f"Error: {exc}", True
        return dict(content=content, error=failed, ms=round((time.monotonic() - started) * 1000, 2))

    def execute_batch(self, tool_calls: list, cancelled=lambda: False) -> list[dict[Any, Any]]:
        results = [dict(name=c["name"], tool_call_id=c.get("id"), ms=0.0) for c in tool_calls]
        pending: dict[tuple, tuple] = {}

        def flush():
            if not pending:
                return
            with ThreadPoolExecutor(max_workers=4) as pool:
                jobs = {
                    k: pool.submit(self._invoke, tool, args)
                    for k, (tool, args, _) in pending.items()
                    if not cancelled()
                }
                for key, future in jobs.items():
                    result = future.result()
                    if not result["error"]:
                        self._replay_cache[key] = result["content"]
                    for offset, i in enumerate(pending[key][2]):
                        results[i].update(result)
                        if offset:
                            results[i].update(coalesced=True, ms=0.0)
            pending.clear()

        for i, call in enumerate(tool_calls):
            if cancelled():
                break
            tool = self.catalog.get(call["name"])
            if not tool:
                results[i].update(error=True, content="Error: unknown tool")
                continue
            args = call.get("arguments", {})
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    args = None
            if not isinstance(args, dict):
                results[i].update(error=True, invalid=True, content="Error: expected a JSON object")
                continue
            if not valid_argument(args, tool.parameters):
                results[i].update(
                    error=True,
                    invalid=True,
                    content="Error: check required fields, types and allowed values against the tool schema",
                )
                continue
            key = tool.canonical_key(args)
            if tool.readonly and key in self._replay_cache:
                results[i].update(replayed=True, content=self._replay_cache[key])
            elif tool.readonly and getattr(tool, "parallel_safe", True):
                pending.setdefault(key, (tool, args, []))[2].append(i)
            else:
                flush()
                if cancelled():
                    break
                if key in self._writes:
                    results[i].update(cached=True, content="[dedup] already executed successfully")
                    continue
                if not tool.readonly:
                    self._replay_cache.clear()
                result = self._invoke(tool, args)
                results[i].update(result)
                if not result["error"]:
                    if tool.readonly:
                        self._replay_cache[key] = result["content"]
                    else:
                        self._writes.add(key)
        flush()
        for row in results:
            if "content" not in row:
                row.update(error=True, content="Cancelled before execution")
        return results
