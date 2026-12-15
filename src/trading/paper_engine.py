"""SQLite-backed paper trading engine for NSE/BSE (INR)."""
import json
import math
import sqlite3
from pathlib import Path
from datetime import datetime
from .ticker import normalize
from .indian_fees import compute_fees, normalize_product

DB_PATH = Path("data/paper.db")

def read_portfolio_snapshot() -> tuple[float, list[dict]]:
    """Read consistent paper holdings without initializing tables, migrations or NAV controls."""
    if not DB_PATH.exists():
        return 1_000_000.0, []
    conn = sqlite3.connect(DB_PATH.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("BEGIN")
        account = conn.execute("SELECT cash FROM account WHERE id=1").fetchone()
        if account is None:
            raise ValueError("Open the Ledger to initialize the paper account.")
        return float(account["cash"]), [dict(row) for row in conn.execute("SELECT * FROM positions")]
    except sqlite3.Error as exc:
        raise ValueError("Could not read the paper portfolio. Check the Ledger and retry.") from exc
    finally:
        conn.close()


class PaperEngine:
    max_drawdown_pct = 15.0  # class-level default
    max_position_pct = 10.0   # max % of NAV per position
    max_total_positions = 5   # max concurrent positions
    max_sector_pct = 30.0     # max % of NAV per sector

    def __init__(self, db_path=DB_PATH):
        self.db_path = Path(db_path)  # normalize to Path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path))
        self.conn.row_factory = sqlite3.Row
        self._init_tables()
        self._ensure_account()
        self._migrate_delisted_hdfc()
        row = self.conn.execute("SELECT capital FROM account WHERE id=1").fetchone()
        self.peak_nav = float(row["capital"]) if row and row["capital"] else 1000000.0
        peak = self.conn.execute("SELECT value FROM controls WHERE key='peak_nav'").fetchone()
        if peak:
            self.peak_nav = float(peak["value"])
        self._sector_cache_ttl = 30 * 24 * 3600
        self._sector_cache = {}     # symbol -> (sector, expiry_ts)

    def _init_tables(self):
        """Create tables if they don't exist."""
        with self.conn:
            self.conn.execute("""CREATE TABLE IF NOT EXISTS account (id INTEGER PRIMARY KEY, capital REAL, cash REAL)""")
            self.conn.execute("""CREATE TABLE IF NOT EXISTS positions (symbol TEXT, qty REAL, avg_price REAL, product TEXT)""")
            self.conn.execute("""CREATE TABLE IF NOT EXISTS trades (symbol TEXT, side TEXT, qty REAL, price REAL, product TEXT, fees TEXT, ts TEXT)""")
            self.conn.execute("""CREATE TABLE IF NOT EXISTS audit (event TEXT, detail TEXT, ts TEXT)""")
            self.conn.execute("""CREATE TABLE IF NOT EXISTS controls (key TEXT PRIMARY KEY, value TEXT)""")

    def is_halted(self) -> bool:
        row = self.conn.execute("SELECT value FROM controls WHERE key='halted'").fetchone()
        return bool(row and row["value"] == "1")

    def halt(self) -> None:
        with self.conn:
            self.conn.execute("INSERT OR REPLACE INTO controls (key, value) VALUES ('halted', '1')")
            self.conn.execute("INSERT INTO audit (event, detail, ts) VALUES (?,?,?)",
                              ("HALT", json.dumps({"halted": True}), datetime.now().isoformat()))

    def resume(self) -> None:
        with self.conn:
            self.conn.execute("INSERT OR REPLACE INTO controls (key, value) VALUES ('halted', '0')")
            self.conn.execute("INSERT INTO audit (event, detail, ts) VALUES (?,?,?)",
                              ("RESUME", json.dumps({"halted": False}), datetime.now().isoformat()))

    def reset_all(self, initial_capital: float = 1000000.0) -> dict[str, int | float]:
        """Reset SQLite portfolio, positions, trades, audit log, and controls back to fresh capital."""
        pos_count = int(self.conn.execute("SELECT COUNT(*) FROM positions").fetchone()[0])
        trade_count = int(self.conn.execute("SELECT COUNT(*) FROM trades").fetchone()[0])
        audit_count = int(self.conn.execute("SELECT COUNT(*) FROM audit").fetchone()[0])
        with self.conn:
            self.conn.execute("DELETE FROM positions")
            self.conn.execute("DELETE FROM trades")
            self.conn.execute("DELETE FROM audit")
            self.conn.execute("DELETE FROM controls")
            self.conn.execute("DELETE FROM account")
            self.conn.execute("INSERT INTO account (id, capital, cash) VALUES (1, ?, ?)",
                              (float(initial_capital), float(initial_capital)))
        self.peak_nav = float(initial_capital)
        self._sector_cache.clear()
        return {
            "cleared_positions": pos_count,
            "cleared_trades": trade_count,
            "cleared_audit_entries": audit_count,
            "restored_capital": float(initial_capital),
        }

    def _ensure_account(self):
        with self.conn:
            self.conn.execute("INSERT OR IGNORE INTO account VALUES (1, 1000000, 1000000)")

    def _migrate_delisted_hdfc(self):
        """Idempotently purge legacy delisted HDFC.NS positions/trades and refund cost basis to cash."""
        delisted = ("HDFC.NS", "HDFC", "HDFC.BO")
        placeholders = ",".join("?" for _ in delisted)
        pos_rows = self.conn.execute(
            f"SELECT symbol, qty, avg_price FROM positions WHERE UPPER(symbol) IN ({placeholders})",
            delisted,
        ).fetchall()
        trade_rows = self.conn.execute(
            f"SELECT COUNT(*) AS cnt FROM trades WHERE UPPER(symbol) IN ({placeholders})",
            delisted,
        ).fetchone()
        trade_cnt = int(trade_rows["cnt"]) if trade_rows else 0
        if not pos_rows and trade_cnt == 0:
            return
        refund = sum(float(r["qty"] or 0.0) * float(r["avg_price"] or 0.0) for r in pos_rows)
        with self.conn:
            self.conn.execute(f"DELETE FROM positions WHERE UPPER(symbol) IN ({placeholders})", delisted)
            self.conn.execute(f"DELETE FROM trades WHERE UPPER(symbol) IN ({placeholders})", delisted)
            if refund > 0.0:
                self.conn.execute("UPDATE account SET cash = cash + ? WHERE id=1", (refund,))
            self.conn.execute(
                "INSERT INTO audit (event, detail, ts) VALUES (?,?,?)",
                (
                    "MIGRATION",
                    json.dumps({
                        "purged_symbols": [r["symbol"] for r in pos_rows] or ["HDFC.NS"],
                        "removed_trades": trade_cnt,
                        "refunded_cash": round(refund, 2),
                        "guidance": "HDFC.NS delisted (merged into HDFCBANK.NS)",
                    }),
                    datetime.now().isoformat(),
                ),
            )

    def get_cash(self):
        return self.conn.execute("SELECT cash FROM account WHERE id=1").fetchone()["cash"]

    def get_audit_log(self):
        """Return audit log entries as list of dicts."""
        rows = self.conn.execute("SELECT event, detail, ts FROM audit ORDER BY ts DESC").fetchall()
        return [dict(r) for r in rows]

    def get_positions(self):
        rows = self.conn.execute("SELECT * FROM positions").fetchall()
        return [dict(r) for r in rows]

    def get_nav(self, prices: dict | None = None):
        prices = prices or {}
        cash = self.get_cash()
        positions = self.get_positions()
        positions_value = 0.0
        unrealized = 0.0
        for p in positions:
            sym = p["symbol"]
            price = prices.get(sym)
            if price is None:
                price = prices.get(normalize(sym), p["avg_price"])
            positions_value += price * p["qty"]
            unrealized += (price - p["avg_price"]) * p["qty"]
        total_nav = cash + positions_value
        peak = self.conn.execute("SELECT value FROM controls WHERE key='peak_nav'").fetchone()
        if peak:
            self.peak_nav = float(peak["value"])
        if total_nav > self.peak_nav and math.isfinite(total_nav):
            nested = self.conn.in_transaction
            self.conn.execute(
                "INSERT INTO controls VALUES ('peak_nav', ?) ON CONFLICT(key) DO UPDATE "
                "SET value=excluded.value WHERE CAST(value AS REAL) < ?", (str(total_nav), total_nav)
            )
            if not nested:
                self.conn.commit()
            self.peak_nav = total_nav
        drawdown_pct = max(0.0, (self.peak_nav - total_nav) / self.peak_nav * 100) if self.peak_nav else 0.0
        halted = self.is_halted()
        kill = halted or (drawdown_pct >= self.max_drawdown_pct)
        return {
            "cash": round(cash, 2),
            "positions_value": round(positions_value, 2),
            "unrealized_pnl": round(unrealized, 2),
            "total_nav": round(total_nav, 2),
            "peak_nav": round(self.peak_nav, 2),
            "positions": positions,
            "drawdown_pct": round(drawdown_pct, 2),
            "kill_switch": kill,
            "halted": halted,
        }

    def get_portfolio(self, prices: dict | None = None):
        """Return full portfolio NAV snapshot (alias for get_nav)."""
        return self.get_nav(prices)

    def _get_sector(self, symbol: str) -> str:
        """Get sector for symbol with 30-day TTL cache."""
        import time as _time
        tkr = normalize(symbol)
        now = _time.time()
        if tkr in self._sector_cache:
            sector, expiry = self._sector_cache[tkr]
            if now < expiry:
                return sector
        try:
            import yfinance as yf
            info = yf.Ticker(tkr).info or {}
            sector = info.get("sector") or "Unknown"
        except Exception:
            sector = "Unknown"
        self._sector_cache[tkr] = (sector, now + self._sector_cache_ttl)
        return sector

    def place_order(self, symbol, side, qty, price, product="DELIVERY", slippage_bps=5, dp_charge=15.93, *, proposal_id=None):
        if not symbol or not symbol.strip() or side.upper() not in ("BUY", "SELL"):
            return {"status": "rejected", "reason": "Invalid symbol or side"}
        if not isinstance(qty, int) or isinstance(qty, bool) or qty <= 0 or not math.isfinite(price) or price <= 0:
            return {"status": "rejected", "reason": "Positive quantity and finite positive price required"}
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            if proposal_id:
                key = "order:" + proposal_id
                if self.conn.execute("SELECT 1 FROM controls WHERE key=?", (key,)).fetchone():
                    return {"status": "rejected", "reason": "Order already submitted"}
            result = self._fill(symbol, side, qty, price, product, slippage_bps, dp_charge)
            if proposal_id:
                self.conn.execute("INSERT INTO controls VALUES (?, ?)", (key, result["status"]))
            return result

    def _fill(self, symbol, side, qty, price, product, slippage_bps, dp_charge):
        try:
            symbol = normalize(symbol)
        except ValueError as exc:
            return {"status": "rejected", "reason": str(exc)}
        side = side.upper()
        if self.is_halted():
            return {"status": "rejected", "reason": "trading halted via /halt kill switch"}
        nav_data = self.get_nav({symbol: price})
        if nav_data.get("kill_switch"):
            return {"status": "rejected", "reason": f"kill switch triggered: drawdown {nav_data.get('drawdown_pct',0):.1f}% >= {self.max_drawdown_pct}%"}

        positions = self.get_positions()
        if len(positions) >= self.max_total_positions and side == "BUY":
            existing_symbols = [p["symbol"] for p in positions]
            if symbol not in existing_symbols:
                return {"status": "rejected", "reason": f"max {self.max_total_positions} positions exceeded"}

        total_nav = nav_data.get("total_nav", 1000000.0)
        position_value = qty * price
        held = sum(p["qty"] for p in positions if p["symbol"] == symbol)
        if side == "BUY" and (held + qty) * price > total_nav * (self.max_position_pct / 100):
            return {"status": "rejected", "reason": f"position value {(held + qty) * price:.2f} exceeds {self.max_position_pct}% of NAV ({total_nav:.2f})"}

        if side == "BUY":
            target_sector = self._get_sector(symbol)
            if target_sector != "Unknown":
                sector_val = position_value + sum(
                    p["qty"] * p["avg_price"] for p in positions if self._get_sector(p["symbol"]) == target_sector
                )
                if sector_val > total_nav * (self.max_sector_pct / 100):
                    return {"status": "rejected", "reason": f"sector '{target_sector}' exposure {sector_val:.2f} exceeds {self.max_sector_pct}% of NAV ({total_nav:.2f})"}

        explicit_intraday = str(product or "").strip().upper() in ("INTRADAY", "MIS")
        product = normalize_product(product)
        if side == "SELL" and not explicit_intraday:
            existing = self.conn.execute("SELECT product FROM positions WHERE symbol=?", (symbol,)).fetchone()
            if existing and existing["product"]:
                product = normalize_product(existing["product"])
        fees = compute_fees(qty, price, side, product, slippage_bps, dp_charge)
        exec_price = price * (1 + (slippage_bps/10000.0 if side=="BUY" else -slippage_bps/10000.0))
        cost = qty * price + fees.total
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
            proceeds = qty * price - fees.total
            new_cash = cash + proceeds
            if new_qty == 0:
                self.conn.execute("DELETE FROM positions WHERE symbol=?", (symbol,))
            else:
                self.conn.execute("UPDATE positions SET qty=? WHERE symbol=?", (new_qty, symbol))
            self.conn.execute("UPDATE account SET cash=? WHERE id=1", (new_cash,))
        self.conn.execute("INSERT INTO trades (symbol, side, qty, price, product, fees, ts) VALUES (?,?,?,?,?,?,?)",
                          (symbol, side, qty, exec_price, product, json.dumps(fees.__dict__), datetime.now().isoformat()))
        self.conn.execute("INSERT INTO audit (event, detail, ts) VALUES (?,?,?)",
                          ("ORDER", json.dumps({"symbol": symbol, "side": side, "qty": qty, "price": exec_price, "product": product, "fees": fees.__dict__}), datetime.now().isoformat()))
        # Keep fill and proposal receipt in one transaction.
        nav = self.get_nav({})
        fees_dict = dict(fees.__dict__)
        return {"status": "filled", "symbol": symbol, "side": side, "qty": qty, "product": product,
                "exec_price": round(exec_price, 2), "fees": fees_dict, "total_fees": fees_dict["total"],
                "net_cash_impact": round(cost if side == "BUY" else proceeds, 2),
                "cash": round(nav["cash"], 2), "kill_switch": nav.get("kill_switch", False)}
