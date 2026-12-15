"""Observed daily market inputs and process-local service counters."""

from __future__ import annotations

import json
import re
import time
from collections import Counter, deque
from datetime import datetime
from threading import Lock

import numpy as np
import yfinance as yf
from fastapi import HTTPException

from src.studio.analytics import audit, demo_bars
from src.tools.market import IST
from src.tools.stock_fundamentals import StockFundamentalsTool
from src.trading.ticker import normalize
from src.workstation.market_service import _compute_series_indicators, fetch_market_payload

counters: Counter = Counter()
durations: deque = deque(maxlen=500)
lock = Lock()
started = time.monotonic()


def observe(key, value=1):
    with lock:
        counters[key] += value


async def monitor(request, call_next):
    begin = time.monotonic()
    code = 500
    try:
        response = await call_next(request)
        code = response.status_code
        if request.url.path.startswith("/api/studio"):
            response.headers["Cache-Control"] = "private, no-store"
        return response
    finally:
        if not request.url.path.startswith("/static"):
            with lock:
                durations.append(round((time.monotonic() - begin) * 1000, 2))
                counters["requests"] += 1
                counters["server_errors"] += int(code >= 500)
                counters["client_errors"] += int(400 <= code < 500)


def metrics():
    with lock:
        return dict(
            **counters,
            uptime=int(time.monotonic() - started),
            p95=round(float(np.percentile(durations, 95)), 2) if durations else None,
        )


def ticker(raw):
    try:
        s = normalize(raw)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if not re.fullmatch(r"[A-Z0-9&-]{1,24}\.(NS|BO)", s):
        raise HTTPException(422, "Use an NSE or BSE equity symbol.")
    return s


def feed(symbol, demo=False, refresh=False):
    before = time.monotonic()
    if demo:
        raw = dict(symbol=symbol, source="Synthetic", bars=demo_bars(symbol))
    else:
        raw = fetch_market_payload(symbol, "2y", "1d", refresh)
        observe("fetches")
        if raw["source"].startswith("disk_cache"):
            observe("cache_hits")
        elif raw["source"] == "unavailable":
            observe("unavailable")
    bars, checks = audit(raw["bars"])
    checks["invalid"] += raw.get("dropped_bars", 0)
    last = bars[-1]["date"] if bars else None
    age = None if demo or not last else (datetime.now(IST).date() - datetime.fromisoformat(last).date()).days
    return dict(
        symbol=symbol,
        listing=raw.get("provider_symbol", symbol),
        source=raw["source"],
        end_date=last,
        age=age,
        checks=checks,
        ms=round((time.monotonic() - before) * 1000),
        fetched=raw.get("fetched_at"),
        period="2y",
        interval="1d",
        **_compute_series_indicators(bars),
    )


def fundamentals(symbol, demo):
    if demo:
        return dict(
            sector={"TCS.NS": "Technology", "INFY.NS": "Technology", "RELIANCE.NS": "Energy"}.get(symbol, "Sample"),
            trailingPE=22.3,
            currency="INR",
        )
    try:
        return json.loads(StockFundamentalsTool().execute(symbol=symbol))
    except (ValueError, TypeError):
        return {}


def headlines(symbol, demo):
    if demo:
        items = [
            dict(title=f"Illustration · {symbol} reports growth in sales"),
            dict(title="Illustration · Rising costs hit profits as demand slows"),
        ]
    else:
        try:
            items = yf.Ticker(symbol).news[:10]
        except Exception:
            return []
    positive = {"growth", "beats", "rally", "upgrade", "gains", "rises", "surge", "record", "wins"}
    negative = {"loss", "losses", "slows", "downgrade", "drops", "misses", "falls", "slump", "decline", "hit", "cut"}
    results = []
    for item in items:
        data = item.get("content") or item
        title = data.get("title") or ""
        words = set(re.findall("[a-z]+", title.lower()))
        link = (data.get("canonicalUrl") or {}).get("url") or data.get("link") or ""
        if title:
            results.append(
                dict(
                    title=title,
                    score=len(words & positive) - len(words & negative),
                    date=data.get("pubDate"),
                    link=link if link.startswith("https://") else None,
                )
            )
    return results
