# TradeIt — Indian equity research and analyst evaluation

TradeIt records what its analysts predict and compares their calls with subsequent
NSE/BSE price movements. Use the Terminal to generate a signal, run a committee
in Swarm, then open **Research Lab → Analyst Lab** to inspect the results.

### Project scope and attribution

The starting point was a free-tier recreation of the core agent architecture
from [HKUDS/Vibe-Trading](https://github.com/HKUDS/Vibe-Trading). TradeIt's
project-specific work connects Indian ticker handling, INR paper accounting,
role permissions and numeric evidence checks with a local evaluation ledger.
The ledger lets you compare a technical analyst, valuation analyst, portfolio
manager and single-stock committee against a learned baseline on matching dates.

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
- **Context management** — prune long outputs, summarize earlier turns and keep assistant tool requests together with their results. Record summary usage and flag estimates.
- **Evidence checks** — flag unsupported numeric claims, retry incomplete research within budget and withhold unverified committee verdicts.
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

tradeit              # interactive CLI
# or
tradeit serve        # FastAPI server on :8000
```

## Agent execution and evaluation

[Inspector with synthetic quotes](docs/agent-inspector.png) · [Offline regression checks](docs/agent-checks.png)

In Assistant, try **Compare TCS and Infosys**, expand **Execution** under the
reply, then ask **Recall our earlier Infosys research** in the same chat.

- The shared loop uses rule-based plans for recognized quotes, comparisons,
  fundamentals, news and historical simulations. Direct questions avoid an
  extra planning call. Scoped committee workers retain their assigned roles.
- Independent reads can run together. Identical reads share results, writes
  invalidate cached reads and stateful tools run serially. Cancellation stops
  new dispatch. An already running external request or tool can still finish.
- The verifier asks for missing evidence or corrected numbers up to twice
  within the iteration limit. Unsupported figures stay marked. A numeric
  match alone cannot establish factual correctness.
- Each model run stores its outcome in `state.json`, a tool timeline and plan
  in `execution.json`, and supporting numeric paths in `grounding_report.json`.
  Outcomes include `success`, `partial`, `failed`, `fallback`, `cancelled`,
  `timeout` and `budget_exhausted`. The Assistant can also handle a confirmation
  locally. Tool calls from a failed turn that attempted writes are never
  automatically rerun through the offline handler.
- Assistant retrieves up to three relevant older exchanges from the same
  SQLite thread alongside six recent messages. Historical excerpts may be
  sent to the configured model as context. Only current tool artifacts support
  live claims. Delete the thread to remove its chat memory. The CLI stores
  successful exchanges separately in `data/vibe.db` and supports `/forget`.
  Clearing chat memory leaves saved run files intact.

**Analyst Lab → Agent execution** summarizes the latest 100 saved Assistant
turns with execution reports. Completion is the share of all turns with a
successful model result. Local and fallback turns are counted separately.
Recovery measures success among runs with retries, invalid arguments or tool
errors. Numeric coverage counts supported numbers across replies. An absent
denominator displays a dash. Model-reported token counts take precedence,
with estimates when usage is unavailable.

**Run agent checks** uses scripted model responses and fixed prices in a
temporary directory. The cases test tool choice, arguments, recovery,
partial outcomes and confirmation detection. They measure the engine's
handling of known inputs. Live model quality needs a separate evaluation.
Run `pytest -q tests/test_execution_engine.py` for the regression suite.

## Portfolio What-if

Choose **Portfolio What-if** in [Assistant](http://127.0.0.1:8000/?view=assistant)
or **Ask a what-if** beside Open Positions in the Ledger. You can also ask
these questions in regular chat.

- “What if all my holdings fall 10%?”
- “What if my largest holding drops 15%?”
- “What if TCS falls 5% and INFY rises 3%?”
- “What if I buy 10 shares of RELIANCE?”
- “What if I sell 5 TCS?”

![Illustrative scenario on a two-stock paper portfolio](docs/portfolio-what-if.png)

Each question starts from the paper account and records a dated comparison in
the conversation. The preview reads cash and holdings through a read-only
SQLite connection. It never submits an order or updates peak NAV. Quotes
can be cached. If a held stock has no quote, the card flags its average
purchase price as the reference. A new purchase requires a quote.

A market-wide move applies the same percentage to every holding and leaves
cash unchanged. A hypothetical trade uses whole shares at the reference price
and estimates fees and slippage. It checks available cash and shares, but
doesn't evaluate all execution risk limits. Scenarios are independent.

## Natural Language Strategy Lab

Open [Assistant](http://127.0.0.1:8000/?view=assistant) and select **Strategy Lab**
in the message box. Try this conversation, checking the rule card at each step.

1. “Buy when RSI(14) falls below 30. Sell above 65. Use a 2% stop and 6% target.”
2. “Backtest it on RELIANCE.NS for 1 year.”
3. “Change the stop to 3%.”
4. “Backtest it.”

![Strategy Lab showing illustrative results on synthetic test prices](docs/strategy-lab.png)

The local parser supports one entry family at a time (RSI thresholds, two
simple moving averages or a prior-high breakout), optional volume filters
and percentage stops and targets. Review all conditions including defaults
before testing. The default stop is 2%. Type “remove the stop” to disable it.
Choose **New draft** to switch families or toggle **Strategy Lab** off to
return to general chat.

The shared simulator uses daily closing prices for signals and fills, long-only
delivery, automatic sizing and simulated costs. Buy-and-hold is a gross price
return. The comparison in percentage points requires matching prices, stock,
capital and period. The transcript retains test results and revisions.
**Save to Backtest** registers the reviewed strategy. Tests place no orders.

## Market Time Machine

Open [Research Lab → Time Machine](http://127.0.0.1:8000/?view=research&deck=replay)
to trade one NSE or BSE stock over 20, 60 or 120 sessions with ₹10 lakh in a
separate virtual account. The first visit uses cached RELIANCE.NS prices from
2 June 2025 if available, otherwise a labelled synthetic demo. Choose **New replay**
to pick a stock and date. This browser remembers your latest session.

![Market Time Machine showing historical prices and three competing accounts](docs/market-time-machine.png)

Record a decision after the close. Buy and sell orders attempt to fill at the
next open, including simulated costs. Playback holds your position. Compare
your returns and drawdown against buy-and-hold and a logistic regression
trader that retrains on revealed prices. Restart to try the same period again.

The replay analyst uses price history only. Historical bars may include later
adjustments, and the simulator uses the app's current fee schedule. Open
positions are valued at the final close.

## Analyst Lab

![Analyst Lab with illustrative seven-session results](docs/analyst-lab.png)

Open [the dashboard](http://127.0.0.1:8000/?view=research&deck=evaluation)
after starting the server. **Illustrative data** uses a fixed seed for synthetic
prices, predictions, confidence and usage. It uses the same scoring code as
**Recorded calls** and never inserts sample rows into the ledger.

- Terminal and single-ticker Indian Swarm calls, including committees invoked
  through the Assistant, are recorded going forward. Free-form chat and older
  reports are excluded. Quantitative fallbacks have their own model labels.
- The first call for each IST date, ticker, analyst and model counts. Repeats
  still contribute to usage, elapsed time and numeric claim coverage.
- Opening Recorded calls checks outstanding results, throttled for five minutes
  in the page. **Update prices** checks all three horizons immediately. This
  sends ticker and date queries to Yahoo Finance. There is no background job.
- The score uses adjusted prices from the next NIFTY 50 session open through
  session 1, 7 or 30 close. Same-day closing data becomes eligible at 17:00 IST.
  Missing sessions defer scoring. Settled results stay fixed. HOLD abstains
  and flat moves miss. SELL reverses the stock move. Excess subtracts the
  long index move. Overlapping gross observations exclude costs and sizing.
- For each horizon, a NumPy logistic regression uses trailing 1, 5 and
  20-session log returns. It standardizes on training observations and uses
  up to 320 pre-call bars, with at least 40 fully realized labels. The UI
  compares matching calls only. Retrospective adjusted histories can be revised.
- PM calibration groups reported confidence in 20-point bands. Sample counts
  matter, especially for overlapping calls. The cost calculator applies a
  user-supplied blended rate to available token counts, some estimated.
- The local database is `data/evaluation.sqlite3`. Reset Data clears it.
  Terminal shows feed origin, retrieval time, last bar, alternate listings
  and stale or missing input warnings.

### Reproducible checks

Run `pytest -q tests/test_analyst_lab.py` or use **Run evidence checks** in the
dashboard for the verifier cases. The offline verifier classified 8/8 fixed
reports correctly (four supported and four unsupported), taking 2.66 ms in
one local run with ₹0 model charges. The button measures latency again on
your machine. This tests numeric matching only.

For a scoring sanity check, the seeded seven-session illustration gives 14/22
correct technical calls versus 8/22 for logistic regression on the same rows.
These are synthetic results. Real accuracy, latency, evidence coverage and
estimated costs appear separately as recorded calls accumulate.

## Permission-controlled research

Open Swarm and select Auto. Try “Backtest momentum on RELIANCE.NS” for
quant research or “Review drawdown risk for INFY.NS” for public risk analysis.
Auto checks strategy keywords first, then risk keywords. Other questions go to
the bull and bear committee. You can also choose the committee directly.

- Each worker gets the intersection of its requested tools and the server's
  role permissions. Research cannot place orders, execute arbitrary code or
  browse arbitrary files. The final reviewer receives reports without tools.
- Only an explicit Risk Audit with the sharing box checked grants the portfolio
  auditor recent paper ledger access. The committee and configured model provider
  can see this evidence. Run files may retain it. Keep the API local to trusted
  users. The grant controls agents and does not authenticate HTTP callers.
- Inspect the run plan, analyst reviews and grounding report for numeric evidence
  paths. Unsupported final figures lead to HOLD. Matching numbers does not
  establish that a conclusion is correct. The mock gateway is for offline checks.
- Backtests record the input bar hash, engine version and buy-and-hold comparison.
  Replaying the same bars and parameters avoids changes from fresh quotes.

Run `pytest -q tests/test_research_evaluation.py` for offline permission, evidence,
paper accounting and replay scenarios.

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
