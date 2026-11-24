"""Unified OpenAI-compatible LLM gateway with 429 failover."""
import os, time, json
from typing import Any, Callable
import httpx
from openai import OpenAI
from .routing import load_providers, pick_provider, parse_rate_headers

class FreeTierGateway:
    def __init__(self, providers_path: str = "providers.yaml"):
        self.providers = load_providers(providers_path)
        self._health = {p.name: True for p in self.providers}

    def _client(self, p):
        return OpenAI(base_url=p.base_url, api_key=p.api_key)

    def chat(self, messages, tools=None, model=None, stream=True, **kw):
        """Chat with automatic 429/413 failover across providers."""
        import threading
        ctx_tokens = sum(len(str(m.get("content", ""))) for m in messages) // 4
        ordered = []
        # primary by context size
        primary = pick_provider(self.providers, ctx_tokens)
        ordered.append(primary)
        # fallbacks
        for p in self.providers:
            if p is not primary and p.api_key and self._health.get(p.name, True):
                ordered.append(p)

        last_err = None
        for p in ordered:
            if not self._health.get(p.name, True):
                continue
            mdl = model or p.models[0]
            try:
                client = self._client(p)
                kwargs = dict(model=mdl, messages=messages, stream=stream,
                              extra_body={"stream_options": p.stream_options})
                if tools:
                    kwargs["tools"] = tools
                kwargs.update(kw)
                resp = client.chat.completions.create(**kwargs)
                return resp, p.name, mdl
            except Exception as e:
                last_err = e
                msg = str(e).lower()
                if "429" in msg or "rate" in msg or "413" in msg or "context" in msg:
                    self._health[p.name] = False
                    # schedule re-enable after retry-after (best effort)
                    ra = 0
                    if hasattr(e, "response") and e.response is not None:
                        ra = float(e.response.headers.get("retry-after", 0) or 0)
                    if ra > 0:
                        threading.Timer(ra, lambda pn=p.name: self._health.__setitem__(pn, True)).start()
                    else:
                        threading.Timer(30, lambda pn=p.name: self._health.__setitem__(pn, True)).start()
                    continue
                raise
        raise RuntimeError(f"All providers failed: {last_err}")
