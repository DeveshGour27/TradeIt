# Architecture — Vibe-Trading-Free

## 1. Overview

Clean, standalone, 100% free-tier recreation of Vibe-Trading's core
architecture, focused on Indian markets (NSE/BSE). Single ReAct agent core
shared by CLI, FastAPI REST API, and Swarm workers.

## 2. Directory Tree

```
TradeIt/
├── .github/
│   └── workflows/ci.yml    # GitHub Actions CI
├── pyproject.toml
├── .env.example
├── .gitignore
├── LICENSE
├── README.md
├── Architecture.md
├── workflow.md             # end-to-end workflow guide
├── providers.yaml          # free-tier LLM routing config
├── src/
│   ├── __init__.py
│   ├── main.py             # FastAPI + CLI dispatcher
│   ├── cli.py              # interactive REPL
│   ├── agent/
│   │   ├── __init__.py
│   │   ├── loop.py         # AgentLoop — single ReAct core
│   │   ├── tool_loading.py # deferred schema exposure + load_tools
│   │   ├── context_builder.py
│   │   ├── context_meter.py # ContextMeter + CompactionBudget
│   │   └── tool_lifecycle.py # read/write batching, dedup, replay cache
│   ├── providers/
│   │   ├── __init__.py
│   │   ├── gateway.py      # unified OpenAI-compatible router
│   │   └── routing.py      # providers.yaml parser + 429 failover
│   ├── tools/
│   │   ├── __init__.py
│   │   ├── registry.py     # ToolCatalog + canonical-key dedup
│   │   ├── base.py         # BaseTool + readonly/mutating classification
│   │   ├── bash_tool.py    # restricted shell command tool
│   │   ├── market.py       # yfinance (NSE/BSE) + cached reads
│   │   ├── backtest.py     # sandbox runner + pandas backtest engine
│   │   ├── fileio.py       # read_file, write_file, edit_file
│   │   ├── fred_macro.py   # FRED macro series reader
│   │   ├── load_skill.py   # SKILL.md loader
│   │   ├── paper_trade.py  # paper trading + audit log tool wrappers
│   │   ├── stock_fundamentals.py
│   │   ├── swarm.py        # swarm preset runner tool
│   │   ├── web_reader.py   # web page reader
│   │   └── web_search.py   # DuckDuckGo search tool
│   ├── core/
│   │   ├── __init__.py
│   │   ├── sandbox.py      # AST-scrubbed subprocess (RLIMIT_AS, timeout)
│   │   ├── grounding.py    # fail-closed numeric verification
│   │   └── state.py        # run dirs + req.json + state.json
│   ├── trading/
│   │   ├── __init__.py
│   │   ├── indian_fees.py  # statutory cost model (STT, stamp, GST, DP, slippage)
│   │   ├── paper_engine.py # SQLite-backed paper trading (INR, NSE/BSE)
│   │   └── ticker.py       # NSE/BSE symbol normalization (.NS/.BO)
│   ├── memory/
│   │   ├── __init__.py
│   │   └── sqlite_store.py # sessions, strategies, paper ledger
│   └── swarm/
│       ├── __init__.py
│       ├── checkpoint.py   # worker checkpoint persistence
│       ├── handoff.py      # evidence_handoff for PM synthesis
│       ├── presets.yaml    # legacy preset metadata fallback
│       ├── presets/        # per-preset YAML definitions
│       ├── runtime.py      # swarm orchestration
│       └── worker.py       # scoped role execution
├── strategies/             # mean_reversion, momentum, breakout, bollinger_bands
├── skills/                 # 5 starter SKILL.md files
├── tests/                  # offline pytest suite
├── runs/                   # auto-created: runs/<timestamp>/ (gitignored)
└── data/                   # SQLite DBs + disk cache (gitignored)
```

## 3. Core Architecture Patterns

### 3.1 Single ReAct Core (AgentLoop)
One unified loop used by CLI, FastAPI REST API, and Swarm workers.
- Up to N iterations (default 20 for free tier).
- Each iteration: context compaction → LLM call → tool execution → loop.
- Cancel event for graceful shutdown.
- Stall watchdog: fail run if no progress for timeout.

### 3.2 Deferred Tool Schema Exposure
- Send only 5–7 core tool schemas per turn + compact 80-char hints for the rest.
- `load_tools(names=[...])` pulls full schemas on demand.
- Activates when registry has ≥ minimum tools (configurable).

### 3.3 Parallel Read-Only / Serial Mutating Execution
- Readonly tools batched in parallel threads (ThreadPoolExecutor).
- Mutating tools serialized.
- Dedup by canonical args: `(tool_name, json.dumps(args, sort_keys=True))`.
- Deterministic replay cache: identical calls served from cache.

### 3.4 5-Layer Context Management
1. **Microcompact** (free): prune old tool outputs, keep last N.
2. **Context collapse** (free): fold long text blocks.
3. **LLM auto-compact** (paid call): structured summary with tail protection.
4. **Model-triggered `compact`** tool: focus-topic summarization.
5. **Iterative summary updates**: Nth compression updates prior summary.

Real token metering via `ContextMeter` (4 chars/token estimate + tool schema tokens).
Hard timeout on compaction degrading to truncation.

### 3.5 Fail-Closed Grounding Layer
- Verify all numeric claims (returns, Sharpe, drawdown, prices) against persisted run artifacts.
- Fail closed on unresolved references (never fabricate).
- Grounding verifier checks: metrics.json, trades.csv, equity.csv.

### 3.6 AST-Scrubbed Sandbox Subprocess
- Generated code runs in isolated subprocess.
- AST scrubbing: block dangerous imports/calls (os, sys, subprocess, open, eval, exec).
- RLIMIT_AS memory caps (configurable, default 2GB).
- Timeout (configurable, default 120s).
- Path-safety: only allow reads from run dir + data dir.

### 3.7 Swarm Layer
- 3 presets: `bull_bear_committee`, `quant_research`, `risk_audit`.
- Role-scoped AgentLoop instances with tool allowlists.
- `evidence_handoff`: PM synthesizes without re-fetching data.
- YAML preset definitions.

### 3.8 Persistence & Provenance
- `runs/<timestamp>/{code,logs,artifacts}` directory structure.
- `trace.jsonl`: full conversation trace (offloaded large fields).
- `run_manifest.json`: hashed system prompt + tool names + package versions.
- SQLite: sessions, strategies, paper ledger, audit log.

## 4. Free-Tier LLM Gateway

### Routing Rules (evaluated in order)
1. Context < 5,500 tokens → **Groq** (fast, 8k TPM free limit)
2. Context ≥ 5,500 tokens → **Mistral** (medium/long, generous free tier)
3. 429/413 from above → **OpenRouter :free** (overflow/fallback)

### 429 Failover
- Parse `x-ratelimit-remaining-tokens`, `x-ratelimit-remaining-requests`, `retry-after`.
- On 429 or 413/context overflow → rotate to next healthy provider/model.
- Exponential backoff with cancel-event support (so Stop is instant).
- Never crash the AgentLoop.

### Aggressive Compaction
- Microcompact triggers at ~4,500–6,000 tokens (not 8,000+).
- Keeps turns fast and rarely breaches free TPM ceilings.

## 5. Indian Market Stack

### Ticker Normalization
- Bare NSE symbols (RELIANCE, TCS, INFY) → append `.NS`.
- Preserve explicit `.NS` or `.BO` suffixes.
- BSE symbols with `.BO` preserved.

### Market Hours (IST)
- NSE: 09:15–15:30 Asia/Kolkata, Mon–Fri.
- `allow_after_hours: bool = True` (default) fills against latest close/last price.

### Statutory Cost Model (2026)
Both DELIVERY (CNC) and INTRADAY (MIS):

| Charge | Delivery | Intraday |
|---|---|---|
| Brokerage | ₹0 | min(₹20, 0.03% turnover) |
| STT | 0.1% buy & sell | 0.025% sell only (rounded to ₹) |
| Stamp Duty | 0.015% buy | 0.003% buy |
| Exchange Charge | 0.00307% | 0.00307% |
| SEBI Fee | 0.0001% | 0.0001% |
| GST | 18% on (Brokerage + Exchange + SEBI) | 18% on (Brokerage + Exchange + SEBI) |
| DP Charges | ₹15.93 on sell | N/A |
| Slippage | 5 bps adverse | 5 bps adverse |

### Settlement & Grounding
- Track realized P&L, unrealized P&L, total charges, net NAV in INR in SQLite.
- Log every fee breakdown in audit ledger.
- Grounding verifies net (post-cost) returns, not gross.

## 6. Phased Delivery

- **Phase 1:** Scaffold, LLM gateway with 429 failover, ContextMeter, AgentLoop with deferred loading. ✓
- **Phase 2:** Free market data tools, AST-scrubbed sandbox, backtest tool, grounding verifier. ✓
- **Phase 3:** 5-layer compaction, persistence (trace, manifest), paper-trading engine. ✓
- **Phase 4:** Swarm layer (3 presets), CLI/FastAPI entry points, CI workflow. ✓

## 7. Technology Stack

- Python 3.11+, FastAPI, Pydantic v2, SQLite, CLI (rich).
- LLM: Groq, Mistral, OpenRouter (OpenAI-compatible).
- Data: yfinance, FRED, SEC EDGAR, DuckDuckGo.
- Backtest: pandas, numpy, vectorbt/backtesting.py.
- No paid dependencies.
