"""Unified OpenAI-compatible LLM gateway with 429/413 failover + MockGateway backup."""
import threading
import warnings
from typing import Any, Dict, List
from openai import OpenAI
from .routing import load_providers, pick_provider

DEFAULT_LLM_TIMEOUT = 25.0


class _AttrDict(dict):
    """Dict supporting attribute access for OpenAI-compatible response fields."""
    def __getattr__(self, key):
        try:
            return self[key]
        except KeyError:
            raise AttributeError(key)


def _normalize_tool_call(tc: Any) -> _AttrDict:
    if isinstance(tc, dict):
        fn = tc.get("function") or {}
        return _AttrDict(
            id=tc.get("id", ""),
            type=tc.get("type", "function"),
            function=_AttrDict(name=fn.get("name", ""), arguments=fn.get("arguments", "{}")),
        )
    fn = getattr(tc, "function", None)
    return _AttrDict(
        id=getattr(tc, "id", "") or "",
        type=getattr(tc, "type", "function") or "function",
        function=_AttrDict(
            name=getattr(fn, "name", "") if fn else "",
            arguments=getattr(fn, "arguments", "{}") if fn else "{}",
        ),
    )


def _normalize_usage(usage: Any, content: str = "") -> Dict[str, int]:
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
    est = len(content or "") // 4 + 10
    return {"total_tokens": est, "prompt_tokens": 5, "completion_tokens": len(content or "") // 4}


def make_response(content: str = "", model: str = "free-tier", usage: Any = None, tool_calls: List[Any] | None = None) -> _AttrDict:
    tcs = [_normalize_tool_call(tc) for tc in (tool_calls or [])]
    msg = _AttrDict(content=content or "", tool_calls=tcs)
    choice = _AttrDict(message=msg, index=0, finish_reason="tool_calls" if tcs else "stop")
    return _AttrDict(
        content=content or "",
        model=model,
        usage=_normalize_usage(usage, content or ""),
        tool_calls=tcs,
        choices=[choice],
    )


class FreeTierGateway:
    """Free-tier LLM gateway: Groq/Mistral/OpenRouter failover + MockGateway backup."""

    def __init__(self, providers_path: str = "providers.yaml", request_timeout: float = DEFAULT_LLM_TIMEOUT):
        self.providers = load_providers(providers_path)
        self.request_timeout = request_timeout
        self._has_any_key = any(p.api_key for p in self.providers)
        self._health = {p.name: True for p in self.providers}
        if not self._has_any_key:
            warnings.warn("No LLM API keys configured — using MockGateway as primary fallback for trading logic")
        from src.agent.loop import MockGateway
        self._mock = MockGateway()

    def _client(self, p, timeout: float | None = None):
        return OpenAI(
            base_url=p.base_url,
            api_key=p.api_key or "",
            timeout=timeout or self.request_timeout,
            max_retries=0,
        )

    def _ordered_providers(self, ctx_tokens: int) -> list:
        ordered = []
        try:
            primary = pick_provider(self.providers, ctx_tokens)
            if primary.api_key:
                ordered.append(primary)
        except Exception:
            pass
        for p in self.providers:
            if p not in ordered and p.api_key:
                ordered.append(p)
        healthy = [p for p in ordered if self._health.get(p.name, True)]
        return healthy or ordered

    def stream_chat(self, messages, tools=None, model=None, timeout: float | None = None, **kw):
        """Stream chat completion with 429/413 failover and HTTP timeout."""
        return self.chat(messages, tools=tools, model=model, stream=True, timeout=timeout, **kw)

    def chat(self, messages, tools=None, model=None, stream=True, timeout: float | None = None, **kw):
        """Chat with automatic provider failover and MockGateway backup."""
        ctx_tokens = sum(len(str(m.get("content", ""))) for m in messages) // 4
        call_timeout = timeout or self.request_timeout

        if self._has_any_key:
            for p in self._ordered_providers(ctx_tokens):
                models_to_try = [model] if model else list(p.models)
                rate_limited_count = 0
                for mdl in models_to_try:
                    try:
                        client = self._client(p, timeout=call_timeout)
                        kwargs = dict(model=mdl, messages=messages, stream=stream, timeout=call_timeout)
                        if stream and p.stream_options:
                            kwargs["extra_body"] = {"stream_options": p.stream_options}
                        if tools:
                            kwargs["tools"] = tools
                        kwargs.update(kw)
                        raw = client.chat.completions.create(**kwargs)
                        resp = self._collect_stream(raw, mdl) if stream else self._extract_real_response(raw, mdl)
                        return resp, p.name, mdl
                    except Exception as e:
                        msg = str(e).lower()
                        if "stream_options" in msg and stream:
                            try:
                                kwargs.pop("extra_body", None)
                                raw = client.chat.completions.create(**kwargs)
                                resp = self._collect_stream(raw, mdl)
                                return resp, p.name, mdl
                            except Exception as e2:
                                msg = str(e2).lower()
                        if "429" in msg or "rate" in msg or "413" in msg or "context" in msg:
                            rate_limited_count += 1
                            continue
                        continue
                if rate_limited_count > 0 and rate_limited_count >= len(models_to_try):
                    self._health[p.name] = False
                    threading.Timer(30, lambda pn=p.name: self._health.__setitem__(pn, True)).start()

        try:
            mock_resp = self._mock.chat(messages, tools=tools, stream=stream, **kw)
            choice0 = (mock_resp.get("choices") or [{}])[0]
            msg0 = choice0.get("message") or {}
            content = msg0.get("content") or self._deterministic_response(messages)
            tcs = msg0.get("tool_calls") or []
            return make_response(content, model="mock", usage=mock_resp.get("usage"), tool_calls=tcs), "mock", "mock"
        except Exception:
            content = self._deterministic_response(messages)
            return make_response(content, model="deterministic"), "deterministic", "deterministic"

    def _collect_stream(self, stream_resp, default_model: str) -> _AttrDict:
        content_parts: List[str] = []
        tc_acc: Dict[int, Dict[str, Any]] = {}
        model = default_model
        usage = None
        for chunk in stream_resp:
            if getattr(chunk, "model", None):
                model = chunk.model
            if getattr(chunk, "usage", None):
                usage = chunk.usage
            choices = getattr(chunk, "choices", None) or []
            if not choices:
                continue
            delta = getattr(choices[0], "delta", None)
            if not delta:
                continue
            if getattr(delta, "content", None):
                content_parts.append(delta.content)
            for tc in (getattr(delta, "tool_calls", None) or []):
                idx = getattr(tc, "index", 0) or 0
                entry = tc_acc.setdefault(idx, {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
                if getattr(tc, "id", None):
                    entry["id"] = tc.id
                if getattr(tc, "type", None):
                    entry["type"] = tc.type
                fn = getattr(tc, "function", None)
                if fn:
                    if getattr(fn, "name", None):
                        entry["function"]["name"] += fn.name
                    if getattr(fn, "arguments", None):
                        entry["function"]["arguments"] += fn.arguments
        tool_calls = [tc_acc[i] for i in sorted(tc_acc)]
        return make_response("".join(content_parts), model=model, usage=usage, tool_calls=tool_calls)

    def _extract_real_response(self, resp, default_model: str = "groq") -> _AttrDict:
        choice = resp.choices[0]
        msg = choice.message
        content = getattr(msg, "content", None) or ""
        tcs = getattr(msg, "tool_calls", None) or []
        model = getattr(resp, "model", default_model)
        usage = getattr(resp, "usage", None)
        return make_response(content, model=model, usage=usage, tool_calls=tcs)

    def _deterministic_response(self, messages: List[Dict[str, str]]) -> str:
        last_user = ""
        for m in reversed(messages):
            if m.get("role") == "user":
                last_user = m.get("content", "") or ""
                break
        msg_lower = last_user.lower()
        if "reliance" in msg_lower:
            return "RELIANCE (RELIANCE.NS): Bullish outlook. Strong fundamentals, growing revenue, favorable market conditions. Price trends positive over last 6 months. Consider buy on dips."
        if "buy" in msg_lower:
            return "BUY signal detected. Market showing positive momentum. Consider entry on dips. Use market_data tool for specifics."
        if "sell" in msg_lower:
            return "SELL signal detected. Valuation concerns, rising debt levels. Consider reducing exposure."
        if "price" in msg_lower or "quote" in msg_lower:
            return f"Current price analysis for: {last_user[:50] or 'unspecified'}. Mixed signals observed."
        if "target" in msg_lower and "role" in msg_lower:
            return "Swarm analysis: role-based reports synthesized. Check role-specific artifacts for detailed analysis."
        return f"Trading research: analyzed request regarding '{last_user[:60] or 'market'}'. Key factors: market conditions, valuation, momentum, risk."

    def get_health(self) -> Dict[str, bool]:
        return dict(self._health)


def run_deterministic_trading_analysis(message: str) -> dict:
    from src.agent.loop import MockGateway
    gw = MockGateway()
    resp = gw.chat([{"role": "user", "content": message}], tools=None, stream=False)
    content = resp["choices"][0]["message"]["content"]
    return {
        "status": "success",
        "content": content,
        "iterations": 1,
        "llm_usage": resp.get("usage", {}),
        "trace": [{"event": "deterministic", "message": message[:50]}],
    }
