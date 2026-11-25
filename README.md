# TradeIt — 100% Free-Tier Trading System

A clean, standalone, zero-cost recreation of the core architecture from
[HKUDS/Vibe-Trading](https://github.com/HKUDS/Vibe-Trading), built for
**Indian markets (NSE/BSE)** with a local Python + SQLite paper-trading
engine and a free-tier LLM gateway (Groq / Mistral / OpenRouter).

## Features

### Trading Strategies
- **Mean Reversion** (RSI + Bollinger Bands)
- **Momentum** (SMA Crossover + Volume)
- **Breakout** (Donchian Channel + Volume)
- **Bollinger Bands** (Mean Reversion + Volatility)

- **Single ReAct Core (`AgentLoop`)** — one unified loop for CLI, FastAPI REST API, and Swarm workers.
- **Deferred Tool Schema Exposure** — only 5–7 core tool schemas per turn + 80-char hints; `load_tools(names=[...])` pulls full schemas on demand.
- **Parallel Read-Only / Serial Mutating Execution** — readonly tools batched in threads; mutating tools serialized; dedup by canonical args; deterministic replay cache.
- **5-Layer Context Management** — microcompact, context collapse, LLM auto-compact, model-triggered `compact`, iterative summary updates; real token metering (`ContextMeter`).
- **Fail-Closed Grounding** — verify all numeric claims against persisted run artifacts; fail closed on unresolved references.
- **AST-Scrubbed Sandbox** — generated code runs in isolated subprocess with AST scrubbing, `RLIMIT_AS` caps, timeouts, path-safety.
- **Swarm Layer** — 3 presets: `bull_bear_committee`, `quant_research`, `risk_audit` with `evidence_handoff`.
- **Persistence & Provenance** — `runs/<timestamp>/{code,logs,artifacts}`, `trace.jsonl`, `run_manifest.json`, SQLite store, paper-trading ledger.
- **Indian Market Focus** — NSE/BSE, INR (₹10,00,000 default), auto `.NS` normalization, IST market hours with after-hours flag.
- **Indian Statutory Costs** — STT, stamp duty, GST, DP charges, slippage modeled per 2026 rules (DELIVERY/MIS).

## Quick Start

```bash
pip install -e .
cp .env.example .env
# Set at least one of: GROQ_API_KEY, MISTRAL_API_KEY, OPENROUTER_API_KEY
vibe-free              # interactive CLI
# or
vibe-free serve        # FastAPI on :8000
```

## Project Structure

See [Architecture.md](Architecture.md) for the full architecture document.

## License

MIT
