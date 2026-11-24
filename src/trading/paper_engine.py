"""SQLite-backed paper trading engine for NSE/BSE (INR)."""
import sqlite3, json
from pathlib import Path
from datetime import datetime
from .ticker import normalize
from .indian_fees import compute_fees

DB_PATH = Path("data/paper.db")

class PaperEngine:
    max_drawdown_pct = 15.0  # class-level default

    def __init__(self, db_path=DB_PATH):
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(db_path))
        self.conn.row_factory = sqlite3.Row
        self._ensure_account()
        self.peak_nav = 1000000.0  # default starting capital

    def _ensure_account(self):
        if self.conn.execute("SELECT COUNT(*) FROM account").fetchone()[0] == 0:
            self.conn.execute("INSERT INTO account (capital, cash) VALUES (?,?)", (1000000.0, 1000000.0))
            self.conn.commit()

    def get_cash(self):
        return self.conn.execute("SELECT cash FROM account WHERE id=1").fetchone()["cash"]

    def get_positions(self):
        rows = self.conn.execute("SELECT * FROM positions").fetchall()
        return [dict(r) for r in rows]

    def get_nav(self, prices: dict):
        cash = self.get_cash()
        positions = self.get_positions()
        unrealized = 0.0
        for p in positions:
            sym = p["symbol"]
            if sym in prices:
                unrealized += (prices[sym] - p["avg_price"]) * p["qty"]
        total_nav = cash + unrealized
        # track peak for drawdown
        if total_nav > self.peak_nav:
            self.peak_nav = total_nav
        drawdown_pct = (self.peak_nav - total_nav) / self.peak_nav * 100 if self.peak_nav else 0
        # kill switch
        kill = drawdown_pct >= self.max_drawdown_pct
        return {"cash": round(cash, 2), "unrealized_pnl": round(unrealized, 2),
                "total_nav": round(total_nav, 2), "positions": positions,
                "drawdown_pct": round(drawdown_pct, 2), "kill_switch": kill}

    def place_order(self, symbol, side, qty, price, product="DELIVERY", slippage_bps=5, dp_charge=15.93):
        # KILL SWITCH: check drawdown before accepting order
        nav = self.get_nav({})
        if nav.get("kill_switch"):
            return {"status": "rejected", "reason": f"kill switch triggered: drawdown {nav.get('drawdown_pct',0):.1f}% >= {self.max_drawdown_pct}%"}
        symbol = normalize(symbol)
        side = side.upper()
        fees = compute_fees(qty, price, side, product, slippage_bps, dp_charge)
        exec_price = price * (1 + (slippage_bps/10000.0 if side=="BUY" else -slippage_bps/10000.0))
        cost = qty * exec_price + fees.total
        cash = self.get_cash()
        if side == "BUY":
            if cost > cash:
                return {"status": "rejected", "reason": "insufficient cash"}
            new_cash = cash - cost
            # update position
            pos = self.conn.execute("SELECT * FROM positions WHERE symbol=?", (symbol,)).fetchone()
            if pos:
                old_qty = pos["qty"]; old_avg = pos["avg_price"]
                new_qty = old_qty + qty
                new_avg = (old_qty * old_avg + qty * exec_price) / new_qty
                self.conn.execute("UPDATE positions SET qty=?, avg_price=? WHERE symbol=?", (new_qty, new_avg, symbol))
            else:
                self.conn.execute("INSERT INTO positions (symbol, qty, avg_price, product) VALUES (?,?,?,?)",
                                  (symbol, qty, exec_price, product))
            self.conn.execute("UPDATE account SET cash=? WHERE id=1", (new_cash,))
        else:  # SELL
            pos = self.conn.execute("SELECT * FROM positions WHERE symbol=?", (symbol,)).fetchone()
            if not pos or pos["qty"] < qty:
                return {"status": "rejected", "reason": "insufficient position"}
            new_qty = pos["qty"] - qty
            proceeds = qty * exec_price - fees.total
            new_cash = cash + proceeds
            if new_qty == 0:
                self.conn.execute("DELETE FROM positions WHERE symbol=?", (symbol,))
            else:
                self.conn.execute("UPDATE positions SET qty=? WHERE symbol=?", (new_qty, symbol))
            self.conn.execute("UPDATE account SET cash=? WHERE id=1", (new_cash,))
        self.conn.execute("INSERT INTO trades (symbol, side, qty, price, product, fees, ts) VALUES (?,?,?,?,?,?,?)",
                          (symbol, side, qty, exec_price, product, json.dumps(fees.__dict__), datetime.now().isoformat()))
        self.conn.execute("INSERT INTO audit (event, detail, ts) VALUES (?,?,?)",
                          ("ORDER", json.dumps({"symbol": symbol, "side": side, "qty": qty, "price": exec_price, "fees": fees.__dict__}), datetime.now().isoformat()))
        self.conn.commit()
        # update peak nav after order
        nav = self.get_nav({})
        return {"status": "filled", "symbol": symbol, "side": side, "qty": qty, "exec_price": round(exec_price, 2),
                "fees": fees.__dict__, "cash": round(nav["cash"], 2),
                "kill_switch": nav.get("kill_switch", False)}
