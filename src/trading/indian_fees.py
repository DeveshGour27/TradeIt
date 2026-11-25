"""Indian statutory cost model (2026) for paper trading."""
from dataclasses import dataclass

@dataclass
class FeeBreakdown:
    brokerage: float = 0.0
    stt: float = 0.0
    stamp_duty: float = 0.0
    exchange_charge: float = 0.0
    sebi_fee: float = 0.0
    gst: float = 0.0
    dp_charge: float = 0.0
    slippage: float = 0.0
    total: float = 0.0

def normalize_product(product: str | None) -> str:
    p = (product or "DELIVERY").strip().upper()
    if p in ("INTRADAY", "MIS"):
        return "INTRADAY"
    return "DELIVERY"

def compute_fees(qty: int, price: float, side: str, product: str = "DELIVERY",
                slippage_bps: int = 5, dp_charge: float = 15.93) -> FeeBreakdown:
    product = normalize_product(product)
    side = (side or "BUY").strip().upper()
    turnover = qty * price
    slippage = turnover * (slippage_bps / 10000.0)
    adj_price = price * (1 + slippage_bps/10000.0) if side == "BUY" else price * (1 - slippage_bps/10000.0)
    adj_turnover = qty * adj_price

    fb = FeeBreakdown(slippage=round(slippage, 2))
    if product == "DELIVERY":
        fb.brokerage = 0.0
        fb.stt = round(turnover * 0.001, 2) if side in ("BUY", "SELL") else 0.0
        fb.stamp_duty = round(turnover * 0.00015, 2) if side == "BUY" else 0.0
        fb.dp_charge = dp_charge if side == "SELL" else 0.0
    else:  # INTRADAY / MIS
        fb.brokerage = round(min(20.0, turnover * 0.0003), 2)
        fb.stt = round(turnover * 0.00025, 2) if side == "SELL" else 0.0
        fb.stamp_duty = round(turnover * 0.00003, 2) if side == "BUY" else 0.0
        fb.dp_charge = 0.0
    fb.exchange_charge = round(turnover * 0.0000307, 2)
    fb.sebi_fee = round(turnover * 0.000001, 2)
    fb.gst = round((fb.brokerage + fb.exchange_charge + fb.sebi_fee) * 0.18, 2)
    fb.total = round(fb.brokerage + fb.stt + fb.stamp_duty + fb.exchange_charge +
                     fb.sebi_fee + fb.gst + fb.dp_charge + fb.slippage, 2)
    return fb
