# AI system map

**VERIFIED (implementation)** — There are multiple orchestration paths. Agent names describe prompts or catalogs inside the Python application. They do not imply separate services, weights, identities or independent training.

### Provider and model assignment

All live components below use `FreeTierGateway` unless a caller injects a replacement. No role pins its own model. Configured candidates, in order within each provider, are Groq (`qwen/qwen3.8-27b`, `openai/gpt-oss-120b`, `openai/gpt-oss-20b`), Mistral (`mistral-small-latest`, `mistral-large-latest`, `codestral-latest`) and OpenRouter (`openrouter/free`). Availability, pricing and identity of the model behind a provider alias are **UNKNOWN**. See `providers.yaml:7–47`.

The primary selector prefers keyed Groq below 5,500 estimated content tokens and keyed Mistral for larger inputs, then available alternatives. Gateway tries eligible providers/models, normalizes streamed tool-call fragments and usage, retries unsupported stream options, temporarily marks a provider unhealthy after all its candidates are rate/context limited, and falls back to keyword-driven MockGateway or deterministic text. Default request timeout is 25s. Streaming is collected in-process. Mock usage can be synthetic. See `src/providers/routing.py:18–61`, `src/providers/gateway.py:69–199`, `src/agent/loop.py:15–64`.

### Call and role inventory

| Caller and prompt source | Inputs, authority, output and stop |
|---|---|
| Generic researcher · `src/agent/loop.py:183,448`, `src/cli.py:30,219`, `src/main.py:104` | System asks for trading research with the catalog and preloaded names. User message plus optional caller history. Chooses text or function calls across the general catalog, including direct simulated execution. Returns content/usage/events. Normal default 8 iterations. |
| Sidebar analyst · `src/chatbot/agent.py:240–310`, `src/agent/engine.py:24–60` | Prompt adds IST time, entry-valued NAV/cash/count, strategy names, pending strategy and instructions on data, dates, global scope, risk and confirmations. Up to seven preceding thread messages plus current input. Nine domain actions below. Maximum six iterations with key, deterministic fallback for no key/mock, explicit pending confirmations routed directly. Output is prose plus application-owned proposals/pills/actions. |
| Context summarizer · `src/agent/loop.py:456–507` | One non-streaming, tool-free call asks to retain findings, numbers and decisions. Serialized non-system messages feed summary text, inserted under the system message with recent tail. 30s join, fallback truncation. No independent persistent memory or trading authority. |
| Strategy-builder commentator · `src/trading/strategy_builder.py:615–640`, `src/workstation/routers/strategy_builder.py:217–248` | One optional keyed call, 12s request timeout. System includes validated rules, name, kind and roles. Last four messages and request for short notes/clarifications. No tools or rule-write authority. Reads content on the gateway return tuple so normal live response text is lost. |
| Preset workers · `src/swarm/worker.py:27–104,110–176`, `src/swarm/runtime.py:151–232` | YAML system text plus target/market/role, previous report excerpts and shared file paths when available. One scoped loop per analyst, one shared gateway per committee. Each returns text, usage, trace, status and run path. Timed-out role can report partial metrics. Exact roles below. |
| Final preset role · `src/swarm/runtime.py:286–321,351–423` | Last YAML role gets its role instructions plus generic PM rules, sizing assumptions and prior reports, target as user input. A single tools-disabled synthesis call. Deadline/error/mock fallback can aggregate earlier text. Code extracts buy/sell/hold, checks merged artifacts and persists reports. |
| Live technical analyst · `src/swarm/live_signal.py:349–403` | Single no-tool JSON request. Snapshot includes chart and daily indicators, six recent closes, fundamentals and portfolio. Prompt limits analysis to technicals. Output stance, score and summary. Quantitative technical score supplies fallback. |
| Live valuation/risk analyst · `src/swarm/live_signal.py:240,405–444` | Same snapshot, separately instructed on valuation and portfolio limits. Same three-field result, with quantitative fallback. No access to ledger tools. |
| Live PM · `src/swarm/live_signal.py:296,445–540` | Snapshot plus both analyst objects → verdict, confidence, stop/target, suggested qty, rationale and risks. Code normalizes stance, constrains size and handles halt. Fallback uses 55% technical / 45% fundamental-risk score. Request-local state only. PM does not place a trade. |

**Preset roles and effective catalog.** Limits are worker iterations. Final role always has one synthesis iteration in runtime. Names refer to callable tools in the table below.

| Preset / source | Roles in execution order |
|---|---|
| Bull/bear · `src/swarm/presets/bull_bear_committee.yaml:8–41` | **bull** builds an upside case, **bear** a downside case (4 each). Both get market_data, stock_fundamentals, backtest, read_file and load_skill. **pm_synthesizer** combines the reports. |
| Quant · `src/swarm/presets/quant_research.yaml:8–58` | **data_scout** collects price/fundamentals with market_data and stock_fundamentals. **quant_dev** tests rules with both plus backtest, bash, read_file and write_file. **risk_reviewer** assesses drawdown/exposure/costs with market_data, stock_fundamentals, fred_macro, read_file and load_skill (6 each). **pm_synthesizer** produces a recommendation. |
| Risk · `src/swarm/presets/risk_audit.yaml:8–43` | **portfolio_auditor** reviews limits/costs with market_data, paper_trade, paper_audit_log, stock_fundamentals, read_file and load_skill. **risk_officer** develops findings/actions with read_file, write_file and load_skill (6 each). **reporter** asks for go/no-go but also receives the generic final-role PM verdict prompt. |
| Custom · `src/trading/strategy_builder.py:246,285,949–965`, `src/swarm/runtime.py:151–166` | Saved YAML can supply role names, instructions, tools and limits. Worker catalog accepts recognized tool names. Actual user-created roles are outside the inspected baseline. |

### Tool inventory and permission model

`BaseTool.to_schema` exposes JSON function schemas. Execution decodes arguments, looks up the registered tool, catches exceptions and records output as tool-message content. Schemas guide model output. ToolLifecycle does not generically validate arguments against JSON Schema. “Readonly” affects scheduling, and can include cache writes or session changes. Access is effectively catalog membership plus service process permissions, with specific gates listed below. See `src/tools/base.py:5–57`, `src/agent/tool_lifecycle.py:20–76`. Square brackets indicate optional inputs.

| General callable and implementation | Input → output, dependencies, checks and effects |
|---|---|
| load_tools · `src/agent/tool_loading.py:16–44` | names[] → loaded names/status or unknown-name error. Updates current catalog schema exposure. Small scoped catalogs preload all actions. |
| market_data · `src/tools/market.py:205` | symbol [period, interval] → dated OHLCV bars, last close/count or error. Normalizes symbol and period, yfinance, disk TTL cache. |
| stock_fundamentals · `src/tools/stock_fundamentals.py:30` | symbol [section] → selected info or columns/data for quarterly financials or balance sheet. yfinance with cache and stale-on-error handling. Unknown section returns error. |
| fred_macro · `src/tools/fred_macro.py:11` | series_id [limit] → dated observations or error. Optional FRED key or public CSV, one-day disk cache. |
| web_search / web_reader · `src/tools/web_search.py:5`, `src/tools/web_reader.py:5` | Query [max_results] → DDGS titles/URLs/snippets. URL → fetched and parsed text up to 6,000 characters via HTTPX and BeautifulSoup. Both return error JSON on exception. |
| load_skill · `src/tools/load_skill.py:8` | name → first 6,000 characters of a matching local Markdown guide or missing-skill error. Retrieval is named-file lookup. |
| read_file / write_file / edit_file · `src/tools/fileio.py:6–50` | path → text up to 8,000 chars. path + content → create/overwrite and return path/status. path + old/new → replace first match or error. Resolved path string-prefix comparison includes project working directory. |
| bash · `src/tools/bash_tool.py:9` | command → bounded stdout/stderr/exit code or timeout/error. Shell inherits process environment, 30s timeout. No command-specific approval step in this implementation. |
| backtest · `src/tools/backtest.py:7` | code [timeout] → blocked violations or child process status/output/artifacts/run directory. Requires writable run storage and Python libs. AST checks and subprocess limits in `src/core/sandbox.py:17,105`. |
| paper_trade / paper_audit_log · `src/tools/paper_trade.py:9,66` | symbol, side, qty, price [product] → fill/rejection. Can fetch price and writes simulated ledger after engine checks. [limit] → count/entries with parsed fee details. Both construct PaperEngine. |
| swarm · `src/tools/swarm.py:9` | preset, target [market, max_iterations] → serialized committee export. Synchronously invokes runtime, can call role tools and write multiple runs. Schema advertises three presets. Runtime rejects unknown presets. |

All preceding tools are registered for CLI/generic chat. Swarm worker access is the explicit per-role list above (with schema loading as applicable). Sidebar receives **swarm plus the following eight tools**. The live-signal roles and builder commentator have no tools. There is no user confirmation in the general catalog for shell/file/ledger actions. An assistant-launched swarm inherits preset worker capabilities. See `src/cli.py:30–39`, `src/swarm/worker.py:27–70`, `src/chatbot/tools.py:680–691`.

| Sidebar callable · line in `src/chatbot/tools.py` | Input → output and effects |
|---|---|
| list_backtest_strategies · 231 | {} → builtin_strategies, custom_strategies, all_strategies. Reads registry and adds an activity pill. |
| detect_and_propose_strategy · 249 | strategy_text plus optional name, entry/trend, periods, RSI comparison/thresholds, volume/breakout and stop parameters (schema lines 255–285) → normalized rules, proposal ID, unsupported indicators, catalog match and AST result. Sets thread pending draft. |
| register_strategy_to_backtest · 330 | confirmed boolean → confirmation_required, missing-draft error or added slug/name. Checks both flag and explicit user confirmation, saves draft and queues UI selection. |
| run_backtest_action · 364 | [strategy, symbol, period, capital, product] → run_id and metrics. Normalizes period/product, uses pending rules or catalog with momentum fallback. Writes run, updates thread and UI action. |
| fetch_mentioned_data · 445 | [symbols[], market_overview, include_portfolio, include_audit_log, period] → market/portfolio evidence. Uses service and engine, caps symbols at three or four for overview, updates pills. |
| web_search_action · 564 | query [max_results] → underlying web search output. Calls search adapter and adds pill. |
| draft_paper_order · 583 | symbol, side, qty [price, product] → pending proposal and preview. Normalizes inputs, resolves price, reads holdings and computes fees. Order submission is a separate handler. |
| switch_workstation_view · 651 | [symbol, view, deck] → queued UI action. Normalizes symbol when supplied and changes UI action list. |

### Context, execution and evidence

```mermaid
flowchart TD
  Request --> P[System prompt plus history and user]
  P --> C[Prune, fold or summarize context]
  C --> L{Last iteration?}
  L -->|yes| S[Tool-free final synthesis]
  L -->|no| M[Model with exposed schemas]
  M -->|calls| T[Decode, check repeats, run registered tools]
  T --> A[Record selected raw evidence and append shortened tool replies]
  A --> C
  M -->|answer| G{Numeric check needs retry?}
  G -->|yes within budget| C
  G -->|no| R[Return content, usage, trace, run path]
  S --> R
  M -->|gateway exception| N[Add retry instruction]
  N --> C
```

- **VERIFIED** Tools marked read-only execute first on up to four threads, mutating tools then execute serially. Results are placed in original call order. Within-run canonical name/args keys deduplicate successes, a third identical request is blocked, and earlier successes normally hit the dedup marker before replay lookup. See `src/agent/loop.py:330–380`, `src/agent/tool_lifecycle.py:24–76`.
- **VERIFIED** Old tool strings are shortened when more than six exist, long assistant messages are folded, a four-characters-per-token estimate triggers summarization above 95% of 6,000. Core loop supplies zero schema length to that estimator. Timeout/no summary keeps system, early and recent messages. Raw supported results go to artifacts before trimming market bars or financial statements for the prompt. Persisted artifacts include observable messages/requests, outputs and event metadata depending on path. No dedicated private reasoning or vector-memory store identified. See `src/agent/loop.py:361–382,456–554`, `src/agent/context_meter.py:5–36`, `src/core/grounding.py:91–203`.
- **VERIFIED** Preset workers run sequentially with cooldown, cooperative cancellation and deadlines. Upstream excerpts are capped at 1,200 characters for later workers and 2,000 per report for final handoff. Worker completion/timeout, errors, tool exhaustion and grounding retries are operational stop conditions. The core watchdog checks a 120s stall, without forcibly interrupting a running external call. See `src/swarm/runtime.py:165–236,286–353`, `src/swarm/handoff.py:3`, `src/agent/loop.py:209–246,384–430`.
- **Classification** — Tool-enabled turns implement bounded ReAct-style execution. Committees implement a predetermined orchestrator/worker sequence and prompt chaining. Live signals use fixed sequential calls, deterministic scoring and clamping. Provider routing, rule parsing, file lookup and fallback intent matching are deterministic. Model tool choice, commentary, compression and synthesis are probabilistic when a live model responds. Numeric checks form a limited verify/retry loop. Human approval exists on sidebar proposals. No general planner, learned evaluator, iterative strategy optimizer or embedding-indexed RAG pipeline was found in these entry points.
