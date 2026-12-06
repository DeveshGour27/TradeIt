"""Paper portfolio, statutory fee calculation, execution & SQLite ledger endpoints."""
from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, HTTPException, Query

from src.trading.indian_fees import compute_fees, normalize_product
from src.trading.paper_engine import PaperEngine
from src.trading.ticker import normalize as normalize_ticker
from src.workstation.market_service import _latest_cached_prices, fetch_market_payload
from src.workstation.schemas import FeePreviewRequest, PaperOrderRequest
from src.workstation.utils import _ws_override

router = APIRouter()


@router.get("/portfolio")
def portfolio() -> dict[str, Any]:
    """Return current PaperEngine SQLite NAV, MTM positions, risk caps, and halt status."""
    pe_cls = _ws_override("PaperEngine", PaperEngine)
    pe = pe_cls()
    try:
        positions = pe.get_positions()
        prices = _latest_cached_prices([p["symbol"] for p in positions])
        nav = pe.get_nav(prices)
        enriched_positions = []
        for p in positions:
            sym = p["symbol"]
            ltp = prices.get(sym, float(p["avg_price"]))
            mkt_val = round(ltp * float(p["qty"]), 2)
            pnl = round((ltp - float(p["avg_price"])) * float(p["qty"]), 2)
            pnl_pct = round(((ltp - float(p["avg_price"])) / float(p["avg_price"])) * 100.0, 2) if p["avg_price"] else 0.0
            enriched_positions.append({
                **p,
                "ltp": round(ltp, 2),
                "market_value": mkt_val,
                "unrealized_pnl": pnl,
                "unrealized_pnl_pct": pnl_pct,
                "weight_pct": round((mkt_val / nav["total_nav"]) * 100.0, 2) if nav["total_nav"] else 0.0,
            })
        return {
            **nav,
            "positions": enriched_positions,
            "limits": {
                "max_drawdown_pct": pe.max_drawdown_pct,
                "max_position_pct": pe.max_position_pct,
                "max_total_positions": pe.max_total_positions,
                "max_sector_pct": pe.max_sector_pct,
            },
        }
    finally:
        pe.conn.close()


@router.post("/fee-preview")
def fee_preview(req: FeePreviewRequest) -> dict[str, Any]:
    """Compute exact 2026 Indian statutory cost breakdown without placing an order."""
    try:
        sym = normalize_ticker(req.symbol)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    fetch_fn = _ws_override("fetch_market_payload", fetch_market_payload)
    px = float(req.price or 0.0)
    if px <= 0.0:
        prices = _latest_cached_prices([sym])
        px = prices.get(sym, 0.0)
    if px <= 0.0:
        market_data = fetch_fn(sym, period="5d")
        px = float(market_data.get("summary", {}).get("last_close", 0.0) or 0.0)
    if px <= 0.0:
        raise HTTPException(status_code=400, detail=f"Unable to resolve reference price for {sym}")

    product = normalize_product(req.product)
    side = req.side.strip().upper()
    if side not in ("BUY", "SELL"):
        raise HTTPException(status_code=400, detail="side must be BUY or SELL")

    fb = compute_fees(req.qty, px, side, product=product, slippage_bps=req.slippage_bps)
    exec_price = round(px * (1 + (req.slippage_bps / 10000.0 if side == "BUY" else -req.slippage_bps / 10000.0)), 2)
    turnover = round(req.qty * px, 2)
    return {
        "symbol": sym,
        "side": side,
        "qty": req.qty,
        "price": round(px, 2),
        "exec_price": exec_price,
        "product": product,
        "turnover": turnover,
        "fees": fb.__dict__,
        "net_cash_impact": round(req.qty * exec_price + fb.total if side == "BUY" else req.qty * exec_price - fb.total, 2),
    }


@router.post("/paper-order")
def paper_order(req: PaperOrderRequest) -> dict[str, Any]:
    """Execute a real paper order in SQLite PaperEngine with statutory fees & risk guards."""
    from src import main as main_mod

    if main_mod._halted:
        return {"status": "rejected", "reason": "trading halted via /halt kill switch"}

    try:
        sym = normalize_ticker(req.symbol)
    except ValueError as exc:
        return {"status": "rejected", "reason": str(exc)}
    fetch_fn = _ws_override("fetch_market_payload", fetch_market_payload)
    px = float(req.price or 0.0)
    if px <= 0.0:
        prices = _latest_cached_prices([sym])
        px = prices.get(sym, 0.0)
    if px <= 0.0:
        market_data = fetch_fn(sym, period="5d")
        px = float(market_data.get("summary", {}).get("last_close", 0.0) or 0.0)
    if px <= 0.0:
        return {"status": "rejected", "reason": "price must be > 0"}

    pe_cls = _ws_override("PaperEngine", PaperEngine)
    pe = pe_cls()
    try:
        return pe.place_order(sym, req.side, req.qty, px, product=normalize_product(req.product))
    finally:
        pe.conn.close()


@router.get("/ledger")
def ledger(limit: int = Query(default=50, ge=1, le=500)) -> dict[str, Any]:
    """Return SQLite trades, audit log, and cumulative statutory fee totals."""
    pe_cls = _ws_override("PaperEngine", PaperEngine)
    pe = pe_cls()
    try:
        trade_rows = [dict(r) for r in pe.conn.execute("SELECT * FROM trades ORDER BY rowid DESC LIMIT ?", (limit,)).fetchall()]
        audit_rows = pe.get_audit_log()[:limit]

        totals = {
            "brokerage": 0.0,
            "stt": 0.0,
            "stamp_duty": 0.0,
            "exchange_charge": 0.0,
            "sebi_fee": 0.0,
            "gst": 0.0,
            "dp_charge": 0.0,
            "slippage": 0.0,
            "total": 0.0,
        }
        parsed_trades: list[dict[str, Any]] = []
        for row in trade_rows:
            try:
                fees = json.loads(row.get("fees") or "{}")
            except Exception:
                fees = {}
            for k in totals:
                totals[k] = round(totals[k] + float(fees.get(k, 0.0) or 0.0), 2)
            parsed_trades.append({
                "symbol": row.get("symbol"),
                "side": row.get("side"),
                "qty": row.get("qty"),
                "price": round(float(row.get("price") or 0.0), 2),
                "product": row.get("product"),
                "fees": fees,
                "ts": row.get("ts"),
            })

        parsed_audit: list[dict[str, Any]] = []
        for entry in audit_rows:
            raw_detail = entry.get("detail") or "{}"
            try:
                detail = json.loads(raw_detail) if isinstance(raw_detail, str) else raw_detail
            except Exception:
                detail = {"raw": raw_detail}
            parsed_audit.append({
                "ts": entry.get("ts"),
                "event": entry.get("event"),
                "detail": detail,
            })

        return {
            "halted": pe.is_halted(),
            "trade_count": len(parsed_trades),
            "trades": parsed_trades,
            "audit_log": parsed_audit,
            "fee_totals": totals,
        }
    finally:
        pe.conn.close()
