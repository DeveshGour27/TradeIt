"""Gateway response normalization and explicit offline model."""

import json
from typing import Any


class MockGateway:
    """Minimal mock gateway for when no LLM API keys are configured."""

    def stream_chat(self, messages, tools=None, **kw):
        return self.chat(messages, tools=tools, stream=True, **kw)

    def chat(self, messages, tools=None, stream=True, **kw):
        return {
            "choices": [
                {
                    "message": {
                        "content": "Offline model fallback. No research was performed or market data verified.",
                        "tool_calls": [],
                    },
                    "index": 0,
                    "finish_reason": "stop",
                }
            ],
            "model": "mock",
            "usage": {"total_tokens": 0, "prompt_tokens": 0, "completion_tokens": 0},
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
    return json.dumps(args, sort_keys=True, default=str)
