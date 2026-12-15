"""Forward scores for Indian equity calls. No orders, prompts or portfolio snapshots."""
from __future__ import annotations

import json
import logging
import re
import sqlite3
from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import yfinance as yf

from src.trading.ticker import normalize

IST = ZoneInfo("Asia/Kolkata")
DB = Path("data/evaluation.sqlite3")
HORIZONS = (1, 7, 30)
INDEX = "^NSEI"


@contextmanager
def database():
    DB.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(DB)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS runs (id INTEGER PRIMARY KEY AUTOINCREMENT, payload TEXT)")
        db.execute("""CREATE TABLE IF NOT EXISTS outcomes (
            symbol TEXT, day TEXT, horizon INTEGER, payload TEXT, PRIMARY KEY(symbol, day, horizon))""")
        yield db


def clear():
    if DB.exists():
        with database() as db:
            db.execute("DELETE FROM runs")
            db.execute("DELETE FROM outcomes")


def record(symbol, timestamp, agents, grounding, elapsed, tokens, source, as_of=None, confidence=None):
    """Log every completed run. Keep analytics failures separate from the signal path."""
    if not re.fullmatch(r"[A-Z0-9&-]+(?:\.NS|\.BO)?", symbol.strip().upper()):
        return "Only single Indian equity tickers are tracked."
    try:
        symbol = normalize(symbol)
        if not symbol.endswith((".NS", ".BO")):
            return "Only Indian equities are tracked."
        calls = [dict(analyst=a["label"], model=a["model"], call=a["stance"],
                      confidence=confidence if a["role"] == "pm_signal" else None)
                 for a in agents if a.get("stance") in ("buy", "sell", "hold")]
        if not calls:
            return "No signal to record."
        run = dict(symbol=symbol, day=datetime.fromtimestamp(timestamp, IST).date().isoformat(),
                   issued=timestamp, calls=calls, matched=grounding.get("matched", 0),
                   total=grounding.get("total", 0), seconds=round(elapsed, 3),
                   tokens=tokens, source=source, as_of=as_of)
        with database() as db:
            db.execute("INSERT INTO runs(payload) VALUES (?)", (json.dumps(run),))
        return "Recorded in Analyst Lab."
    except (sqlite3.Error, OSError, ValueError, KeyError, TypeError):
        logging.exception("Unable to record evaluation")
        return "Evaluation unavailable. This run was not saved."


def baseline(history, horizon):
    """Fit logistic regression using only completed pre-issue sessions and labels."""
    if len(history) < 20 + 40 + horizon:
        return None
    prices = np.array(history[-320:], dtype=float)
    closes = prices[:, 1]
    log_price = np.log(closes)
    features = np.column_stack([log_price[20:] - log_price[20-k:len(closes)-k] for k in (1, 5, 20)])
    x = features[:-horizon]
    y = (closes[20+horizon:] > prices[21:len(prices)-horizon+1, 0]).astype(float)
    scaled = (features - x.mean(axis=0)) / np.maximum(x.std(axis=0), 1e-6)
    design = np.column_stack((np.ones(len(features)), scaled))
    train = design[:-horizon]
    weights = np.zeros(4)
    for _ in range(80):
        p = 1 / (1 + np.exp(-np.clip(train @ weights, -30, 30)))
        weights -= 0.25 * (train.T @ (p-y) / len(y) + 0.01 * weights)
    return "buy" if design[-1] @ weights >= 0 else "sell"


def evaluate(day, horizon, stock, index):
    """Use the next index session open and horizon-th close. Never skip missing stock bars."""
    sessions = sorted(d for d in index if d > day)[:horizon]
    if len(sessions) < horizon:
        return None
    if any(day < d <= sessions[-1] and d not in index for d in stock):
        return {"error": "Missing index session"}
    if any(d not in stock for d in sessions):
        return {"error": "Missing equity session"}
    first, last = sessions[0], sessions[-1]
    prior = sorted(d for d in index if d < day)[-320:]
    history = [stock[d] for d in prior] if all(d in stock for d in prior) else []
    return dict(entry=first, exit=last, open=stock[first][0], close=stock[last][1],
                move=100 * (stock[last][1] / stock[first][0] - 1),
                nifty=100 * (index[last][1] / index[first][0] - 1),
                ml=baseline(history, horizon))


def history(symbol, start, end):
    frame = yf.Ticker(symbol).history(start=start, end=end, interval="1d", auto_adjust=True, timeout=8)
    bars = {}
    for stamp, row in frame.iterrows():
        values = float(row["Open"]), float(row["Close"])
        if all(np.isfinite(v) and v > 0 for v in values):
            bars[stamp.date().isoformat()] = values
    if not bars:
        raise ValueError("No usable prices")
    return bars


def settle(pending):
    now = datetime.now(IST)
    # Allow for close publication. Yahoo's end date is exclusive.
    end = now.date() + timedelta(days=int(now.hour >= 17))
    due = sorted({(s, d) for s, d, h in pending if d < (end - timedelta(days=1)).isoformat()})
    if not due:
        return []
    start = date.fromisoformat(min(d for _, d in due)) - timedelta(days=500)
    try:
        index = history(INDEX, start, end)
    except Exception:
        return ["NIFTY 50 history unavailable. Existing scores preserved."]
    warnings = []
    if (end - date.fromisoformat(max(index))).days > 5:
        warnings.append(f"NIFTY 50 data may be stale. Last session {max(index)}.")
    for symbol in sorted({s for s, _ in due}):
        try:
            stock = history(symbol, start, end)
        except Exception:
            warnings.append(f"{symbol} history unavailable. Retry later.")
            continue
        with database() as db:
            for s, day in due:
                if s != symbol:
                    continue
                for h in HORIZONS:
                    if (s, day, h) not in pending:
                        continue
                    result = evaluate(day, h, stock, index)
                    if result and "error" in result:
                        warnings.append(f"{s} · {day} · {h}D — missing prices, score deferred.")
                    elif result:
                        result.update(updated=now.timestamp(), latest=max(stock))
                        db.execute("INSERT OR IGNORE INTO outcomes VALUES (?,?,?,?)",
                                   (s, day, h, json.dumps(result)))
    return warnings


def sample(horizon):
    """Synthetic paths independent of the local database, deterministic across requests."""
    rng = np.random.default_rng(87)
    days = [str(d) for d in np.busday_offset("2025-01-01", np.arange(210))]

    def path():
        prices = 100 * np.exp(np.cumsum(rng.normal(0.0004, 0.015, len(days)+1)))
        return dict(zip(days, zip(prices.tolist(), prices[1:].tolist())))

    index, stock = path(), path()
    runs, outcomes = [], {}
    for i in range(128, 202, 2):
        calls = []
        for name in ("Technical", "Valuation & Risk", "PM Signal", "Bull/Bear Committee"):
            calls.append(dict(analyst=name, model="illustrative", call=str(rng.choice(["buy", "sell", "hold"])),
                              confidence=int(rng.integers(45, 96)) if name == "PM Signal" else None))
        day = days[i]
        runs.append(dict(day=day, symbol="DEMO.NS", calls=calls, total=8, matched=int(rng.integers(5, 9)),
                         seconds=float(rng.uniform(1, 9)), tokens=int(rng.integers(700, 2400)),
                         source="Synthetic", as_of=day))
        result = evaluate(day, horizon, stock, index)
        if result:
            outcomes["DEMO.NS", day, horizon] = result
    return runs, outcomes


def dashboard(horizon, demo=False, refresh=False):
    warnings: list[str] = []
    if demo:
        runs, outcomes = sample(horizon)
    else:
        with database() as db:
            runs = [json.loads(r) for r, in db.execute("SELECT payload FROM runs ORDER BY id")]
            done = set(db.execute("SELECT symbol,day,horizon FROM outcomes"))
        if refresh:
            warnings = settle({(r["symbol"], r["day"], h) for r in runs for h in HORIZONS} - done)
        with database() as db:
            outcomes = {(s, d, h): json.loads(p) for s, d, h, p in db.execute(
                "SELECT * FROM outcomes WHERE horizon=?", (horizon,))}
    calls = {}
    for run in sorted(runs, key=lambda r: r.get("issued", 0)):
        s, d = run["symbol"], run["day"]
        for a in run["calls"]:
            key = (s, d, a["analyst"], a["model"])
            calls.setdefault(key, dict(**a, symbol=s, day=d, issued=run.get("issued"), source=run["source"], as_of=run["as_of"],
                                       outcome=outcomes.get((s, d, horizon))))
    rows = list(reversed(calls.values()))
    return dict(demo=demo, horizon=horizon, warnings=warnings, calls=rows, **summarize(rows),
                runs=len(runs), seconds=sum(r["seconds"] for r in runs),
                matched=sum(r["matched"] for r in runs), total=sum(r["total"] for r in runs),
                tokens=sum(r["tokens"] for r in runs))


def summarize(calls):
    """Compare the baseline on exactly the directional observations it could score."""
    groups: dict[tuple, list] = {}
    confidence: dict[int, list] = {}
    for call in calls:
        groups.setdefault((call["analyst"], call["model"]), []).append(call)
        out = call["outcome"]
        if not out or call["call"] == "hold":
            continue
        sign = 1 if call["call"] == "buy" else -1
        call["signed"] = sign * out["move"]
        call["hit"] = call["signed"] > 0
        if call["confidence"] is not None:
            confidence.setdefault(min(call["confidence"] // 20, 4), []).append(call)
        if out["ml"]:
            call["ml_hit"] = out["move"] * (1 if out["ml"] == "buy" else -1) > 0

    def mean(rows, key):
        return sum(r[key] for r in rows) / len(rows) if rows else None

    leaders = []
    for (analyst, model), rows in groups.items():
        scored = [r for r in rows if "hit" in r]
        matched = [r for r in scored if "ml_hit" in r]
        leaders.append(dict(
            analyst=analyst, model=model, count=len(rows), scored=len(scored),
            accuracy=mean(scored, "hit"), signed=mean(scored, "signed"),
            excess=mean([dict(delta=r["signed"] - r["outcome"]["nifty"]) for r in scored], "delta"),
            paired=len(matched), paired_accuracy=mean(matched, "hit"), ml_accuracy=mean(matched, "ml_hit"),
        ))
    leaders.sort(key=lambda r: -1 if r["accuracy"] is None else r["accuracy"], reverse=True)
    calibration = [dict(low=k*20, count=len(rows), expected=mean(rows, "confidence"),
                        actual=mean(rows, "hit")) for k, rows in sorted(confidence.items())]
    return dict(leaders=leaders, calibration=calibration)


def evidence_benchmark() -> dict:
    """Offline regression cases with known labels. Measures the verifier only."""
    from time import perf_counter
    from src.core.grounding import verify_report

    artifacts = {"metrics": {"last_close": 1377.5, "rsi": 61.5, "targetMeanPrice": 1610, "cash": 40000}}
    cases = [
        ("Close ₹1,377.50", True),
        ("RSI 61.5", True),
        ("Target 1610", True),
        ("Cash ₹40,000", True),
        ("Close 1610", False),
        ("RSI 90", False),
        ("Cash 1377.5", False),
        ("Close ₹1,377.50. Target 1900", False),
    ]
    results = []
    start = perf_counter()
    for text, expected in cases:
        report = verify_report(text, artifacts)
        results.append(dict(text=text, expected=expected, actual=report["verified"],
                            matched=report["matched"], total=report["total"]))
    return dict(cases=results, milliseconds=round((perf_counter()-start)*1000, 3),
                correct=sum(r["expected"] == r["actual"] for r in results))
