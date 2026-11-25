# TradeIt — 100% Free-Tier Trading System

A clean, standalone, zero-cost recreation of the core architecture from
[HKUDS/Vibe-Trading](https://github.com/HKUDS/Vibe-Trading), built for
**Indian markets (NSE/BSE)** with a local Python + SQLite paper-trading
engine and a free-tier LLM gateway (Groq / Mistral / OpenRouter).

## Features

### Trading Strategies
- **Mean Reversion** (`strategies/mean_reversion.py`) — RSI + Bollinger Bands
- **Momentum** (`strategies/momentum.py`) — SMA Crossover + Volume
- **Breakout** (`strategies/breakout.py`) — Donchian Channel + Volume
- **Bollinger Bands** (`strategies/bollinger_bands.py`) — Mean Reversion + Volatility

### Core Architecture
- **Single ReAct Core (`AgentLoop`)** — one unified loop for CLI, FastAPI REST API, and Swarm workers.
- **Deferred Tool Schema Exposure** — compact core tool schemas per turn + hints; `load_tools(names=[...])` pulls full schemas on demand.
- **Parallel Read-Only / Serial Mutating Execution** — readonly tools batched in threads; mutating tools serialized; dedup by canonical args; deterministic replay cache.
- **5-Layer Context Management** — microcompact, context collapse, LLM auto-compact, model-triggered `compact`, iterative summary updates; real token metering (`ContextMeter`).
- **Fail-Closed Grounding** — verify numeric claims against persisted run artifacts; fail closed on unresolved references.
- **AST-Scrubbed Sandbox** — generated code runs in isolated subprocess with AST scrubbing, `RLIMIT_AS` caps, timeouts, and path-safety.
- **Swarm Layer** — 3 presets (`bull_bear_committee`, `quant_research`, `risk_audit`) with `evidence_handoff` and worker checkpoints.
- **Persistence & Provenance** — `runs/<timestamp>/{code,logs,artifacts}`, `trace.jsonl`, `run_manifest.json`, SQLite store, and paper-trading ledger.
- **Indian Market Focus** — NSE/BSE, INR (₹10,00,000 default), auto `.NS` normalization, IST market hours with after-hours flag.
- **Indian Statutory Costs** — STT, stamp duty, GST, DP charges, and slippage modeled per 2026 rules (`DELIVERY` / `MIS`).

## Quick Start

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
# Optional: set GROQ_API_KEY, MISTRAL_API_KEY, or OPENROUTER_API_KEY (falls back to MockGateway when unset)

vibe-free              # interactive CLI
# or
vibe-free serve        # FastAPI server on :8000
```

## Testing & Quality Checks

```bash
pytest -v --tb=short
ruff check .
mypy src/
```

## Project Structure

```text
TradeIt/
├── .github/workflows/ci.yml  # GitHub Actions CI (pytest, ruff, mypy)
├── src/                      # Core agent loop, providers, tools, trading, memory, swarm
├── strategies/               # Built-in backtest strategies
├── skills/                   # Domain SKILL.md guides
├── tests/                    # Offline pytest suite
├── providers.yaml            # Free-tier LLM routing config
├── pyproject.toml            # Packaging, scripts, ruff & mypy config
├── Architecture.md           # Detailed system architecture
└── workflow.md               # End-to-end execution workflow guide
```

See [Architecture.md](Architecture.md) and [workflow.md](workflow.md) for detailed design and execution flows.

## License

[MIT](LICENSE)
