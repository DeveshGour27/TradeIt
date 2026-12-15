# Current architecture

**VERIFIED (source)** — A Python application hosts several interfaces over shared local files and databases. The CLI runs in its own process. A served browser communicates over HTTP with FastAPI. Model inference, financial data and search cross the host boundary. The web process starts a thread for a preset committee and creates child Python processes for scripts. See `src/main.py:28–34,192–209,236–244`, `src/tools/backtest.py:17–35`.

```mermaid
flowchart LR
  User --> Browser
  User --> CLI[Rich CLI]
  Browser -->|HTTP and static assets| API[FastAPI workstation]
  API --> Local[Trading and research services]
  CLI --> Local
  Local -->|OpenAI SDK| Providers[Groq / Mistral / OpenRouter]
  Local -->|quotes and research| Data[Yahoo Finance / FRED / web]
  Local --> DB[(SQLite)]
  Local --> FS[Cache, strategies and runs]
  Local --> Child[Python backtest subprocess]
  Child --> FS
  Child --> Data
```

### Component relationships

```mermaid
flowchart TD
  CLI[CLI] --> Loop[AgentLoop]
  Generic[POST /chat] --> Loop
  Assistant[Threaded assistant] -->|keyed turn| Loop
  Assistant -->|offline or explicit confirmation| Actions[Workstation actions]
  Loop --> Catalog[Registered tools]
  Catalog --> Actions
  Catalog --> Swarm[Preset runtime]
  Swarm -->|scoped workers and final synthesis| Loop
  Routes[Workstation routes] --> Actions
  Actions --> Ledger[PaperEngine]
  Actions --> Builder[Rules and simulation builder]
  Actions --> Market[Market service]
  Market --> Signal[Live signal pipeline]
  Signal --> GW[Provider gateway]
  Loop --> GW
  Builder -->|optional draft notes| GW
  Builder --> Sandbox[BacktestTool / sandbox]
```

| Component and evidence | Input → output and consumers | State ownership and effects |
|---|---|---|
| Browser, CLI and HTTP dispatcher · `src/ui/app.js:503,3283`, `src/cli.py:60,219`, `src/main.py:104–128,160–228` | Form or user text → JSON request, view update or terminal report. CLI commands can bypass agents. | Browser stores display/session selection locally. HTTP swarm status, event buffer and halt flag are process globals with a lock for swarm bookkeeping. |
| Assistant · `src/chatbot/agent.py:224–345`, `src/chatbot/store.py:53,161` | Message + thread → reply, UI actions, pending proposals and thread list. Uses scoped tools, market, engine, builder and optionally AgentLoop. | SQLite assistant_threads stores messages, proposal JSON, symbol, period, title and last run reference. Confirmation writes to a separate ledger/catalog. |
| Research loop and gateway · `src/agent/loop.py:183–210,292–374`, `src/providers/gateway.py:69–155` | Prompt, caller-supplied history and schemas → model text/calls, usage and trace for CLI/API/roles. | Per-run messages, dedup state and filesystem output. Gateway-instance health timers. Remote inference may receive user text, tool evidence and portfolio context. |
| Preset orchestration · `src/swarm/runtime.py:100–149,165–236,286–321` | Named preset + market/target → role reports, final verdict and manifest for CLI, HTTP or tool. Depends on scoped loops and handoffs. | Role reports/checkpoints in memory and on disk. Shared gateway. Later workers receive earlier report excerpts. |
| Market and live signal · `src/tools/market.py:205–259`, `src/workstation/market_service.py:212–264,302–348`, `src/swarm/live_signal.py:349` | Ticker query → dated bars, indicators and optionally fundamentals. Snapshot + portfolio → three assessments and suggested trade parameters for UI. | JSON disk caches, short-lived missing-price state, read access to paper account, provider calls for eligible signals. Signal itself returns data. |
| Paper engine · `src/trading/paper_engine.py:17–55,129,182–259` | Ticket + price/product → rejected reason or simulated fill. Consumers include HTTP, tools and explicit chat confirmation. | Owns SQLite account, positions, trades, audit and controls. Peak NAV/sector lookup cache are instance fields. Construction initializes schema/account and can migrate delisted holdings even on a read path. |
| Rule builder and sandbox · `src/trading/strategy_builder.py:285,717,890,920`, `src/core/sandbox.py:105` | Message/draft → canonical rules, Python/YAML preview. Selected rules + bars → generated script → status, metrics, trades/equity. | Builder stores threads/drafts in builder_threads.db and process memory. Save writes strategy module/registry and/or preset YAML and updates PRESETS in memory. Sandbox gets host environment, project import path, work directory and time/resource limits. |
| Provenance and inspection · `src/core/state.py:13–40`, `src/core/grounding.py:12,91,235`, `src/workstation/utils.py:71–149` | Prompt/tool outputs, script output and reports → request/manifest/state, selected metrics and events → UI run detail and grounding metadata. | Files are local. Core loop, backtest and swarm can have different run IDs even for one user request. `src/memory/sqlite_store.py:16` additionally defines generic tables with no production caller identified. |

**Boundary assumptions (INFERRED)** — Mutable project-relative paths, single paper account and process-local coordination fit a single-instance workstation. No application login, user-to-thread authorization or durable job queue was identified in the route wiring. Network binding, operator identity, isolation of subprocesses and any reverse proxy outside the repository are **UNKNOWN**. The file and shell tools act with the service process’s filesystem/OS permissions. See `src/main.py:26–52,236`, `src/chatbot/router.py:26–74`, `src/tools/fileio.py:6–12`, `src/tools/bash_tool.py:14–24`.
