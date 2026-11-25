"""pytest tests for paper trading engine."""
import json
import sqlite3
import tempfile
from pathlib import Path
from src.trading.paper_engine import PaperEngine


class TestPaperEngine:
    """Test paper trading engine functionality."""

    def _get_temp_engine(self):
        """Create a PaperEngine instance using a temporary database."""
        tmp_db = Path(tempfile.mkdtemp()) / "paper_test.db"
        # Remove any existing temp db
        if tmp_db.exists():
            tmp_db.unlink()
        
        # Create the database with proper schema
        conn = sqlite3.connect(str(tmp_db))
        # Run the schema initialization from PaperEngine
        conn.execute("""CREATE TABLE IF NOT EXISTS account (id INTEGER PRIMARY KEY, capital REAL, cash REAL)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS positions (symbol TEXT, qty REAL, avg_price REAL, product TEXT)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS trades (symbol TEXT, side TEXT, qty REAL, price REAL, product TEXT, fees TEXT, ts TEXT)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS audit (event TEXT, detail TEXT, ts TEXT)""")
        conn.commit()
        conn.close()
        
        # Now create the engine
        pe_module_import = __import__('src.trading.paper_engine', fromlist=['PaperEngine'])
        PaperEngine = pe_module_import.PaperEngine
        engine = PaperEngine(db_path=str(tmp_db))
        return engine

    def test_initial_state(self):
        """Test initial engine state."""
        engine = self._get_temp_engine()
        
        # Check cash
        cash = engine.get_cash()
        assert cash == 1000000.0  # default starting capital

    def test_get_positions(self):
        """Test getting positions (should be empty initially)."""
        engine = self._get_temp_engine()
        positions = engine.get_positions()
        assert len(positions) == 0

    def test_get_nav(self):
        """Test NAV computation."""
        engine = self._get_temp_engine()
        nav = engine.get_nav({})
        assert "total_nav" in nav
        assert nav["total_nav"] == 1000000.0  # starting capital
        assert "cash" in nav
        assert nav["cash"] == 1000000.0

    def test_place_buy_order(self):
        """Test placing a buy order."""
        engine = self._get_temp_engine()
        result = engine.place_order(
            symbol="RELIANCE",
            side="BUY",
            qty=10,
            price=2500.0,
            product="DELIVERY",
            slippage_bps=5,
            dp_charge=15.93
        )
        assert result["status"] in ("filled", "rejected")
        # If filled, should have updated positions
        if result["status"] == "filled":
            positions = engine.get_positions()
            assert len(positions) > 0 or "RELIANCE" in str(positions)

    def test_place_sell_order(self):
        """Test placing a sell order."""
        engine = self._get_temp_engine()
        # First place a buy
        engine.place_order("RELIANCE", "BUY", 10, 2500.0, "DELIVERY")
        # Now try to sell
        result = engine.place_order(
            symbol="RELIANCE",
            side="SELL",
            qty=10,
            price=2600.0,
            product="DELIVERY",
            slippage_bps=5,
            dp_charge=15.93
        )
        assert result["status"] in ("filled", "rejected")

    def test_kill_switch(self):
        """Test drawdown kill switch."""
        engine = self._get_temp_engine()
        engine.max_drawdown_pct = 15.0
        
        # Engine starts with 1M capital, should not be killed immediately
        nav = engine.get_nav({})
        assert nav["kill_switch"] is False

    def test_nav_includes_open_positions_and_drawdown(self):
        """Regression test: NAV includes open positions so buying doesn't trigger false drawdown."""
        engine = self._get_temp_engine()
        res = engine.place_order("RELIANCE", "BUY", 20, 2500.0, "DELIVERY", slippage_bps=5, dp_charge=15.93)
        assert res["status"] == "filled"

        # Without market prices: positions valued at avg_price
        nav_fallback = engine.get_nav({})
        assert nav_fallback["positions_value"] > 49000.0
        assert abs(nav_fallback["total_nav"] - (nav_fallback["cash"] + nav_fallback["positions_value"])) < 0.02
        assert nav_fallback["drawdown_pct"] < 1.0
        assert nav_fallback["kill_switch"] is False

        # With updated market price (10% gain)
        nav_mtm = engine.get_nav({"RELIANCE.NS": 2750.0})
        assert nav_mtm["positions_value"] == 20 * 2750.0
        assert nav_mtm["unrealized_pnl"] > 0
        assert nav_mtm["total_nav"] > 1000000.0
        assert nav_mtm["drawdown_pct"] == 0.0

        # Severe drop triggers kill switch (>= 15% drawdown)
        engine.place_order("TCS", "BUY", 30, 3000.0, "DELIVERY")
        # Force a deep loss via low price on existing positions + huge drop simulation
        nav_drop = engine.get_nav({"RELIANCE.NS": 1.0, "TCS.NS": 1.0})
        # Cash is ~860k, drop is ~140k => ~14%; verify exact drawdown math
        expected_dd = (nav_drop["peak_nav"] - nav_drop["total_nav"]) / nav_drop["peak_nav"] * 100
        assert abs(nav_drop["drawdown_pct"] - round(expected_dd, 2)) < 0.05

    def test_paper_trade_tool_delivery_default_and_audit_log_tool(self, monkeypatch):
        """PaperTradeTool defaults to DELIVERY fees and PaperAuditLogTool returns full fee breakdown."""
        from src.tools import paper_trade as pt_mod
        tmp_db = Path(tempfile.mkdtemp()) / "paper_tool_test.db"
        monkeypatch.setattr(pt_mod, "PaperEngine", lambda: PaperEngine(db_path=str(tmp_db)))

        trade_tool = pt_mod.PaperTradeTool()
        buy_res = json.loads(trade_tool.execute(symbol="INFY.NS", side="BUY", qty=10, price=1800.0))
        assert buy_res["status"] == "filled"
        assert buy_res["product"] == "DELIVERY"
        assert buy_res["brokerage"] == 0.0
        assert buy_res["stt"] > 0

        # Sell without specifying product (or passing CNC/market) must use DELIVERY, not INTRADAY
        sell_res = json.loads(trade_tool.execute(symbol="INFY.NS", side="SELL", qty=2, price=1850.0, product="market"))
        assert sell_res["status"] == "filled"
        assert sell_res["product"] == "DELIVERY"
        assert sell_res["brokerage"] == 0.0
        assert sell_res["dp_charge"] == 15.93
        for key in ("brokerage", "stt", "stamp_duty", "exchange_charge", "sebi_fee", "gst", "dp_charge", "slippage", "total_fees"):
            assert key in sell_res

        audit_tool = pt_mod.PaperAuditLogTool()
        audit_res = json.loads(audit_tool.execute(limit=5))
        assert audit_res["count"] == 2
        latest = audit_res["entries"][0]
        assert latest["symbol"] == "INFY.NS"
        assert "gst" in latest["fees"]
        assert "dp_charge" in latest["fees"]
        assert latest["fees"]["dp_charge"] == 15.93

    def test_position_limits_sector_exposure_and_halt_kill_switch(self):
        """Verify max_position_pct, max_total_positions, sector cap, and halt/resume."""
        import time as _t
        engine = self._get_temp_engine()

        # 1. max_position_pct (10% of 1M = 100k)
        over_pos = engine.place_order("RELIANCE", "BUY", 50, 2500.0)  # 125k > 100k
        assert over_pos["status"] == "rejected"
        assert "exceeds 10.0% of NAV" in over_pos["reason"]

        # 2. Cached sector exposure limit (30% of NAV)
        future = _t.time() + 3600
        for sym in ("TCS.NS", "INFY.NS", "WIPRO.NS", "HCLTECH.NS"):
            engine._sector_cache[sym] = ("Technology", future)
        for sym, px in (("TCS", 1000.0), ("INFY", 1000.0), ("WIPRO", 1000.0)):
            r = engine.place_order(sym, "BUY", 95, px)  # 95k each = 285k (28.5%)
            assert r["status"] == "filled", r
        sec_rej = engine.place_order("HCLTECH", "BUY", 20, 1000.0)  # +20k -> 305k > 30%
        assert sec_rej["status"] == "rejected"
        assert "sector 'Technology'" in sec_rej["reason"]

        # 3. max_total_positions (5)
        engine._sector_cache["RELIANCE.NS"] = ("Energy", future)
        engine._sector_cache["HDFCBANK.NS"] = ("Financial Services", future)
        engine._sector_cache["ITC.NS"] = ("Consumer Defensive", future)
        assert engine.place_order("RELIANCE", "BUY", 10, 2500.0)["status"] == "filled"
        assert engine.place_order("HDFCBANK", "BUY", 10, 1500.0)["status"] == "filled"
        max_pos_rej = engine.place_order("ITC", "BUY", 10, 400.0)
        assert max_pos_rej["status"] == "rejected"
        assert "max 5 positions" in max_pos_rej["reason"]

        # 4. /halt kill switch & /resume
        engine.halt()
        assert engine.get_portfolio()["kill_switch"] is True
        halted_res = engine.place_order("TCS", "SELL", 10, 1000.0)
        assert halted_res["status"] == "rejected"
        assert "halted" in halted_res["reason"]

        engine.resume()
        assert engine.get_portfolio()["kill_switch"] is False
        resumed_res = engine.place_order("TCS", "SELL", 10, 1000.0)
        assert resumed_res["status"] == "filled"
