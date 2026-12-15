# Execution and data flow

**VERIFIED** here means that the control flow was traced in source. Examples below use illustrative inputs. Observed execution is identified separately in [evaluation](07-existing-evaluation.md).

```mermaid
flowchart LR
  Symbol --> Normalize --> Fetch[Yahoo history or cache]
  Fetch --> Bars[Clean dated OHLCV]
  Bars --> Indicators
  Indicators --> Chart
  Indicators --> Snapshot
  Account[(Paper ledger)] --> Snapshot
  Fundamentals --> Snapshot --> Signal
  Bars --> Simulation
  Rules --> Simulation --> Artifacts[Metrics / trades / equity]
  Artifacts --> Inspector --> UI
  Ticket --> Fees --> Fill[Risk checks and simulated execution]
  Fill --> Account
```

### Research text and thread lifecycle

1. **CLI or generic HTTP.** A REPL input such as “research TCS” enters `src/cli.py:60,219`. The CLI reuses the loop but calls `run(cmd)` without history. HTTP `POST /chat` takes message, optional history and iteration count, clamps the count, reads halt status and rejects while a swarm is running. It builds a fresh catalog/gateway. `AgentLoop.run` saves request/manifest, assembles system/history/user, compacts, gets a completion, dispatches normalized calls, records evidence and returns a text result. The HTTP wrapper also attaches grounding. No-key output may be a canned answer reached without a tool. Exceptions, iteration budget and cancellation produce distinct paths, some of which still return success. See `src/main.py:55–64,104–129`, `src/agent/loop.py:21–49,183–211,248–302,361–431`.
2. **Sidebar research.** Browser sends “analyse today’s market” with thread/symbol/period via `src/ui/app.js:3283` to `src/chatbot/router.py:57`. `run_assistant_turn` loads/creates a thread, strips the message, rejects empty text, adds the user turn, builds the scoped catalog and snapshots account state. With a key the model may request the index overview. With no key deterministic intent handling selects actions. The data action normalizes names and requests up to four index summaries for an overview. Reply, pills, proposal state and grounding metadata are saved before returning JSON for rendering. Thread selection, rename and deletion use the thread routes and DB, independent of generic chat. See `src/chatbot/agent.py:45–221,224–345`, `src/chatbot/tools.py:445–561`, `src/chatbot/store.py:161–202,234–288`.
3. **Confirm a proposal.** For “buy 2 shares”, `_DraftPaperOrderTool.execute` builds an awaiting-confirmation ticket, including price and preview, in the thread. A verbal order confirmation points the user to the confirm button. Browser submits action type, session ID and proposal ID. Handler loads thread, checks pending dict and checks ID if supplied, then calls `place_order`, records filled/rejected text and persists. Dismiss clears the card. Strategy confirmation instead writes the validated draft and refreshes the catalog, also reachable by explicit text. The confirm endpoint does not test that the proposal is still awaiting confirmation before dispatch. Order commit and thread persistence occur separately. See `src/chatbot/tools.py:330–361,583–650`, `src/chatbot/agent.py:45–69,348–446`, `src/ui/app.js:3327`.

### Market, signals and simulated execution

4. **Look up a chart.** Search uses curated symbols and optional cached Yahoo search, then ticker aliases normalize user selection. For a one-day view the default interval is five minutes. `MarketDataTool.execute` checks a symbol/period/interval cache, fetches history, may substitute NSE bars for sparse BSE history and patches the latest daily bar. The service filters invalid bars, can recover/merge cached series, derives SMA20/50, RSI14 and change/volume summary. Market route may add fundamentals. Missing bars yield an unavailable payload, and the watchlist omits unavailable symbols. JS uses the response for chart/summary. See `src/trading/symbols.py:137–178`, `src/tools/market.py:149,211–259`, `src/workstation/market_service.py:34–140,212–264`, `src/workstation/routers/market.py:19–75`, `src/ui/app.js:1077,2289`.
5. **Evaluate live signal.** UI submits active symbol to `/api/live-signal`. Service validates ticker or raises HTTP 400, fetches chart and daily context, fundamentals, holdings and NAV. Snapshot derives risk capacity and recent closes. A missing positive close terminates with HOLD/unavailable. Otherwise technical and valuation assessments feed a final PM assessment, each with a quantitative fallback. Code clips buy/sell quantity, returns mode, agents, levels, rationale and a grounding report. There is no order call on this path. See `src/ui/app.js:2709`, `src/workstation/market_service.py:302–348`, `src/swarm/live_signal.py:78,296,349–372,456–540`.
6. **Preview → buy → ledger.** Browser posts a fee preview, then a separate order. Pydantic constrains quantity and nonnegative price. The route checks halt, normalizes symbol and resolves missing price from cached/latest bars. Engine checks controls, drawdown, position count, proposed buy value, sector if known, cash/available shares. It computes fees and an adverse execution price, updates cash and weighted entry/remaining position, inserts trade and audit rows, commits and returns fill/fees/NAV. A rejection returns a reason. Portfolio values holdings from prices with entry-price fallback. Ledger sums the returned page of fees. The direct order API has no persisted draft prerequisite. See `src/ui/app.js:1202,1265,2006`, `src/workstation/schemas.py:9–24`, `src/workstation/routers/portfolio.py:19–128,133–184`, `src/trading/paper_engine.py:129–158,182–260`.

### Backtests, saved strategies and committees

7. **Simulate momentum for six months.** UI posts capital, quantity/auto-size, product, ticker, period and slug. Unknown strategy or delisted ticker returns HTTP 400. Backtest route fetches daily bars, passes them and optional registry rules to the script builder. Child tries Yahoo again, then selects usable fresher fallback bars, computes indicators, enters/exits on per-bar conditions, sizes orders against cash and tracks fees/equity. Script saves metrics including return/drawdown and trade records. Tool scrubs before launch, stores script, invokes child and marks state by process status. An empty dataset can yield a successful exit with an error in metrics. Run inspector reads bounded files and UI can reopen detail by ID or get 404. See `src/workstation/routers/backtest.py:24–114`, `src/workstation/backtest_builder.py:26–99,132–309`, `src/tools/backtest.py:17–35`, `src/core/sandbox.py:93–137`, `src/ui/app.js:1412,1456,1611`.

```mermaid
sequenceDiagram
  participant U as Browser
  participant A as Backtest route
  participant M as Market service
  participant B as Backtest tool
  participant P as Python child
  participant F as Run files
  U->>A: POST strategy, symbol, capital, period
  A->>M: Resolve daily bars
  M-->>A: Live or cached series, or empty
  A->>B: Generated Python with embedded bars
  alt AST accepted
    B->>F: Create run and save code
    B->>P: Execute with deadline
    P->>F: Write available metrics and CSVs
    B->>F: Record success or failure
    A->>F: Inspect result
  else AST rejected
    B-->>A: Blocked with violations
  end
  A-->>U: Status, console output and available run detail
```

8. **Build and revisit a strategy.** On the builder API, “RSI above 55 with ATR stop” becomes create/refine intent, parsed constraints merged with defaults, generated code and AST result. An optional model call supplies descriptive notes. A subsequent test intent resolves ticker/period and executes the draft. Analyze uses existing run detail, or can run a default draft when none exists. Session saves messages, steps, draft and run ID in builder_threads. A save request validates again, then writes a Python module/registry, a preset YAML, or both, depending on kind. Sidebar proposal uses shared parser and registration, with its own assistant DB. Unknown indicator handling is finite and parameter mapping is rule-based. See `src/workstation/routers/strategy_builder.py:106–176,183–314`, `src/trading/strategy_builder.py:285,328–365,588,641,717,920–975`.
9. **Run a bull/bear committee.** Browser POSTs preset/target to `/swarm`. Unknown built-in returns 400, active job 409. A daemon thread invokes runtime, and the browser polls status. Runtime creates a new directory, loads role definitions, runs bull then bear, includes prior report excerpts/artifact paths, merges evidence and checkpoints each result. Last role synthesizes without tools. Timeout, missing output or mock PM response can trigger deterministic synthesis. Verdict extraction accepts JSON/text then falls back to word matching. A grounding report, answer, manifest and per-preset result file are written. HTTP background exceptions become an error result file and the running flag clears. CLI/tool also invoke runtime directly. See `src/main.py:160–228`, `src/swarm/runtime.py:100–149,165–236,262–355,374–424`, `src/swarm/worker.py:110–176`, `src/ui/app.js:1963,1982`.
10. **Operator controls.** Halt/resume set a DB control and process flags. HTTP halt clears the swarm-running flag without passing cancellation to its worker thread. Reset summary counts ledger/run state. Confirmed reset rejects an active swarm flag, resets account/control tables and removes children of the runs directory. Its scope excludes assistant/builder databases, saved strategies and cache. Traced only. See `src/main.py:132–158,192–209`, `src/workstation/routers/reset.py:17–89`, `src/trading/paper_engine.py:39–81`.

**UNKNOWN** — Actual upstream responses, market availability at a given time, model-selected branches, end-user rendering and post-crash recovery cannot be deduced from a static trace.
