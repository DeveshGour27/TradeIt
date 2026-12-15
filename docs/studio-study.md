# TradeIt Studio · Evaluation and project defence

## Research question

Does a moving-average rule tuned on expanding historical windows outperform
a prespecified rule, logistic regression and passive exposure on the next
unseen block after simulated costs?

## Reproduction

Run `python -m scripts.studio_benchmark` from the checkout. The
[reference JSON](studio-results.json) records the Python and NumPy versions,
price input SHA-256, grid, split dates, scores and five wall-clock timings.
The reference used only base dependencies. The median runtime was 56.87 ms
for the in-process grid on this machine. It excludes network and UI time.

The simulation uses 504 generated weekdays. A common factor and a stable
ticker seed create correlated paths. The first 252 rows form the initial
training set. Each of three successive 84-row blocks is reserved for testing.
After a block finishes, its observations become available for subsequent
training. Each search scores 4 fast windows × 4 slow windows × 2 stops ×
2 targets. The best training net return wins, with input order breaking ties.
The signal is long when the fast average exceeds the slow average.

Logistic regression uses 1, 5 and 20-session log changes standardized using
training observations only. It predicts the sign of the next open-to-close
move. A positive prediction permits holding until the following execution
decision. The exposure can include overnight returns. Intercept plus individual
contributions equals the last prediction's log odds. Optional forest and
XGBoost classifiers use the same rows and features. TreeSHAP reports the
XGBoost raw-margin contributions for the last decision.

Each method starts with ₹100,000. Signals use completed closes. Execution uses
the next open with whole units, long-only exposure, delivery fees and slippage.
The close triggers a stop or target for the next open. Gaps can therefore
exceed a threshold. Each test fold ends with liquidation and the next begins
with the remaining cash. The passive baseline pays for three round trips.
The random strategy uses a seeded binary exposure sequence.

## Reference results

| Method | Net return | Maximum drawdown | Sharpe | Completed trades | Simulated costs |
| --- | ---: | ---: | ---: | ---: | ---: |
| Tuned SMA | 24.27% | 11.06% | 1.27 | 11 | ₹4,323.56 |
| Fixed SMA 10/30 | 21.61% | 9.22% | 1.18 | 8 | ₹2,969.14 |
| Passive | 60.77% | 10.67% | 2.20 | 3 | ₹1,284.15 |
| Random | 23.29% | 7.94% | 1.39 | 58 | ₹21,931.86 |
| Logistic regression | 53.91% | 11.94% | 2.02 | 6 | ₹2,244.91 |

The selected SMA beat the fixed rule by 2.66 percentage points and had a
larger drawdown. The passive method finished first. Model selection, one
path and three folds limit generalization. The overfit warning is a heuristic
that triggers after two profitable training selections with nonpositive tests.
A quiet warning does not establish robustness.

## Independent checks and limits

- `tests/test_studio.py` changes the last 40 closes and checks that earlier
  decisions and training rankings remain identical. A flat-price fixture
  verifies that charges reduce wealth. Other tests cover duplicate and invalid
  bars, benchmark alignment, synthetic endpoints and account boundaries.
- The portfolio curve revalues today's quantities and constant cash on up to
  252 common closing dates. It requires 21 observations. This is a hypothetical
  exposure study. A historical account statement would require replaying
  fills and cash flows. The residual realized result includes account costs.
- Volatility and Sharpe use daily population deviation, a zero risk-free rate
  and 252 sessions. Sortino uses downside root mean square. Beta divides
  covariance with the benchmark by benchmark variance. Historical one-day
  VaR reports the nonnegative loss at the fifth percentile of daily returns.
  Undefined ratios display a dash. Correlations use aligned daily returns.
- Data quality checks can identify malformed rows, missing weekdays and stale
  snapshots. Holidays and data already removed upstream limit interpretation.
- The local Analyst Lab uses recorded, time-stamped calls and matched
  subsequent prices. It measures direction and calibration. A fair comparison
  with the grid would require prospective calls on identical decision dates
  with identical fills, costs and abstention rules. This experiment makes
  no claim that an LLM beat any baseline.

## System architecture

```mermaid
flowchart LR
    Browser[Studio browser] --> API[FastAPI Studio]
    API --> Source[Yahoo or deterministic demo]
    API --> Research[Risk and signal calculations]
    API --> Profiles[(SQLite or PostgreSQL profiles)]
    API --> Ledger[(Per-account SQLite ledger)]
    API -->|optional| Redis[(Redis)]
    Redis --> Worker[Celery grid worker]
    Monitor[Prometheus] --> API
    Grafana --> Monitor
    Local[Local workstation only] --> Tools[Agent tools and Analyst Lab]
    Local --> API
```

```mermaid
erDiagram
    STUDIO_ACCOUNTS ||--o{ STUDIO_SESSIONS : owns
    STUDIO_ACCOUNTS ||--|| PAPER_ACCOUNT : "separate file per ID"
    PAPER_ACCOUNT ||--o{ POSITIONS : holds
    PAPER_ACCOUNT ||--o{ TRADES : records
    PAPER_ACCOUNT ||--o{ AUDIT : logs
    STUDIO_ACCOUNTS {
        text id PK
        text username UK
        text salt
        text digest
        text prefs
    }
    STUDIO_SESSIONS {
        text token PK
        text owner FK
        bigint expires
    }
```

## Three-minute presentation

1. **0–30 seconds** · Open Synthetic demo, switch theme and compare three
   equities. Show a watchlist filter and the data source.
2. **30–70 seconds** · Show analyst disagreement, the rule weights, a claim's
   supporting field and the distinction between confidence and accuracy.
3. **70–105 seconds** · Apply a −15% portfolio shock. Explain why the cash
   reserve stays unchanged and why current holdings are a hypothetical curve.
4. **105–155 seconds** · Show the heatmap and walk-forward folds. Explain
   how tomorrow's prices are kept out of today's decision. Discuss the losing
   fold and the passive baseline.
5. **155–180 seconds** · Show data quality and print the report. Explain
   account isolation and what the browser and API tests cover.

## CV wording

Use only claims you can reproduce and defend. Credit the upstream architecture
and distinguish your own contributions.

- Built a FastAPI research studio with analyst evidence tracing, risk
  analytics, personalized paper portfolios and WebSocket quote updates.
- Evaluated 64 candidate configurations per fold in a three-stage walk-forward
  simulation with transaction costs and five baseline-install methods.
- Added temporal integrity and account-isolation tests and configured CI
  for desktop and mobile browser checks.
