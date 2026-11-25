"""Offline unit tests for FreeTierGateway routing, 429/413 failover, timeout, and .env loading."""
from types import SimpleNamespace
from pathlib import Path
from dotenv import dotenv_values
from src.providers.routing import ProviderCfg, pick_provider
from src.providers.gateway import FreeTierGateway


def test_pick_provider_token_ceilings():
    providers = [
        ProviderCfg("groq", "https://groq", "k1", ["qwen/qwen3.8-27b"], 8000, 50, {}, 1),
        ProviderCfg("mistral", "https://mistral", "k2", ["mistral-small-latest"], 20000, 100, {}, 2),
        ProviderCfg("openrouter", "https://or", "k3", ["openrouter/free"], 100000, 500, {}, 3),
    ]
    assert pick_provider(providers, 1200).name == "groq"
    assert pick_provider(providers, 5499).name == "groq"
    assert pick_provider(providers, 5500).name == "mistral"

    no_mistral = [providers[0], ProviderCfg("mistral", "https://mistral", "", ["m"], 20000, 100, {}, 2), providers[2]]
    assert pick_provider(no_mistral, 6000).name == "openrouter"


def test_gateway_failover_on_429_and_413_with_25s_timeout(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-groq")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-or")
    monkeypatch.delenv("MISTRAL_API_KEY", raising=False)

    gw = FreeTierGateway()
    assert gw.request_timeout == 25.0
    attempts = []

    class FakeCompletions:
        def __init__(self, pname):
            self.pname = pname
        def create(self, **kwargs):
            attempts.append((self.pname, kwargs.get("timeout"), kwargs.get("model")))
            if self.pname == "groq":
                raise RuntimeError("Error code: 429 - rate limit exceeded" if len(attempts) == 1 else "Error code: 413 - payload too large")
            msg = SimpleNamespace(content="OpenRouter fallback reply", tool_calls=[])
            return SimpleNamespace(
                choices=[SimpleNamespace(message=msg)],
                model=kwargs["model"],
                usage=SimpleNamespace(total_tokens=20, prompt_tokens=10, completion_tokens=10),
            )

    class FakeClient:
        def __init__(self, pname):
            self.chat = SimpleNamespace(completions=FakeCompletions(pname))

    monkeypatch.setattr(gw, "_client", lambda p, timeout=None: FakeClient(p.name))
    resp, pname, _ = gw.chat([{"role": "user", "content": "Check RELIANCE.NS"}], stream=False)

    assert pname == "openrouter"
    assert resp.choices[0].message.content == "OpenRouter fallback reply"
    assert all(t == 25.0 for _, t, _ in attempts)
    assert gw.get_health()["groq"] is False


def test_env_example_and_dotenv_keys_parse():
    env_path = Path(__file__).resolve().parent.parent / ".env"
    if env_path.exists():
        vals = dotenv_values(env_path)
        assert "GROQ_API_KEY" in vals
        assert "OPENROUTER_API_KEY" in vals
