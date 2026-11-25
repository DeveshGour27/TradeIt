"""Paper trading tool wrappers (INR, NSE/BSE)."""
import json
import math
from src.tools.base import BaseTool
from src.trading.paper_engine import PaperEngine
from src.trading.indian_fees import normalize_product


class PaperTradeTool(BaseTool):
    name = "paper_trade"
    description = (
        "Place a paper trade (BUY/SELL) with Indian statutory fees. "
        "Defaults to DELIVERY (CNC); pass product='INTRADAY' only if explicitly requested."
    )
    parameters = {
        "type": "object",
        "properties": {
            "symbol": {"type": "string"},
            "side": {"type": "string", "enum": ["BUY", "SELL"]},
            "qty": {"type": "integer"},
            "price": {"type": "number"},
            "product": {"type": "string", "enum": ["DELIVERY", "INTRADAY"], "default": "DELIVERY"},
        },
        "required": ["symbol", "side", "qty", "price"],
    }
    readonly = False

    def execute(self, symbol="", side="BUY", qty=1, price=0.0, product="DELIVERY", **kw):
        engine = PaperEngine()
        try:
            norm_prod = normalize_product(product)
            try:
                px = float(price or 0.0)
            except (TypeError, ValueError):
                px = 0.0
            if not math.isfinite(px) or px <= 0:
                try:
                    from src.tools.market import MarketDataTool
                    md = json.loads(MarketDataTool().execute(symbol=symbol, period="5d", interval="1d"))
                    last_c = md.get("last_close")
                    px = round(float(last_c), 2) if last_c is not None and math.isfinite(float(last_c)) else 0.0
                except Exception:
                    px = 0.0
            if not math.isfinite(px) or px <= 0:
                return json.dumps({"status": "rejected", "reason": "price must be > 0"})

            res = engine.place_order(symbol, side, int(qty), px, product=norm_prod)
            fees = res.get("fees") or {}
            if fees:
                res.update({
                    "brokerage": fees.get("brokerage", 0.0),
                    "stt": fees.get("stt", 0.0),
                    "stamp_duty": fees.get("stamp_duty", 0.0),
                    "exchange_charge": fees.get("exchange_charge", 0.0),
                    "sebi_fee": fees.get("sebi_fee", 0.0),
                    "gst": fees.get("gst", 0.0),
                    "dp_charge": fees.get("dp_charge", 0.0),
                    "slippage": fees.get("slippage", 0.0),
                    "total_fees": fees.get("total", 0.0),
                })
            return json.dumps(res)
        finally:
            engine.conn.close()


class PaperAuditLogTool(BaseTool):
    name = "paper_audit_log"
    description = "Query recent paper-trading audit log entries from SQLite with full INR fee breakdowns (including gst and dp_charge)."
    parameters = {
        "type": "object",
        "properties": {
            "limit": {"type": "integer", "description": "Max recent entries to return", "default": 10},
        },
        "required": [],
    }
    readonly = True

    def execute(self, limit=10, **kw):
        engine = PaperEngine()
        try:
            lim = max(1, int(limit or 10))
            rows = engine.get_audit_log()[:lim]
            entries = []
            for r in rows:
                raw_detail = r.get("detail", "{}")
                try:
                    detail = json.loads(raw_detail) if isinstance(raw_detail, str) else (raw_detail or {})
                except Exception:
                    detail = {"raw": raw_detail}
                fees = detail.get("fees", {}) if isinstance(detail, dict) else {}
                entries.append({
                    "ts": r.get("ts"),
                    "event": r.get("event"),
                    "symbol": detail.get("symbol"),
                    "side": detail.get("side"),
                    "qty": detail.get("qty"),
                    "price": round(float(detail["price"]), 2) if detail.get("price") is not None else None,
                    "product": detail.get("product"),
                    "fees": {
                        "brokerage": fees.get("brokerage", 0.0),
                        "stt": fees.get("stt", 0.0),
                        "stamp_duty": fees.get("stamp_duty", 0.0),
                        "exchange_charge": fees.get("exchange_charge", 0.0),
                        "sebi_fee": fees.get("sebi_fee", 0.0),
                        "gst": fees.get("gst", 0.0),
                        "dp_charge": fees.get("dp_charge", 0.0),
                        "slippage": fees.get("slippage", 0.0),
                        "total_fees": fees.get("total", 0.0),
                    } if fees else {},
                })
            return json.dumps({"count": len(entries), "entries": entries})
        finally:
            engine.conn.close()
