"""Frozen single-equity replays. Future bars never enter a response or an analyst input."""

from __future__ import annotations

import json
import math
import sqlite3
import uuid
from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import yfinance as yf

from src.tools.market import _df_to_records
from src.trading.indian_fees import compute_fees
from src.trading.ticker import normalize
from src.workstation.evaluation import IST, baseline
from src.workstation.market_service import _compute_series_indicators, _find_cached_bars

DB = Path("data/replays.sqlite3")
CAPITAL = 1_000_000
WARMUP = 100


@contextmanager
def database():
    DB.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(DB)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS replays (id TEXT PRIMARY KEY, version INTEGER, payload TEXT)")
        yield db


def clear():
    if DB.exists():
        with database() as db:
            db.execute("DELETE FROM replays")


def demo(start, length):
    """Illustrative weekdays and prices. Never label generated quotes with a real ticker."""
    rng = np.random.default_rng(934)
    days = pd.bdate_range(end=start - timedelta(days=1), periods=WARMUP).union(
        pd.bdate_range(start=start, periods=length + 1)
    )
    price = 1350.0
    bars = []
    for i, day in enumerate(days):
        opening = round(price * math.exp(rng.normal(0, 0.005)), 2)
        price = round(opening * math.exp(rng.normal(0.004 * math.sin(i / 10), 0.016)), 2)
        bars.append(
            dict(
                date=day.date().isoformat(),
                open=opening,
                close=price,
                high=round(max(opening, price) * (1 + rng.uniform(0.002, 0.014)), 2),
                low=round(min(opening, price) * (1 - rng.uniform(0.002, 0.014)), 2),
                volume=int(rng.integers(200000, 1200000)),
            )
        )
    return bars


def window(bars, start, length, today):
    clean = {}
    for b in bars:
        day = date.fromisoformat(b["date"])
        if day >= today:
            continue
        if not all(math.isfinite(b[k]) and b[k] > 0 for k in ("open", "close", "high", "low")):
            return None
        if not (b["low"] <= min(b["open"], b["close"]) <= max(b["open"], b["close"]) <= b["high"]):
            return None
        clean[day] = {k: b[k] for k in ("date", "open", "high", "low", "close", "volume")}
    days = sorted(clean)
    pos = sum(d < start for d in days)
    if pos < WARMUP or len(days) - pos <= length or (days[pos] - start).days > 7:
        return None
    chosen = days[pos - WARMUP : pos + length + 1]
    if any((b - a).days > 7 for a, b in zip(chosen, chosen[1:])):
        return None
    return [clean[d] for d in chosen]


def load_prices(symbol, start, length, source):
    today = datetime.now(IST).date()
    if start < date(1990, 1, 1) or start >= today:
        raise ValueError("Choose a historical start date from 1990 onwards.")
    if source == "demo":
        return "DEMO", "Synthetic weekdays", demo(start, length)
    symbol = normalize(symbol.upper().strip())
    if not symbol.endswith((".NS", ".BO")) or symbol in (".NS", ".BO"):
        raise ValueError("Choose an NSE or BSE equity, such as TCS.NS.")
    for period in ("5y", "2y", "1y"):
        snapshot = _find_cached_bars(symbol, period, "1d")
        if snapshot and snapshot.get("provider_symbol", symbol) == symbol:
            bars = window(snapshot["bars"], start, length, today)
            if bars:
                return symbol, "Yahoo Finance · local cache", bars
    if source == "cached":
        raise ValueError("No complete cached window. Try historical data or the offline demo.")
    try:
        frame = yf.Ticker(symbol).history(
            start=start - timedelta(days=240),
            end=min(today, start + timedelta(days=length * 2 + 18)),
            interval="1d",
            auto_adjust=True,
            timeout=10,
        )
        bars = window(_df_to_records(frame), start, length, today)
    except Exception as exc:
        raise ValueError("Could not load daily history. Check the ticker or try the offline demo.") from exc
    if not bars:
        raise ValueError(
            "Insufficient price history. Choose an earlier period with 100 prior sessions or a shorter replay."
        )
    return symbol, "Yahoo Finance · adjusted daily", bars


def create(symbol, source, bars):
    account = dict(cash=CAPITAL, qty=0, fees=0.0, fills=0, peak=CAPITAL, drawdown=0.0)
    state = dict(
        id=uuid.uuid4().hex,
        version=0,
        symbol=symbol,
        source=source,
        bars=bars,
        accounts={k: account.copy() for k in ("you", "model", "passive")},
        journal=[],
        curve=[dict(date=bars[WARMUP]["date"], you=CAPITAL, model=CAPITAL, passive=CAPITAL)],
    )
    with database() as db:
        db.execute("INSERT INTO replays VALUES (?,0,?)", (state["id"], json.dumps(state, allow_nan=False)))
    return view(state)


def read(key):
    with database() as db:
        row = db.execute("SELECT payload FROM replays WHERE id=?", (key,)).fetchone()
    if not row:
        raise KeyError(key)
    return json.loads(row[0])


def fill(account, side, qty, opening):
    if side == "hold":
        return "held", 0.0
    fees = compute_fees(qty, opening, side).total
    delta = (1 if side == "sell" else -1) * qty
    cash = round(account["cash"] + delta * opening - fees, 2)
    if cash < 0 or account["qty"] < delta:
        return "rejected", 0.0
    account.update(
        cash=cash, qty=account["qty"] - delta, fees=round(account["fees"] + fees, 2), fills=account["fills"] + 1
    )
    return "filled", fees


def signal(visible):
    return baseline([(b["open"], b["close"]) for b in visible], 1)


def advance(state, action, qty, note):
    pos = WARMUP + state["version"]
    current = state["bars"][pos]
    decision = signal(state["bars"][: pos + 1])
    following = state["bars"][pos + 1]
    curve = {"date": following["date"]}
    for name, account in state["accounts"].items():
        side, shares = action, qty
        if name != "you":
            wants_stock = name == "passive" or decision == "buy"
            if wants_stock and not account["qty"]:
                shares = int(account["cash"] * 0.95 / current["close"])
                side = "buy" if shares else "hold"
            elif not wants_stock and account["qty"]:
                side, shares = "sell", account["qty"]
            else:
                side, shares = "hold", 0
        status, fee = fill(account, side, shares, following["open"])
        if name == "you":
            state["journal"].append(
                dict(
                    decided=current["date"],
                    date=following["date"],
                    action=side,
                    qty=shares,
                    price=following["open"],
                    status=status,
                    fee=fee,
                    note=note,
                    model=decision,
                )
            )
        nav = round(account["cash"] + account["qty"] * following["close"], 2)
        account["peak"] = max(account["peak"], nav)
        account["drawdown"] = min(account["drawdown"], round(100 * (nav / account["peak"] - 1), 2))
        curve[name] = nav
    state["curve"].append(curve)
    state["version"] += 1


def step(key, req):
    state = read(key)
    if req.version != state["version"]:
        raise RuntimeError("Replay has advanced. Reload the latest session.")
    remaining = len(state["bars"]) - WARMUP - 1 - state["version"]
    if not remaining:
        raise ValueError("Replay complete. Start a new run to continue.")
    if req.action != "hold" and (req.steps != 1 or req.qty < 1):
        raise ValueError("Buy or sell a positive quantity for the next session only.")
    if req.action == "sell" and req.qty > state["accounts"]["you"]["qty"]:
        raise ValueError("Cannot sell more than your current holdings.")
    for i in range(min(req.steps, remaining)):
        advance(state, req.action, req.qty if req.action != "hold" else 0, req.note if not i else "")
    with database() as db:
        cursor = db.execute(
            "UPDATE replays SET version=?,payload=? WHERE id=? AND version=?",
            (state["version"], json.dumps(state, allow_nan=False), key, req.version),
        )
        if not cursor.rowcount:
            raise RuntimeError("Another tab advanced the replay. Reload the latest session.")
    return view(state)


def view(state):
    pos = WARMUP + state["version"]
    visible = state["bars"][: pos + 1]
    bars = _compute_series_indicators(visible)["bars"]
    last = bars[-1]
    finished = pos == len(state["bars"]) - 1
    recent = bars[-20:]
    research = dict(
        sma20=last["sma20"],
        sma50=last["sma50"],
        rsi=last["rsi14"],
        high=max(b["high"] for b in recent),
        low=min(b["low"] for b in recent),
        change=round(100 * (last["close"] / bars[-2]["close"] - 1), 2),
        momentum=round(100 * (last["close"] / bars[-21]["close"] - 1), 2),
        signal=None if finished else signal(visible),
    )
    return dict(
        id=state["id"],
        version=state["version"],
        sessions=len(state["bars"]) - WARMUP - 1,
        symbol=state["symbol"],
        source=state["source"],
        finished=finished,
        bars=bars[-60:],
        research=research,
        accounts=state["accounts"],
        curve=state["curve"],
        journal=state["journal"],
    )
