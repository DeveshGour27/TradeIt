"""Free-tier LLM routing config loader + 429 failover helpers."""
import os
import yaml
from pathlib import Path
from dataclasses import dataclass

@dataclass
class ProviderCfg:
    name: str
    base_url: str
    api_key: str
    models: list
    tpm_limit: int
    rpm_limit: int
    stream_options: dict
    priority: int

def load_providers(path: str = "providers.yaml") -> list[ProviderCfg]:
    p = Path(path)
    if not p.exists():
        p = Path(__file__).resolve().parent.parent.parent / path
    raw = yaml.safe_load(p.read_text())
    out = []
    for name, cfg in raw["providers"].items():
        out.append(ProviderCfg(
            name=name,
            base_url=cfg["base_url"],
            api_key=os.getenv(cfg["api_key_env"], ""),
            models=cfg["models"],
            tpm_limit=cfg["tpm_limit"],
            rpm_limit=cfg["rpm_limit"],
            stream_options=cfg.get("stream_options", {"include_usage": True}),
            priority=cfg["priority"],
        ))
    out.sort(key=lambda p: p.priority)
    return out

def pick_provider(providers: list[ProviderCfg], context_tokens: int) -> ProviderCfg:
    """Route by context size: Groq <5500, else Mistral, else OpenRouter."""
    if context_tokens < 5500:
        for p in providers:
            if p.name == "groq" and p.api_key:
                return p
    for p in providers:
        if p.name == "mistral" and p.api_key:
            return p
    for p in providers:
        if p.name == "openrouter" and p.api_key:
            return p
    # fallback: first with key
    for p in providers:
        if p.api_key:
            return p
    raise RuntimeError("No LLM provider configured. Set GROQ_API_KEY/MISTRAL_API_KEY/OPENROUTER_API_KEY in .env")

def parse_rate_headers(headers: dict) -> dict:
    return {
        "remaining_tokens": int(headers.get("x-ratelimit-remaining-tokens", 0) or 0),
        "remaining_requests": int(headers.get("x-ratelimit-remaining-requests", 0) or 0),
        "retry_after": float(headers.get("retry-after", 0) or 0),
    }
