# Existing tests and evaluation

**VERIFIED** — There are 80 test functions across ten tracked pytest modules at this commit (source count). CI targets Ubuntu and Python 3.14, installs the dev extra, empties the three provider keys and runs pytest, Ruff and mypy on pushes/PRs to main/master. Packaging declares Python ≥3.11, Ruff targets 3.11, and mypy ignores missing imports. No CI history was fetched. See `.github/workflows/ci.yml:3–39`, `pyproject.toml:6–28,38–51`.

| Test module under `tests/` | Test level, fixtures and intended assertions |
|---|---|
| `test_indian_fees.py:8`, `test_ticker.py:8` | Unit examples for fee components, caps, products, aliases, indices and delisting. |
| `test_paper_trade.py:12,58,161` | Temporary SQLite DB, fills/sells, controls, valuation, fees, sector and position limits. Sector lookup can reach yfinance on paths without a fake. |
| `test_gateway.py:9,23,59` | Provider choice fixtures and fake client exceptions for 429/413. Dotenv test checks names only if a local file exists. |
| `test_agent_loop.py:13,91,129,180` | Mock/call-producing gateways, counting/echo tools. Exercises bounded synthesis, catalog exposure, usage, duplicate limits, cancellation flag and next-turn reset. Some tests use a real market tool under a fake gateway. |
| `test_grounding.py:11,30,68` | Temporary artifacts and reports test comparison behavior, missing data, Indian number formatting and date filtering. |
| `test_tools_and_swarm.py:16,70,172,226,268,311` | Child-process code execution, arrays and non-finite values, fake market data, checkpoint files, mock synthesis, cancellation and sequential evidence handoff. |
| `test_ui_api.py:12,28,103,210,408,459` | FastAPI TestClient, HTML/static assertions and endpoint integration including market/fees, reset, backtest, ledger, live signal. Some cases assume available bars. |
| `test_strategy_builder.py:10,129,203,210` | Multi-turn API tests, temporary registries/databases, persistence, AST checks and Keltner/RSI parsing regression. |
| `test_assistant.py:96,186,282,306,418` | Thread lifecycle and UI strings, explicit confirmations, fake gateway/catalog, market overview and backtest actions. |

**Evaluation assets** — Tests embed synthetic prices/series and responses or generate temporary artifacts. No tracked benchmark corpus, gold investment decisions, fixed historical experiment split, agent-evaluation runner, browser automation suite, calibrated signal-confidence results, profitability baseline or model/latency/cost experiment series identified. TestClient exercises HTTP and static strings. Live market-dependent assertions mean the CI label “offline” does not guarantee the complete suite can run without seeded prices or network. See `tests/test_ui_api.py:12–55`, `tests/test_tools_and_swarm.py:16–36,70`, `.github/workflows/ci.yml:13–16,32–33`.

### What the application measures

- **Execution:** per-turn iterations, model and usage, named tool events, requested prompt/catalog, manifest hash, state, worker reports/checkpoints and UI run history. Coverage differs between run kinds, mock usage is fabricated, and the manifest contains no dependency versions. See `src/core/state.py:21–40`, `src/agent/loop.py:308–320,417–432`, `src/swarm/worker.py:160–173`.
- **Backtest and ledger:** simulation code calculates net equity, drawdown, trade counts, fee drag and other metrics from the chosen price series. Ledger stores individual fills and fee JSON. These are outcomes from a simulation, with no built-in independent validation of forecast quality. See `src/workstation/backtest_builder.py:226–310`, `src/trading/paper_engine.py:220–260`.
- **Grounding:** filters date/indicator labels, compares numeric tokens with scalars in metrics/audit and fee sums using tolerances, returns matched/total and mismatches. Matching **at least half** of the extracted values suffices. No-numeric-text returns verified. Live-signal evidence includes some PM-generated numbers. See `src/core/grounding.py:36–69,235–313`, `src/swarm/live_signal.py:511–540`.

### Discovery execution record

**VERIFIED, limited scope** — A clean temporary export of HEAD used the existing virtual environment, disabled dotenv, cleared provider keys, and set one OpenBLAS thread. Execution was separate from the user's data and runs. Pytest reported **35 passed, 1 deselected, 6 warnings** in 1.08s in the completed subset. Warnings announced the no-key fallback. Selection:

- All tests in `test_indian_fees.py`, `test_ticker.py`, `test_grounding.py`, and `test_agent_loop.py` except `test_final_iteration_forced_synthesis`, which instantiates a real market adapter.
- `test_gateway.py::test_pick_provider_token_ceilings` and three cases in `test_tools_and_swarm.py`: `test_backtest_sandbox_writes_metrics_json`, `test_sqlite_store_and_context_compaction` and `test_market_data_respects_period_and_cache_keys`.
- An earlier wider selection emitted 36 progress dots and stopped reporting progress on the final TestClient selection. It was interrupted. No pass/fail result is assigned to the HTTP test from that invocation. Cause **UNKNOWN**.
- Direct service checks on temporary state exercised static index resolution, one two-share buy (stub sector lookup) with positions and audit row, no-key three-role bull/bear synthesis, and a synthetic no-key live signal with three returned roles. These checks establish local behavior and output shape.
- A direct assistant request for “List available strategies” produced and persisted two messages, but the answer contained only the catalog heading. Repeating it confirmed the response. The formatter iterates over `strategies` while the scoped tool returns `all_strategies`, `builtin_strategies` and `custom_strategies`. See `src/chatbot/agent.py:67–77` and `src/chatbot/tools.py:240–246`.

No full-suite, CI, browser, live-provider, exchange-data, regulatory, profitability or production-performance result is claimed.
