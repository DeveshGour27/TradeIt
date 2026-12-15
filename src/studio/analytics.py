"""Daily, close-based research. All result percentages use percentage points."""

from __future__ import annotations

import hashlib
import math
from datetime import date
from itertools import product

import numpy as np
from pydantic import BaseModel, Field, model_validator

from src.trading.indian_fees import compute_fees


def demo_bars(symbol: str) -> list[dict]:
    """Shared market factor plus a stable per-symbol component. Never enters the cache."""
    n = 504
    market = np.random.default_rng(31).normal(0.00045, 0.009, n)
    seed = int(hashlib.sha256(symbol.encode()).hexdigest()[:8], 16)
    rng = np.random.default_rng(seed)
    moves = market if symbol == "^NSEI" else market + rng.normal(0, 0.013, n)
    close = (100 + seed % 1600) * np.exp(np.cumsum(moves))
    days = np.busday_offset("2024-01-01", np.arange(n), roll="forward")
    rows = []
    for i, px in enumerate(close):
        op = close[max(0, i - 1)] * (1 + rng.normal(0, 0.003))
        rows.append(
            dict(
                date=str(days[i]),
                open=round(float(op), 2),
                close=round(float(px), 2),
                high=round(float(max(px, op) * 1.004), 2),
                low=round(float(min(px, op) * 0.996), 2),
                volume=int(rng.integers(100000, 4000000)),
            )
        )
    return rows


def audit(bars):
    seen: set[str] = set()
    invalid = duplicates = missing_volume = unordered = 0
    prev = ""
    clean = []
    for b in bars:
        try:
            day = date.fromisoformat(b["date"]).isoformat()
            o, h, low, c = (float(b[k]) for k in ("open", "high", "low", "close"))
            if not (0 < low <= min(o, c) <= max(o, c) <= h < math.inf):
                raise ValueError
        except (TypeError, ValueError, KeyError):
            invalid += 1
            continue
        if day in seen:
            duplicates += 1
            continue
        unordered += int(day < prev)
        prev = day
        seen.add(day)
        missing_volume += int(not b.get("volume"))
        clean.append(dict(b, date=day, open=o, high=h, low=low, close=c))
    clean.sort(key=lambda b: b["date"])
    gaps = 0
    if clean:
        gaps = int(np.busday_count(clean[0]["date"], clean[-1]["date"])) - sum(
            int(np.is_busday(b["date"])) for b in clean[:-1]
        )
    return clean, dict(
        valid=len(clean),
        invalid=invalid,
        duplicates=duplicates,
        unordered=unordered,
        missing_volume=missing_volume,
        weekday_gaps=gaps,
    )


def divide(a, b):
    return round(float(a / b), 4) if abs(b) > 1e-12 else None


def statistics(curve):
    nav = np.asarray(curve, dtype=float)
    changes = np.diff(nav) / nav[:-1]
    downside = np.sqrt(np.mean(np.minimum(changes, 0) ** 2))
    dd = nav / np.maximum.accumulate(nav) - 1
    return dict(
        total=round(float(100 * (nav[-1] / nav[0] - 1)), 3),
        drawdown=round(float(-100 * dd.min()), 3),
        sharpe=divide(changes.mean() * np.sqrt(252), changes.std()),
        sortino=divide(changes.mean() * np.sqrt(252), downside),
        volatility=round(float(100 * changes.std() * np.sqrt(252)), 3),
        var95=round(max(0.0, float(-100 * np.quantile(changes, 0.05))), 3),
    )


def portfolio_risk(cash, positions, history, sectors, capital=None):
    """Revalue today's quantities across intersecting sessions, including constant cash."""
    names = list(dict.fromkeys(p["symbol"] for p in positions))
    if not names:
        return dict(empty=True, cash=cash)
    symbols = names + ["^NSEI"]
    series = {s: {b["date"]: b["close"] for b in history[s]} for s in symbols}
    days = sorted(set.intersection(*(set(d) for d in series.values())))[-252:]
    if len(days) < 21:
        raise ValueError("At least 21 common daily closes including NIFTY 50 are required.")
    px = np.array([[series[s][day] for s in symbols] for day in days], dtype=float)
    units = np.array([sum(p["qty"] for p in positions if p["symbol"] == s) for s in names])
    nav = cash + px[:, :-1] @ units
    returns = np.diff(px, axis=0) / px[:-1]
    r = np.diff(nav) / nav[:-1]
    index = returns[:, -1]
    stats = statistics(nav)
    stats["beta"] = divide(np.mean((r - r.mean()) * (index - index.mean())), index.var())
    stats["benchmark"] = statistics(px[:, -1])["total"]
    summary = []
    weights: dict[str, float] = {}
    for s, value in zip(names, px[-1, :-1] * units):
        cost = sum(p["qty"] * p["avg_price"] for p in positions if p["symbol"] == s)
        sector = sectors.get(s) or "Unknown"
        weight = round(float(100 * value / nav[-1]), 2)
        weights[sector] = round(weights.get(sector, 0) + weight, 2)
        summary.append(
            dict(
                symbol=s, sector=sector, weight=weight, value=round(float(value), 2), pnl=round(float(value - cost), 2)
            )
        )
    unrealized = round(sum(p["pnl"] for p in summary), 2)
    with np.errstate(invalid="ignore", divide="ignore"):
        correlations = np.corrcoef(returns.T)
    return dict(
        stats=stats,
        days=days,
        nav=nav.round(2).tolist(),
        cash=cash,
        sectors=weights,
        benchmark=(px[:, -1] * nav[0] / px[0, -1]).round(2).tolist(),
        unrealized=unrealized,
        realized=round(float(nav[-1] - capital - unrealized), 2) if capital else None,
        holdings=summary,
        symbols=symbols,
        correlations=[[round(float(c), 2) if np.isfinite(c) else None for c in row] for row in correlations],
    )


class Grid(BaseModel):
    fast: list[int] = Field(default=[5, 10, 15, 20], min_length=1, max_length=6)
    slow: list[int] = Field(default=[25, 35, 45, 55], min_length=1, max_length=6)
    stops: list[int] = Field(default=[3, 6], min_length=1, max_length=4)
    targets: list[int] = Field(default=[8, 12], min_length=1, max_length=4)
    capital: int = Field(default=100000, ge=1000, le=100000000)

    @model_validator(mode="after")
    def validate_grid(self):
        for arr, lo, hi in [(self.fast, 2, 60), (self.slow, 3, 100), (self.stops, 1, 50), (self.targets, 1, 100)]:
            if len(set(arr)) != len(arr) or not all(lo <= v <= hi for v in arr):
                raise ValueError(f"Use distinct integers between {lo} and {hi}.")
        if not self.params() or len(self.params()) > 160:
            raise ValueError("Choose 1–160 combinations with fast below slow.")
        return self

    def params(self):
        return [(a, b, c, d) for a, b, c, d in product(self.fast, self.slow, self.stops, self.targets) if a < b]


def simulate(rows, signals, start, end, capital, stop=100, target=math.inf):
    """signals[i-1] uses the previous close. Enter/exit at open, liquidate at final close."""
    cash, qty, entry, cost, wins, trades, paid = float(capital), 0, 0.0, 0.0, 0, 0, 0.0
    wealth = [cash]
    for i in range(start, end):
        prev, op, close = rows[i - 1]["close"], rows[i]["open"], rows[i]["close"]
        held = bool(qty)
        if not qty and signals[i - 1]:
            qty = max(0, int(cash / op))
            while qty:
                charge = compute_fees(qty, op, "BUY").total
                cost = qty * op + charge
                if cost <= cash:
                    paid += charge
                    cash -= cost
                    entry = op
                    break
                qty = min(qty - 1, max(0, int((cash - charge) / op)))
        change = 100 * (prev / entry - 1) if entry else 0
        exit_open = not signals[i - 1] or (held and (change <= -stop or change >= target))
        if qty and (exit_open or i == end - 1):
            price = op if exit_open else close
            charge = compute_fees(qty, price, "SELL").total
            paid += charge
            proceeds = qty * price - charge
            wins += int(proceeds > cost)
            trades += 1
            cash += proceeds
            qty, entry = 0, 0.0
        equity = cash + qty * close
        if equity <= 0:
            raise ValueError("Costs exhausted the simulated capital. Increase the starting balance.")
        wealth.append(equity)
    return dict(
        **statistics(wealth), trades=trades, wins=wins, fees=round(paid, 2), curve=[round(float(v), 2) for v in wealth]
    )


def logistic(x, y, test):
    mean, scale = x.mean(axis=0), np.maximum(x.std(axis=0), 1e-6)
    design = np.column_stack([np.ones(len(x)), (x - mean) / scale])
    w = np.zeros(design.shape[1])
    for _ in range(100):
        p = 1 / (1 + np.exp(-np.clip(design @ w, -30, 30)))
        w -= 0.2 * (design.T @ (p - y) / len(y) + 0.01 * w)
    contributions = ((test - mean) / scale) * w[1:]
    return contributions.sum(axis=1) + w[0] >= 0, dict(intercept=float(w[0]), terms=contributions[-1].tolist())


def optimize(rows, grid: Grid):
    """Three expanding training windows with disjoint, previously unseen test blocks."""
    rows = rows[-504:]
    n = len(rows)
    start = max(30, max(grid.slow))
    if n < max(120, 2 * (start + 30)):
        raise ValueError("Too little daily history. Try a shorter slow average or another symbol.")
    close = np.array([b["close"] for b in rows])
    sums = np.r_[0.0, np.cumsum(close)]
    ma = {k: (sums[k:] - sums[:-k]) / k for k in set(grid.fast + grid.slow)}
    signals = {(a, b): np.r_[np.zeros(b - 1, dtype=bool), ma[a][b - a :] > ma[b]] for a, b, _, _ in grid.params()}
    x = np.column_stack([np.log(close / np.roll(close, k)) for k in (1, 5, 20)])
    y = np.r_[close[1:] > np.array([b["open"] for b in rows[1:]]), False]
    edges = np.linspace(n // 2, n, 4, dtype=int)
    folds, warnings = [], []
    ranking: list[dict] = []
    paths: dict[str, list] = {}
    totals: dict[str, dict] = {}
    models = {}
    shap_values = None
    try:
        from sklearn.ensemble import RandomForestClassifier

        models["Random forest"] = RandomForestClassifier(n_estimators=64, max_depth=4, random_state=7, n_jobs=1)
    except ImportError:
        warnings.append("Random forest unavailable. Install the ML extra.")
    try:
        from xgboost import XGBClassifier

        models["XGBoost"] = XGBClassifier(n_estimators=40, max_depth=3, random_state=7, n_jobs=1)
    except ImportError:
        warnings.append("XGBoost unavailable. Install the ML extra.")
    for left, right in zip(edges, edges[1:]):
        ranking = []
        for a, b, c, d in grid.params():
            run = simulate(rows, signals[a, b], start, left, grid.capital, c, d)
            ranking.append(dict(fast=a, slow=b, stop=c, target=d, train=run["total"], trades=run["trades"]))
        ranking.sort(key=lambda v: v["train"], reverse=True)
        best = ranking[0]
        a, b = best["fast"], best["slow"]
        train, test = slice(20, left - 1), slice(left - 1, right - 1)
        pred, explanation = logistic(x[train], y[train], x[test])
        methods = {
            "Optimized SMA": signals[a, b],
            "Fixed SMA 10/30": np.r_[
                np.zeros(29, dtype=bool), (sums[10:] - sums[:-10])[20:] / 10 > (sums[30:] - sums[:-30]) / 30
            ],
            "Buy and hold": np.ones(n, dtype=bool),
            "Random": np.random.default_rng(71).random(n) > 0.5,
            "Logistic regression": np.r_[np.zeros(left - 1, dtype=bool), pred],
        }
        for name, model in models.items():
            if len(np.unique(y[train])) < 2:
                methods[name] = np.full(n, y[20])
            else:
                model.fit(x[train], y[train])
                if name == "XGBoost" and right == n:
                    from xgboost import DMatrix

                    shap_values = model.get_booster().predict(DMatrix(x[test][-1:]), pred_contribs=True)[0].tolist()
                methods[name] = np.r_[np.zeros(left - 1, dtype=bool), model.predict(x[test])]
        for name, flags in methods.items():
            path = paths.setdefault(name, [grid.capital])
            args = (best["stop"], best["target"]) if name == "Optimized SMA" else ()
            result = simulate(rows, flags, left, right, path[-1], *args)
            path.extend(result["curve"][1:])
            counts = totals.setdefault(name, dict(wins=0, trades=0, fees=0.0))
            for k in counts:
                counts[k] += result[k]
            if name == "Optimized SMA":
                folds.append(
                    dict(
                        **best,
                        first=rows[left]["date"],
                        last=rows[right - 1]["date"],
                        test=result["total"],
                        test_trades=result["trades"],
                    )
                )
    for counts in totals.values():
        counts["fees"] = round(counts["fees"], 2)
    scores = [dict(name=k, **statistics(path), **totals[k]) for k, path in paths.items()]
    return dict(
        folds=folds,
        ranking=ranking,
        scores=scores,
        paths=paths,
        warnings=warnings,
        terms=explanation,
        shap=shap_values,
        dates=[b["date"] for b in rows[edges[0] - 1 :]],
        overfit=bool(sum(f["train"] > 0 and f["test"] <= 0 for f in folds) >= 2),
    )
