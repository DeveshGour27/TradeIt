"""Paper trading tool wrapper (INR, NSE/BSE)."""
import json
from src.tools.base import BaseTool
from src.trading.paper_engine import PaperEngine

class PaperTradeTool(BaseTool):
    name = "paper_trade"
    description = "Place a paper trade (buy/sell) with Indian fees. Args: symbol, side, qty, price, product."
    parameters = {"type": "object", "properties": {
        "symbol": {"type": "string"}, "side": {"type": "string"},
        "qty": {"type": "integer"}, "price": {"type": "number"},
        "product": {"type": "string"}}, "required": ["symbol", "side", "qty", "price"]}
    readonly = False
    def execute(self, symbol="", side="BUY", qty=1, price=0.0, product="DELIVERY", **kw):
        engine = PaperEngine()
        return json.dumps(engine.place_order(symbol, side, qty, price, product))
