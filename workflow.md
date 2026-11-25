# TradeIt — Complete Workflow Guide

This document explains the complete workflow of the TradeIt project, including architecture diagrams, component interactions, and step-by-step execution flows.

---

## Table of Contents

1. [Project Overview](#project-overview)
2. [High-Level Architecture](#high-level-architecture)
3. [Core Components](#core-components)
4. [AgentLoop Workflow](#agentloop-workflow)
5. [LLM Gateway Routing](#llm-gateway-routing)
6. [Tool Execution Flow](#tool-execution-flow)
7. [Context Management (5 Layers)](#context-management-5-layers)
8. [Grounding Verification](#grounding-verification)
9. [Paper Trading Engine](#paper-trading-engine)
10. [Swarm Layer](#swarm-layer)
11. [CLI Workflow](#cli-workflow)
12. [FastAPI Workflow](#fastapi-workflow)
13. [Run Persistence & Provenance](#run-persistence--provenance)

---

## Project Overview

TradeIt is a 100% free-tier recreation of Vibe-Trading's core architecture, focused on Indian markets (NSE/BSE). It provides:

- **Free-tier LLM routing** (Groq/Mistral/OpenRouter) with 429 failover
- **Indian paper trading** with full statutory fee model (STT, stamp, GST, DP, slippage)
- **Multi-agent swarm** committees (bull/bear, quant/research, risk/audit)
- **CLI and FastAPI** entry points
- **Fail-closed grounding** against run artifacts

---

## High-Level Architecture

### Architecture Diagram (Text)

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                          ENTRY POINTS                                      │
│  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐                     │
│  │   CLI        │  │   FastAPI    │  │  Swarm Tool  │                     │
│  │ (src/cli.py) │  │ (src/main.py)│  │(src/tools/   │                     │
│  │              │  │              │  │   swarm.py)  │                     │
│  └──────┬───────┘  └──────┬───────┘  └──────┬───────┘                     │
│         │                  │                  │                            │
│         └──────────────────┼──────────────────┘                            │
│                            ▼                                              │
│  ┌───────────────────────────────────────────────────────────────┐         │
│  │                    CORE ENGINE (AgentLoop)                   │         │
│  │  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐        │         │
│  │  │ FreeTier     │  │ ToolCatalog  │  │ToolLifecycle │        │         │
│  │  │ Gateway      │  │ (base.py)    │  │(tool_        │        │         │
│  │  │(gateway.py)  │  │              │  │ lifecycle.py)│        │         │
│  │  └──────┬───────┘  └──────┬───────┘  └──────┬───────┘        │         │
│  │         │                  │                  │               │         │
│  └─────────┼──────────────────┼──────────────────┼───────────────┘         │
│            │                  │                  │                         │
│            ▼                  ▼                  ▼                         │
│  ┌──────────────────┐ ┌──────────────────┐ ┌──────────────────┐           │
│  │  LLM PROVIDERS   │ │     TOOLS        │ │   PERSISTENCE    │           │
│  │  ┌────────────┐  │ │  ┌────────────┐  │ │  ┌────────────┐  │           │
│  │  │ Groq Free  │  │ │  │ market_data│  │ │  │ runs/<ts>/ │  │           │
│  │  │(gpt-oss-   │  │ │  │(yfinance)  │  │ │  │ req.json   │  │           │
│  │  │  120b)     │  │ │  └────────────┘  │ │  │ state.json │  │           │
│  │  └────────────┘  │ │  ┌────────────┐  │ │  │ manifest   │  │           │
│  │  ┌────────────┐  │ │  │ backtest   │  │ │  │ trace.jsonl│  │           │
│  │  │ OpenRouter  │  │ │  │(AST sand.) │  │ │  └────────────┘  │           │
│  │  │   Free     │  │ │  └────────────┘  │ │  ┌────────────┐  │           │
│  │  └────────────┘  │ │  ┌────────────┐  │ │  │ paper.db   │  │           │
│  │  ┌────────────┐  │ │  │ paper_trade│  │ │  │ (SQLite)   │  │           │
│  │  │ MockGateway│  │ │  │(Indian fee)│  │ │  └────────────┘  │           │
│  │  │(Deterministic)│ │  └────────────┘  │ │                  │           │
│  │  └────────────┘  │ │  ┌────────────┐  │ │                  │           │
│  │                  │ │  │stock_fund. │  │ │                  │           │
│  │                  │ │  │(yfinance)  │  │ │                  │           │
│  │                  │ │  └────────────┘  │ │                  │           │
│  │                  │ │  ┌────────────┐  │ │                  │           │
│  │                  │ │  │  fileio    │  │ │                  │           │
│  │                  │ │  │(read/write)│  │ │                  │           │
│  │                  │ │  └────────────┘  │ │                  │           │
│  │                  │ │  ┌────────────┐  │ │                  │           │
│  │                  │ │  │ web_search │  │ │                  │           │
│  │                  │ │  │(ddgs)      │  │ │                  │           │
│  │                  │ │  └────────────┘  │ │                  │           │
│  └──────────────────┘ └──────────────────┘ └──────────────────┘           │
└─────────────────────────────────────────────────────────────────────────────┘
```

---

## Core Components

### 1. AgentLoop (src/agent/loop.py)

The **single ReAct AgentLoop** shared by CLI, FastAPI, and Swarm workers. It follows the ReAct pattern:

**Flow:**
1. User Message → Build Messages (system + history + user)
2. Context Compaction (5 layers)
3. Get Tool Schemas (deferred loading)
4. LLM Chat (gateway.chat)
5. If Tool Calls → Execute Tools → Add Results → Go to step 2
6. If No Tool Calls → Grounding Check
7. If Verified → Return Answer
8. If Unverified + retries left → Nudge + Retry
9. If Unverified + no retries → Mark [UNVERIFIED] → Return Answer

**Key features:**
- **Deferred tool schemas**: Only `load_tools` is initially exposed; full schemas loaded on demand
- **Context compaction**: 5 layers to keep token usage bounded
- **Grounding check**: Fail-closed verification against run artifacts
- **Stall watchdog**: Forces cancel if no progress after 30s
- **Usage tracking**: Counts total/prompt/completion tokens

### 2. FreeTierGateway (src/providers/gateway.py)

Routes LLM calls through free-tier providers with 429 failover:

**Routing priorities:**
1. Groq (8k TPM free) — best for small contexts (<5500 tokens)
2. Mistral (20k TPM free) — if API key available, for larger contexts
3. OpenRouter (100k TPM free) — overflow/fallback
4. MockGateway — deterministic fallback when no keys or API fails

**Rate Limit Handling:**
- Agent sends chat request
- Gateway tries Groq
- If 429/Rate Limit → mark Groq unhealthy, try OpenRouter
- If OpenRouter success → return response
- If OpenRouter fails → use MockGateway
- Schedule Groq re-enable after retry-after period

### 3. ToolCatalog (src/tools/base.py)

Manages tool registration and deferred schema exposure:

**Functions:**
- `register(tool)` — Add tool to catalog
- `tool_names` — List all registered tools
- `hint(name)` — Get 80-char description
- `catalog_text()` — Full catalog text for LLM
- `schemas(names)` — Get schemas for loaded tools only
- `load(names)` — Expose full schemas for named tools
- `reset_exposure()` — Reset to only load_tools

### 4. ToolLifecycle (src/agent/tool_lifecycle.py)

Handles parallel/serial tool execution:

**Execution strategy:**
- Classify tools as readonly vs mutating
- Execute readonly tools in parallel (ThreadPoolExecutor)
- Execute mutating tools serially (in order)
- Dedup by canonical key (name + sorted args)
- Return results with tool_call_id

---

## AgentLoop Workflow

### Step-by-Step Execution

1. User sends message (CLI, API, or Swarm)
2. AgentLoop.run(user_message) called
3. Initialize run directory and persistence
4. Build messages: [system, history..., user]
5. Loop (max_iterations times):
   a. Context compaction (5 layers)
   b. Get tool schemas (deferred)
   c. Call LLM gateway
   d. If tool_calls:
      - Execute via ToolLifecycle
      - Add results to messages
      - Continue loop
   e. If no tool_calls (final answer):
      - Grounding check against artifacts
      - If unverified and retries left: nudge + retry
      - If unverified and no retries: mark [UNVERIFIED]
      - Break and return answer
6. Write final state, trace, usage
7. Return result dict

---

## LLM Gateway Routing

### Provider Selection

**Decision tree:**
1. ctx_tokens < 5500? → Groq (8k TPM free)
2. ctx_tokens >= 5500? → Mistral (20k TPM free, if key available)
3. No Groq/Mistral? → OpenRouter (100k TPM free)
4. No API keys? → MockGateway (deterministic)

### Rate Limit Handling

**Sequence:**
1. Agent calls gateway.chat(messages)
2. Gateway tries Groq API
3. If 429/Rate Limit → mark Groq unhealthy
4. Try OpenRouter API
5. If success → return response
6. If fail → use MockGateway
7. Schedule Groq re-enable after retry-after period

---

## Tool Execution Flow

### Deferred Loading

**Process:**
1. AgentLoop starts → Only `load_tools` exposed
2. LLM sees catalog_text() with 80-char hints
3. LLM calls load_tools(names=[...])
4. Catalog.load(names) exposes full schemas
5. LLM can now call loaded tools with full args

### Tool Execution Batch

**Process:**
1. LLM returns tool call list
2. ToolLifecycle.execute_batch() called
3. Classify: readonly vs mutating
4. Group readonly calls
5. Execute readonly in parallel (ThreadPoolExecutor)
6. Execute mutating serially (in order)
7. Dedup by canonical key
8. Return results with tool_call_id

---

## Context Management (5 Layers)

### Layer 1: Microcompact
- Prune old tool outputs (keep last 4, truncate rest to 200 chars)

### Layer 2: Context Collapse
- Fold long assistant text blocks (>1000 chars → 500 + ... + 200)

### Layer 3: Auto-Compact
- If tokens > 95% of budget, trigger LLM summary
- Timeout: 30s → degrade to hard truncation

### Layer 4: Iterative Update
- If still over budget after compaction, fold again (keep first 500 + last 200 chars)

### Layer 5: Final Fold
- Keep system + first 2 + last 2 messages only

**Decision flow:**
1. Messages (N tokens)
2. Layer 1: N > 70%? → Prune old tool outputs
3. Layer 2: N > 80%? → Collapse long text
4. Layer 3: N > 95%? → LLM Summary (30s timeout)
5. Layer 4: Still over? → Fold compacted blocks
6. Layer 5: Still over? → Hard truncate
7. Continue

---

## Grounding Verification

### Fail-Closed Check

**Process:**
1. Extract numbers from final answer (regex)
2. If no numbers → Verified = True
3. If numbers found:
   a. Check against metrics.json (NAV/P&L)
   b. Check against audit_log.json (fees)
   c. If match ratio >= 50% → Verified = True
   d. If match ratio < 50% → Mark [UNVERIFIED]
4. Return verified status + mismatches

### Verification Logic

1. **Extract numbers** from the final answer (regex for numeric values)
2. **Check against metrics.json** — compare reported NAV/P&L with saved values
3. **Check against audit_log.json** — verify fee breakdowns match
4. **Fail-closed**: If <50% of numeric claims match artifacts, mark as unverified
5. **Retry cap**: Max 2 grounding retries before accepting with [UNVERIFIED] flag

---

## Paper Trading Engine

### Indian Fee Model (2026)

**DELIVERY (delivery trading):**
- STT: 0.1% (both sides)
- Stamp Duty: 0.015% (buy)
- DP Charge: 15.93 (sell)
- Exchange: 0.00307%
- SEBI: 0.0001%
- GST: 18% on brokerage + exchange + sebi
- Slippage: configurable bps

**INTRADAY (MIS trading):**
- Brokerage: 0.03% or 20 (min)
- STT: 0.025% (sell only)
- Stamp Duty: 0.003% (buy)
- Exchange: 0.00307%
- SEBI: 0.0001%
- GST: 18% on brokerage + exchange + sebi
- Slippage: configurable bps

### Order Flow

**Sequence:**
1. Agent calls place_order(symbol, side, qty, price)
2. PaperEngine checks drawdown kill switch
3. PaperEngine normalizes ticker (RELIANCE → RELIANCE.NS)
4. PaperEngine computes Indian fees
5. PaperEngine executes trade (buy/sell)
6. PaperEngine updates SQLite (positions, account, trades)
7. PaperEngine inserts audit entry
8. PaperEngine returns {status, symbol, qty, exec_price, fees}

---

## Swarm Layer

### Swarm Runtime

**Presets:**

1. **bull_bear_committee**: Bull vs Bear debate with PM synthesis
   - Bull: market_data, stock_fundamentals, backtest (readonly)
   - Bear: market_data, stock_fundamentals, backtest (readonly)
   - PM: read_file, load_skill, paper_trade (synthesis)

2. **quant_research**: Quant research desk
   - Quant: market_data, backtest, stock_fundamentals, bash, read/write (research)
   - Risk: market_data, stock_fundamentals, fred_macro, read_file (readonly)
   - PM: read_file, load_skill, paper_trade (synthesis)

3. **risk_audit**: Risk audit of portfolio/strategy
   - Auditor: market_data, paper_trade, stock_fundamentals (readonly)
   - Reporter: read_file, write_file, load_skill (report generation)

### Evidence Handoff

**Process:**
1. Bull role runs → writes answer.md to run dir → handoff report
2. Bear role runs → writes answer.md to run dir → handoff report
3. PM role runs → receives build_handoff(bull + bear reports) → synthesizes verdict
4. PM writes answer.md to run dir
5. Extract recommendation (buy/hold/sell) from PM report

---

## CLI Workflow

### Interactive REPL

**Startup:**
1. python src/main.py
2. Build Tool Catalog (14 tools)
3. Initialize AgentLoop + Gateway
4. Interactive REPL starts

**Commands:**
- `text` → Send message to AgentLoop → Display response
- `/help` → Show all commands
- `/tools` → List registered tools
- `/history` → Show last 10 runs
- `/artifacts` → Show last 5 run artifacts
- `/halt` → Cancel any running loop
- `/resume` → Start new command
- `/swarm <preset> <target>` → Run swarm committee
- `/quit` → Exit (cancel swarm first)

### Swarm Live Display

**Process:**
1. User: /swarm bull_bear_committee RELIANCE
2. Cancel any existing swarm
3. Clean previous run dirs for this preset
4. Start swarm in background thread
5. Live display: Check role reports every 0.5s
6. When thread dies → clear swarm_running flag

---

## FastAPI Workflow

### API Server

**Startup:**
1. python src/main.py serve
2. Start Uvicorn on port 8000
3. FastAPI App Ready

**Endpoints:**

| Method | Endpoint | Description |
|---|---|---|
| GET | /health | Health check + tool count |
| POST | /chat | Send message to agent |
| POST | /halt | Halt paper trading |
| POST | /resume | Resume paper trading |
| POST | /swarm | Start swarm committee |
| GET | /swarm/status | Swarm running status |
| GET | /swarm/result | Swarm result JSON |
| GET | /swarm/presets | Available presets |

### Swarm Background Execution

**Process:**
1. POST /swarm with {preset, target, market}
2. Validate preset
3. Set _swarm_running = True
4. Start background thread
5. Thread runs SwarmRuntime.start()
6. Thread stores result in runs/swarm_{preset}/result.json
7. Thread sets _swarm_running = False

---

## Run Persistence & Provenance

### Run Directory Structure

```
runs/
├── <timestamp>_<uuid>/
│   ├── code/           # Code artifacts
│   ├── logs/           # Log files
│   ├── artifacts/      # JSON/CSV artifacts
│   ├── req.json        # Original request
│   ├── state.json      # Success/failure status
│   ├── run_manifest.json  # System prompt hash + tool names
│   └── trace.jsonl     # Iteration trace
├── swarm_bull_bear_committee/
│   └── result.json     # Swarm result
└── swarm_quant_research/
    └── result.json     # Swarm result
```

### Provenance Files

| File | Content | Purpose |
|---|---|---|
| req.json | Prompt + context | Reproduce exact request |
| state.json | status (success/failed) | Track execution outcome |
| run_manifest.json | system_prompt_hash, tool_names, timestamp | Verify reproducibility |
| trace.jsonl | Iteration trace (JSONL) | Audit execution path |
| answer.md | Final answer per role (swarm) | Per-role output |

---

## Summary: Complete Execution Flow

### End-to-End Flow

1. **User Input** → CLI or FastAPI
2. **AgentLoop** → Build Messages
3. **Context Compact** → 5 layers
4. **Get Tool Schemas** → Deferred loading
5. **LLM Call** → Groq/OpenRouter/MockGateway
6. **Tool Calls?** → Yes: Execute Tools → Continue; No: Grounding Check
7. **Grounding Check** → Verify against artifacts
8. **Persistence** → Write run_manifest.json, trace.jsonl, state.json

### Component Interaction Diagram

```
User Input
    │
    ▼
┌─────────────┐
│  CLI/API    │
└──────┬──────┘
       │
       ▼
┌─────────────┐     ┌─────────────┐
│  AgentLoop  │────▶│  Gateway    │
└──────┬──────┘     └──────┬──────┘
       │                     │
       ▼                     ▼
┌─────────────┐     ┌─────────────┐
│  Catalog    │     │  Groq/      │
│  (tools)    │     │  OpenRouter │
└──────┬──────┘     │  /Mock      │
       │             └──────┬──────┘
       ▼                    │
┌─────────────┐              │
│ ToolLifecycle│◀────────────┘
│ (execute)   │
└──────┬──────┘
       │
       ▼
┌─────────────┐
│  Grounding  │
│  (verify)   │
└──────┬──────┘
       │
       ▼
┌─────────────┐
│  Persist    │
│  (runs/)    │
└─────────────┘
```

---

*This document describes the complete workflow of TradeIt. All diagrams are text-based for easy viewing in any editor.*
