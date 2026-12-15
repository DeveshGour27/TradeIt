"""Studio endpoints shared by the desktop app and the limited hosted entry point."""

from __future__ import annotations

import asyncio
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, PlainTextResponse, JSONResponse
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from src.studio import accounts, feeds
from src.studio.analytics import Grid, optimize, portfolio_risk
from src.swarm.live_signal import evaluate_live_signal
from src.trading.paper_engine import DB_PATH, PaperEngine
from src.workstation import evaluation

UI = Path(__file__).resolve().parents[1] / "ui"
router = APIRouter(prefix="/api/studio")
router.include_router(accounts.router)
DEFAULTS = accounts.DEFAULT["symbols"]


def context(request, demo):
    user = accounts.account(request)
    if not demo and not user and (request.app.state.hosted or accounts.COOKIE in request.cookies):
        raise HTTPException(401, "Sign in for market data or switch to demo.")
    return user


def book(user):
    return PaperEngine(accounts.ledger(user["id"]) if user else DB_PATH)


def symbols(raw):
    names = list(dict.fromkeys(feeds.ticker(s) for s in raw.split(",") if s.strip()))
    if not 1 <= len(names) <= 8:
        raise HTTPException(422, "Select one to eight equities.")
    return names


def batch(names, demo, refresh=False):
    with ThreadPoolExecutor(max_workers=4) as pool:
        return list(pool.map(lambda s: feeds.feed(s, demo, refresh), names))


def prices(names, demo, refresh=False):
    result = []
    for item in batch(names, demo, refresh):
        bars = item.pop("bars")
        item["summary"] = item["summary"] if bars else {}
        item["points"] = [[b["date"], b["close"]] for b in bars[-126:]]
        result.append(item)
    return result


@router.get("/quotes")
def quotes(request: Request, names: str, demo: bool = False, refresh: bool = False):
    context(request, demo)
    return prices(symbols(names), demo, refresh)


@router.websocket("/stream")
async def stream(ws: WebSocket, names: str):
    origin = ws.headers.get("origin", "")
    token = ws.cookies.get(accounts.COOKIE)
    if urlsplit(origin).netloc != ws.headers.get("host") or (ws.app.state.hosted and not token):
        await ws.close(code=1008)
        return
    try:
        selected = symbols(names)
    except HTTPException:
        await ws.close(code=1008)
        return
    await ws.accept()
    try:
        while True:
            if token and not await run_in_threadpool(accounts.lookup, token):
                await ws.close(code=1008)
                return
            data = await run_in_threadpool(prices, selected, False, True)
            await ws.send_json(data)
            # Release disconnected clients immediately instead of polling one more time.
            try:
                message = await asyncio.wait_for(ws.receive(), timeout=60)
                if message["type"] == "websocket.disconnect":
                    return
                await ws.close(code=1008)
                return
            except asyncio.TimeoutError:
                pass
    except (WebSocketDisconnect, OSError):
        pass


@router.get("/news")
def news(request: Request, symbol: str, demo: bool = False):
    context(request, demo)
    return feeds.headlines(feeds.ticker(symbol), demo)


@router.get("/explain")
def explain(request: Request, symbol: str, demo: bool = False):
    user = context(request, demo)
    symbol = feeds.ticker(symbol)
    data = feeds.feed(symbol, demo)
    if not data["bars"]:
        raise HTTPException(422, "No daily prices available.")
    kwargs = {"gateway": None} if demo or request.app.state.hosted else {}
    before = time.monotonic()
    portfolio = {"cash": 100000.0, "total_nav": 100000.0, "held_qty": 0}
    if not demo:
        pe = book(user)
        try:
            positions = pe.get_positions()
            total = pe.get_cash() + sum(p["qty"] * p["avg_price"] for p in positions)
            held = sum(p["qty"] * p["avg_price"] for p in positions if p["symbol"] == symbol)
            portfolio = dict(
                cash=pe.get_cash(),
                open_positions=len(positions),
                held_weight_pct=100 * held / total if total else 0,
                held_qty=sum(p["qty"] for p in positions if p["symbol"] == symbol),
                total_nav=total,
                halted=pe.is_halted(),
            )
        finally:
            pe.conn.close()
    result = evaluate_live_signal(data, data, feeds.fundamentals(symbol, demo), portfolio, **kwargs)
    result["listing"] = data["listing"]
    result["age"] = data["age"]
    result["elapsed"] = round(time.monotonic() - before, 2)
    if not demo:
        feeds.observe("tokens", result.get("tokens", 0))
        feeds.observe("analyses")
        feeds.observe("fallbacks", int(result.get("mode") == "quantitative_fallback"))
    if not user and not demo:
        evaluation.record(
            data["listing"],
            result["generated_at"],
            result["agents"],
            result["grounding"],
            result["elapsed"],
            result.get("tokens", 0),
            data["source"],
            data["end_date"],
            result["confidence"],
        )
        result["history"] = evaluation.dashboard(7)["leaders"]
    else:
        result["history"] = []
    return result


@router.get("/risk")
def risk(request: Request, demo: bool = False):
    user = context(request, demo)
    if demo:
        cash, capital = 50000.0, None
        positions = [dict(symbol=s, qty=q, avg_price=px) for s, q, px in zip(DEFAULTS, [50, 35, 65], [800, 900, 500])]
    else:
        pe = book(user)
        try:
            pe.conn.execute("BEGIN")
            cash, positions = pe.get_cash(), pe.get_positions()
            capital = pe.conn.execute("SELECT capital FROM account WHERE id=1").fetchone()[0]
        finally:
            pe.conn.close()
    selected = list(dict.fromkeys(feeds.ticker(p["symbol"]) for p in positions))
    data = batch(selected + ["^NSEI"], demo) if selected else []
    history = {item["symbol"]: item["bars"] for item in data}
    sectors = {s: feeds.fundamentals(s, demo).get("sector") for s in selected}
    try:
        result = portfolio_risk(cash, positions, history, sectors, capital)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    result["sources"] = [
        dict(symbol=d["symbol"], source=d["source"], listing=d["listing"], date=d["end_date"]) for d in data
    ]
    return result


@router.post("/optimize")
def optimization(request: Request, symbol: str, grid: Grid, demo: bool = False):
    context(request, demo)
    data = feeds.feed(feeds.ticker(symbol), demo)
    try:
        if os.getenv("STUDIO_REDIS_URL"):
            from src.studio.jobs import run_grid

            if len(data["bars"]) < max(120, 2 * (max(30, max(grid.slow)) + 30)):
                raise ValueError("Too little history for this grid.")
            job = run_grid.delay(data["bars"][-504:], grid.model_dump())
            return dict(job=job.id, source=data["source"], listing=data["listing"])
        return dict(**optimize(data["bars"], grid), source=data["source"], listing=data["listing"])
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/jobs/{job_id}")
def job_status(job_id: str):
    from uuid import UUID

    if not os.getenv("STUDIO_REDIS_URL"):
        raise HTTPException(404)
    try:
        UUID(job_id)
    except ValueError:
        raise HTTPException(404)
    from src.studio.jobs import worker

    job = worker.AsyncResult(job_id)
    if job.failed():
        raise HTTPException(422, "The grid failed. Check daily history and grid limits.")
    return {"result": job.result if job.ready() else None}


class Order(BaseModel):
    symbol: str
    side: Literal["BUY", "SELL"]
    qty: int = Field(ge=1, le=100000)
    price: float = Field(gt=0, le=1e8)
    key: str = Field(pattern=r"^[a-f0-9-]{16,64}$")


@router.post("/order")
def place(request: Request, order: Order):
    user = accounts.require(request)
    sym = feeds.ticker(order.symbol)
    quote = feeds.feed(sym)
    if not quote["bars"] or quote["summary"]["last_close"] != order.price:
        raise HTTPException(409, "Quote changed or unavailable. Refresh before placing the paper order.")
    engine = book(user)
    try:
        return engine.place_order(sym, order.side, order.qty, order.price, proposal_id=order.key)
    finally:
        engine.conn.close()


@router.get("/ledger")
def ledger(request: Request):
    engine = book(accounts.require(request))
    try:
        return dict(
            cash=engine.get_cash(),
            positions=engine.get_positions(),
            trades=[dict(r) for r in engine.conn.execute("SELECT * FROM trades ORDER BY rowid DESC LIMIT 100")],
        )
    finally:
        engine.conn.close()


@router.get("/metrics")
def metrics(request: Request, demo: bool = False):
    user = context(request, demo)
    result = feeds.metrics()
    if not demo and not user:
        recorded = evaluation.dashboard(7)
        result["local"] = {k: recorded[k] for k in ("runs", "tokens", "seconds", "matched", "total")}
    return result


def install(app: FastAPI, hosted=False):
    app.state.hosted = hosted
    app.middleware("http")(feeds.monitor)
    app.include_router(router)

    @app.exception_handler(RequestValidationError)
    async def validation(request: Request, exc: RequestValidationError):
        if request.url.path.startswith("/api/studio/session/"):
            return JSONResponse(
                {"detail": "Use a 3–32 character username and a 10–128 character password."}, status_code=422
            )
        return await request_validation_exception_handler(request, exc)

    @app.get("/studio", include_in_schema=False)
    def studio():
        return FileResponse(UI / "studio.html")

    @app.get("/metrics", response_class=PlainTextResponse)
    def prometheus():
        return "".join(f"tradeit_{k} {v}\n" for k, v in feeds.metrics().items() if v is not None)

    @app.get("/studio-sw.js", include_in_schema=False)
    def worker():
        return FileResponse(UI / "studio-sw.js", media_type="text/javascript")
