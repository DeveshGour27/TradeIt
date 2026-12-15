# TradeIt · Stage 01 handoff

**Baseline** — `main` at `573f7c487a3d4f05c6e5f13a07d23ca11d56f191`. Discovery only. **DOCUMENTED objective:** standalone free-tier Indian-market research and INR paper trading. **INFERRED user:** an individual researcher/operator. No formal owner acceptance criteria were found. See `README.md:3–26`.

**VERIFIED architecture and flows**

- `pyproject.toml:30–36` → `src/main.py:240` selects Rich CLI or Uvicorn/FastAPI. Static HTML/CSS/JS calls same-origin routes. `POST /chat` has caller-provided history and a broad tool catalog. `POST /api/chat/send` has persisted threads, nine domain tools and explicit proposal actions. Begin at `src/main.py:104`, `src/chatbot/agent.py:224,348`.
- `AgentLoop.run` builds messages and schemas, selects tools, persists selected evidence, compacts context and terminates on answer, cancellation or budget. Groq/Mistral/OpenRouter are OpenAI-compatible candidates with deterministic/mock fallback. Core tool actions include shell, file, market and paper ledger. See `src/agent/loop.py:183`, `src/providers/gateway.py:108`, `src/cli.py:30`.
- Preset research is sequential: YAML-scoped workers hand previous report excerpts/artifacts to later workers, then a tool-free final role synthesizes. Live signal is a separate fixed technical → valuation/risk → PM sequence over the same snapshot, with quantitative fallbacks. See `src/swarm/runtime.py:165,286`, `src/swarm/live_signal.py:349`.
- Ticker → Yahoo/cache → cleaned bars/indicators → chart or signal. Order → price/fee/risk checks → local cash, positions, trades and audit rows. Default paper capital ₹1,000,000. See `src/workstation/market_service.py:212,302`, `src/trading/paper_engine.py:17,129,182`. No broker execution path found.
- Rule text → deterministic parsing/generated Python or YAML → optional saved catalog entry. Backtest request → generated pandas/NumPy script → AST check and timed Python child → metrics, trades, equity and run inspector. The UI has its own implementations of named strategies. See `src/trading/strategy_builder.py:365,920`, `src/workstation/backtest_builder.py:26`, `src/core/sandbox.py:105`.
- Local SQLite databases separate the paper account, assistant threads and builder threads. JSON caches and run artifacts are filesystem state. Web swarm status and engine peak NAV are process/instance-local. No tracked lockfile or service deployment manifest found. Python ≥3.11, POSIX resource controls, writable paths, optional model credentials and external feeds are relevant constraints.

**Status** — 35 selected tests passed in a temporary export. Direct service checks exercised a simulated buy, thread persistence, fallback signal and mock committee. Offline assistant catalog listing returned a heading without entries. Live LLM, market accuracy, browser workflows and full CI remain unverified.

**Priorities for evaluation** — “Verified” can mean half of extracted numbers matched, even where the comparison loses claim identity. Readonly is a scheduling flag and some tools mutate state. Confirmations differ across surfaces. Checkpoint files are produced, but ordinary start clears a new directory before lookup. Named momentum rules differ between script and workstation. Ask the owner to define the deployment/user boundary, canonical simulation/fee rules, evidence and freshness requirements, model authority, and acceptable cost/latency. Current architecture can be evaluated with these questions open. Production fitness remains **UNKNOWN**.

| Read next | Contents |
|---|---|
| [Summary](00-summary.md) · [Product context](01-project-context.md) | Objective, stakeholders, requirements and scope |
| [Repository map](02-repository-map.md) · [Architecture](03-current-architecture.md) | Source ownership, runtime boundaries, diagrams |
| [Execution](04-execution-and-data-flow.md) · [AI system](05-agentic-system-map.md) | Scenarios, models, prompts, access and tools |
| [Capabilities](06-capability-inventory.md) · [Evaluation](07-existing-evaluation.md) | Exercised behavior, gaps, tests and results |
| [Questions](08-assumptions-and-open-questions.md) · [Coverage](09-inspection-coverage.md) | Conflicting evidence, owner decisions and exclusions |
