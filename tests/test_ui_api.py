"""Tests for TradeIt workstation UI routes, static assets, and API endpoints."""
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src import api_workstation as ws_mod
from src import main as main_mod
from src.trading.paper_engine import PaperEngine


def test_ui_root_and_static_assets():
    client = TestClient(main_mod.app)
    resp = client.get("/")
    assert resp.status_code == 200
    assert "TradeIt" in resp.text
    for nav_label in ("Terminal", "Backtest", "Swarm", "Ledger", "Halt"):
        assert nav_label in resp.text
    assert "/static/assets/images/tradeit-handshake.png" in resp.text
    assert "/static/assets/libs/apexcharts/apexcharts.min.js" in resp.text
    assert "/static/charts.js" in resp.text and "/static/visual.css" not in resp.text
    studio = client.get("/studio").text
    assert "/static/studio-charts.js" in studio and "/static/visual.css" in studio
    assert "/static/charts.js" not in studio
    for asset in (
        "/static/styles.css", "/static/visual.css", "/static/motion.js", "/static/charts.js",
        "/static/studio-charts.js", "/static/app.js", "/static/assets/images/tradeit-handshake.png",
        "/static/assets/libs/apexcharts/apexcharts.min.js",
    ):
        r = client.get(asset)
        assert r.status_code == 200, asset
        if asset == "/static/app.js":
            assert "renderHeldPositionsStrip" in r.text
            assert "No held positions yet" in r.text
            assert 'api("/api/watchlist' not in r.text


def test_market_watchlist_and_fee_preview():
    client = TestClient(main_mod.app)
    mkt = client.get("/api/market?symbol=RELIANCE&period=1mo")
    assert mkt.status_code == 200
    data = mkt.json()
    assert data["symbol"] == "RELIANCE.NS"
    assert len(data["bars"]) > 0
    assert "last_close" in data["summary"]

    wl = client.get("/api/watchlist")
    assert wl.status_code == 200
    assert wl.json()["count"] >= 1

    buy_preview = client.post("/api/fee-preview", json={
        "symbol": "RELIANCE", "side": "BUY", "qty": 10, "price": 1200.0, "product": "DELIVERY"
    })
    assert buy_preview.status_code == 200
    bp = buy_preview.json()
    assert bp["fees"]["brokerage"] == 0.0
    assert bp["fees"]["dp_charge"] == 0.0
    assert bp["fees"]["stt"] > 0

    sell_preview = client.post("/api/fee-preview", json={
        "symbol": "RELIANCE", "side": "SELL", "qty": 10, "price": 1200.0, "product": "DELIVERY"
    })
    assert sell_preview.status_code == 200
    assert sell_preview.json()["fees"]["dp_charge"] == 15.93


def test_portfolio_order_halt_resume_and_ledger(monkeypatch):
    tmp_db = Path(tempfile.mkdtemp()) / "ui_order_test.db"
    monkeypatch.setattr(ws_mod, "PaperEngine", lambda: PaperEngine(db_path=tmp_db))
    monkeypatch.setattr(main_mod, "PaperEngine", lambda: PaperEngine(db_path=tmp_db))
    main_mod._halted = False

    client = TestClient(main_mod.app)
    port = client.get("/api/portfolio").json()
    assert port["total_nav"] == 1000000.0

    order = client.post("/api/paper-order", json={
        "symbol": "TCS", "side": "BUY", "qty": 5, "price": 3000.0, "product": "DELIVERY"
    })
    assert order.status_code == 200
    assert order.json()["status"] == "filled"

    ledger = client.get("/api/ledger").json()
    assert ledger["trade_count"] == 1
    assert ledger["fee_totals"]["total"] > 0

    halt_res = client.post("/halt")
    assert halt_res.status_code == 200
    assert halt_res.json()["status"] == "halted"

    blocked_order = client.post("/api/paper-order", json={
        "symbol": "TCS", "side": "BUY", "qty": 1, "price": 3000.0, "product": "DELIVERY"
    }).json()
    assert blocked_order["status"] == "rejected"

    resume_res = client.post("/resume")
    assert resume_res.status_code == 200
    assert resume_res.json()["status"] == "resumed"

    after_buy = client.get("/api/portfolio").json()
    assert [p["symbol"] for p in after_buy["positions"]] == ["TCS.NS"]
    assert after_buy["positions"][0]["qty"] == 5

    sell_res = client.post("/api/paper-order", json={
        "symbol": "TCS", "side": "SELL", "qty": 5, "price": 3020.0, "product": "DELIVERY"
    })
    assert sell_res.status_code == 200
    assert sell_res.json()["status"] == "filled"
    after_sell = client.get("/api/portfolio").json()
    assert after_sell["positions"] == []


def test_backtest_runs_swarm_presets_and_chat(monkeypatch, tmp_path):
    from src.tools import backtest as bt_mod
    from src.agent import loop as loop_mod

    monkeypatch.setattr(ws_mod, "RUNS_DIR", tmp_path)
    orig_store = bt_mod.RunStateStore
    monkeypatch.setattr(bt_mod, "RunStateStore", lambda: orig_store(runs_dir=str(tmp_path)))
    monkeypatch.setattr(loop_mod, "RunStateStore", lambda: orig_store(runs_dir=str(tmp_path)))

    tmp_db = tmp_path / "chat_test.db"
    monkeypatch.setattr(main_mod, "PaperEngine", lambda: PaperEngine(db_path=tmp_db))
    main_mod._halted = False

    client = TestClient(main_mod.app)
    bt = client.post("/api/backtest", json={
        "strategy": "momentum", "symbol": "RELIANCE", "period": "3mo", "product": "DELIVERY", "qty": 10
    })
    assert bt.status_code == 200
    bt_json = bt.json()
    assert bt_json["status"] == "ok"
    assert bt_json["run"]["metrics"]["symbol"] == "RELIANCE.NS"
    assert len(bt_json["run"]["equity"]) > 0

    runs = client.get("/api/runs?kind=backtest").json()
    assert len(runs["runs"]) >= 1

    presets = client.get("/api/swarm/presets-detail").json()
    assert "bull_bear_committee" in presets["presets"]

    chat_res = client.post("/chat", json={"message": "Analyze RELIANCE.NS"})
    assert chat_res.status_code == 200
    cjson = chat_res.json()
    assert cjson["status"] == "fallback"
    assert cjson["execution"]["status"] == "fallback"
    assert "content" in cjson
    assert "trace" in cjson


def test_nan_bars_stripped_from_cache_and_portfolio(monkeypatch, tmp_path):
    import json
    bad_cache = tmp_path / "bad_reliance.json"
    bad_cache.write_text(json.dumps({
        "symbol": "RELIANCE.NS",
        "period": "1mo",
        "interval": "1d",
        "last_close": float("nan"),
        "bars": [
            {"date": "2026-11-24", "open": 1350.0, "high": 1365.0, "low": 1345.0, "close": 1360.0, "volume": 1000},
            {"date": "2026-11-25", "open": float("nan"), "high": float("nan"), "low": float("nan"), "close": float("nan"), "volume": 500},
        ],
    }))
    monkeypatch.setattr(ws_mod, "CACHE_DIR", tmp_path)
    prices = ws_mod._latest_cached_prices(["RELIANCE.NS"])
    assert prices["RELIANCE.NS"] == 1360.0
    payload = ws_mod._find_cached_bars("RELIANCE.NS", "1mo", "1d")
    assert payload is not None
    assert len(payload["bars"]) == 1
    assert payload["last_close"] == 1360.0


def test_newer_1d_bar_merges_over_stale_multiday_cache(monkeypatch, tmp_path):
    import json
    import pandas as pd
    from src.tools import market as market_mod

    stale_1mo = tmp_path / "stale_1mo.json"
    stale_1mo.write_text(json.dumps({
        "symbol": "RELIANCE.NS",
        "period": "1mo",
        "interval": "1d",
        "bars": [
            {"date": "2026-11-23", "open": 1381.0, "high": 1390.0, "low": 1346.9, "close": 1351.0, "volume": 1000},
            {"date": "2026-11-25", "open": float("nan"), "high": float("nan"), "low": float("nan"), "close": float("nan"), "volume": 500},
        ],
    }))
    fresh_1d = tmp_path / "fresh_1d.json"
    fresh_1d.write_text(json.dumps({
        "symbol": "RELIANCE.NS",
        "period": "1d",
        "interval": "1d",
        "bars": [
            {"date": "2026-11-25", "open": 1359.8, "high": 1394.2, "low": 1357.0, "close": 1373.9, "volume": 18776265},
        ],
    }))
    monkeypatch.setattr(ws_mod, "CACHE_DIR", tmp_path)
    prices = ws_mod._latest_cached_prices(["RELIANCE.NS"])
    assert prices["RELIANCE.NS"] == 1373.9
    merged = ws_mod._find_cached_bars("RELIANCE.NS", "1mo", "1d")
    assert merged is not None
    assert merged["end_date"] == "2026-11-25"
    assert merged["last_close"] == 1373.9
    assert len(merged["bars"]) == 2

    class _FakeTicker:
        def history(self, period="1d", interval="1d"):
            return pd.DataFrame(
                [{"Open": 1359.8, "High": 1394.2, "Low": 1357.0, "Close": 1373.9, "Volume": 18776265}],
                index=pd.to_datetime(["2026-11-25"]),
            )

    patched = market_mod._patch_latest_daily_bar(
        _FakeTicker(),
        [{"date": "2026-11-23", "open": 1381.0, "high": 1390.0, "low": 1346.9, "close": 1351.0, "volume": 1000}],
    )
    assert patched[-1]["date"] == "2026-11-25"
    assert patched[-1]["close"] == 1373.9


def test_reset_summary_and_full_reset(monkeypatch, tmp_path):
    db_path = tmp_path / "paper_reset.db"
    runs_dir = tmp_path / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    run_sub = runs_dir / "20261126_010000_abc123"
    run_sub.mkdir()
    (run_sub / "metrics.json").write_text('{"symbol": "RELIANCE.NS"}')

    pe = PaperEngine(db_path=db_path)
    pe.place_order("RELIANCE.NS", "BUY", 10, 1373.9, product="DELIVERY")
    pe.halt()
    pe.conn.close()

    monkeypatch.setattr(ws_mod, "PaperEngine", lambda: PaperEngine(db_path=db_path))
    monkeypatch.setattr(ws_mod, "RUNS_DIR", runs_dir)

    client = TestClient(main_mod.app)

    root = client.get("/")
    assert root.status_code == 200
    assert "btn-open-reset-page" in root.text
    assert "reset-confirm-page" in root.text
    assert "reset-ack-checkbox" in root.text
    assert "btn-reset-confirm" in root.text
    assert "Strategy Backtest" in root.text
    assert "Market Time Machine" in root.text
    assert "fundamentals-strip" in root.text

    summary = client.get("/api/reset/summary")
    assert summary.status_code == 200
    sdata = summary.json()
    assert sdata["open_positions"] == 1
    assert sdata["trade_count"] == 1
    assert sdata["saved_runs"] == 1
    assert sdata["halted"] is True

    bad = client.post("/api/reset", json={"confirm": "WRONG"})
    assert bad.status_code == 400

    ok = client.post("/api/reset", json={"confirm": "RESET_ALL_DATA"})
    assert ok.status_code == 200
    rdata = ok.json()
    assert rdata["status"] == "reset_complete"
    assert rdata["cleared_positions"] == 1
    assert rdata["cleared_trades"] == 1
    assert rdata["cleared_runs"] == 1
    assert rdata["restored_capital"] == 1000000.0
    assert not run_sub.exists()

    after = client.get("/api/reset/summary").json()
    assert after["open_positions"] == 0
    assert after["trade_count"] == 0
    assert after["saved_runs"] == 0
    assert after["current_cash"] == 1000000.0
    assert after["halted"] is False


def test_backtest_small_capital_auto_size_and_skip_reason(monkeypatch, tmp_path):
    from src.tools import backtest as bt_mod
    orig_store = bt_mod.RunStateStore
    monkeypatch.setattr(ws_mod, "RUNS_DIR", tmp_path)
    monkeypatch.setattr(bt_mod, "RunStateStore", lambda: orig_store(runs_dir=str(tmp_path)))

    client = TestClient(main_mod.app)

    # Fixed qty=25 with small capital ₹10,000 cannot afford RELIANCE (~₹1,374/sh) -> records clear skip_reason
    fixed = client.post("/api/backtest", json={
        "strategy": "mean_reversion",
        "symbol": "RELIANCE",
        "period": "1y",
        "product": "DELIVERY",
        "capital": 10000.0,
        "qty": 25,
        "auto_size": False,
    })
    assert fixed.status_code == 200
    fmetrics = fixed.json()["run"]["metrics"]
    assert fmetrics["total_trades"] == 0
    assert fmetrics["skipped_insufficient_cash"] > 0
    assert "exceeding" in fmetrics["skip_reason"]

    # Auto-size enabled with ₹10,000 capital fits affordable shares (~7 shares) and executes real trades
    auto = client.post("/api/backtest", json={
        "strategy": "mean_reversion",
        "symbol": "RELIANCE",
        "period": "1y",
        "product": "DELIVERY",
        "capital": 10000.0,
        "qty": 25,
        "auto_size": True,
    })
    assert auto.status_code == 200
    arun = auto.json()["run"]
    assert arun["metrics"]["total_trades"] > 0
    assert int(arun["trades"][0]["qty"]) >= 1
    assert int(arun["trades"][0]["qty"]) < 25


def test_paper_trade_tool_rejects_nan_price_safely(monkeypatch, tmp_path):
    import json
    from src.tools import paper_trade as pt_mod
    from src.tools import market as mkt_mod
    from src.trading.paper_engine import PaperEngine

    db_path = tmp_path / "pt_nan.db"
    monkeypatch.setattr(pt_mod, "PaperEngine", lambda: PaperEngine(db_path=str(db_path)))
    monkeypatch.setattr(mkt_mod.MarketDataTool, "execute", lambda self, **kw: json.dumps({"error": "offline"}))

    tool = pt_mod.PaperTradeTool()
    res = json.loads(tool.execute(symbol="NONEXISTENT", side="BUY", qty=5, price=float("nan")))
    assert res["status"] == "rejected"
    assert "price" in res["reason"]


@pytest.mark.parametrize("extra,verified", [("", True), (" Risk cap 100000.", False)])
def test_swarm_tool_artifacts_enable_grounding_verified(monkeypatch, tmp_path, extra, verified):
    import json
    from src.agent import loop as loop_mod
    from src.core.state import RunStateStore
    from src.swarm import runtime as rt_mod
    from src.tools import market as mkt_mod

    swarm_runs = tmp_path / "live_swarm_runs"
    orig_store = RunStateStore
    monkeypatch.setattr(rt_mod, "RunStateStore", lambda: orig_store(runs_dir=str(swarm_runs)))
    monkeypatch.setattr(loop_mod, "RunStateStore", lambda: orig_store(runs_dir=str(swarm_runs)))
    monkeypatch.setattr(
        mkt_mod.MarketDataTool,
        "execute",
        lambda self, **kw: json.dumps({
            "symbol": "RELIANCE.NS",
            "period": "1mo",
            "last_close": 1373.9,
            "bars": [
                {"date": "2026-11-23", "open": 1381.0, "high": 1390.0, "low": 1346.9, "close": 1351.0, "volume": 100},
                {"date": "2026-11-25", "open": 1359.8, "high": 1394.2, "low": 1357.0, "close": 1373.9, "volume": 200},
            ],
        }),
    )

    class ToolUsingGateway:
        def stream_chat(self, messages, tools=None, **kw):
            has_tool_msg = any(m.get("role") == "tool" for m in messages)
            if tools and not has_tool_msg and any(t.get("function", {}).get("name") == "market_data" for t in tools):
                return {
                    "choices": [{"message": {
                        "content": "",
                        "tool_calls": [{"id": "t1", "type": "function", "function": {"name": "market_data", "arguments": '{"symbol":"RELIANCE.NS"}'}}],
                    }}],
                    "model": "test-llm",
                    "usage": {"total_tokens": 20, "prompt_tokens": 10, "completion_tokens": 10},
                }
            return {
                "choices": [{"message": {
                    "content": "RECOMMENDATION: BUY\nRELIANCE.NS closed at ₹1,373.90 on 2026-11-25 (+1.70%)." + extra,
                    "tool_calls": [],
                }}],
                "model": "test-llm",
                "usage": {"total_tokens": 30, "prompt_tokens": 15, "completion_tokens": 15},
            }

    monkeypatch.setattr(rt_mod.SwarmRuntime, "_get_gateway", lambda self: ToolUsingGateway())
    res = rt_mod.SwarmRuntime(
        "bull_bear_committee", "RELIANCE.NS", max_iterations=3, inter_worker_cooldown=0.0, worker_timeout=15.0
    ).start()
    assert res["grounding_verified"] is verified
    assert res["verdict"] == ("buy" if verified else "hold")


def test_stock_fundamentals_handles_timestamp_columns(monkeypatch, tmp_path):
    import json
    import pandas as pd
    import yfinance as yf
    from src.tools import stock_fundamentals as sf_mod

    monkeypatch.setattr(sf_mod, "CACHE_DIR", tmp_path)

    class FakeTicker:
        def __init__(self, sym):
            self.sym = sym
        @property
        def balance_sheet(self):
            return pd.DataFrame(
                [[1000.0, 900.0], [500.0, float("nan")]],
                index=["Total Debt", "Cash"],
                columns=pd.to_datetime(["2026-03-31", "2025-03-31"]),
            )
        @property
        def quarterly_financials(self):
            return self.balance_sheet

    monkeypatch.setattr(yf, "Ticker", FakeTicker)
    tool = sf_mod.StockFundamentalsTool()
    bs = json.loads(tool.execute(symbol="RELIANCE", section="balance_sheet"))
    assert "error" not in bs
    assert bs["columns"] == ["2026-03-31", "2025-03-31"]
    assert bs["data"]["2026-03-31"]["Total Debt"] == 1000.0
    assert bs["data"]["2025-03-31"]["Cash"] is None


def test_stale_cache_refreshes_live_prices_and_1d_ui_controls(monkeypatch, tmp_path):
    import json
    import os
    import time

    stale_file = tmp_path / "stale_reliance.json"
    stale_file.write_text(json.dumps({
        "symbol": "RELIANCE.NS",
        "period": "1mo",
        "interval": "1d",
        "bars": [{"date": "2026-11-25", "open": 1360.0, "high": 1390.0, "low": 1355.0, "close": 1373.9, "volume": 1000}],
    }))
    old_ts = time.time() - 7200
    os.utime(stale_file, (old_ts, old_ts))

    monkeypatch.setattr(ws_mod, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(
        ws_mod,
        "fetch_market_payload",
        lambda symbol, period="5d", interval="1d", refresh=False: {
            "symbol": "RELIANCE.NS",
            "summary": {"last_close": 1382.5},
        },
    )
    prices = ws_mod._latest_cached_prices(["RELIANCE.NS"])
    assert prices["RELIANCE.NS"] == 1382.5

    client = TestClient(main_mod.app)
    root = client.get("/")
    assert root.status_code == 200
    assert "no-store" in root.headers.get("cache-control", "")
    assert "btn-refresh-market" in root.text
    assert 'data-period="1d" data-interval="5m"' in root.text

    models_resp = client.get("/v1/models")
    assert models_resp.status_code == 200
    assert models_resp.json()["object"] == "list"
    assert len(models_resp.json()["data"]) >= 1

    monkeypatch.setattr(
        ws_mod,
        "fetch_market_payload",
        lambda symbol, period="6mo", interval="1d", refresh=False: {
            "symbol": symbol, "period": period, "interval": interval, "bars": [], "summary": {}
        },
    )
    mkt_1d = client.get("/api/market?symbol=RELIANCE.NS&period=1d")
    assert mkt_1d.status_code == 200
    assert mkt_1d.json()["interval"] == "5m"


def test_live_signal_endpoint_with_ai_agents_and_fallback(monkeypatch, tmp_path):
    import json
    from src.swarm import live_signal as ls_mod

    tmp_db = tmp_path / "live_sig.db"
    monkeypatch.setattr(ws_mod, "PaperEngine", lambda: PaperEngine(db_path=tmp_db))
    monkeypatch.setattr(
        ws_mod,
        "fetch_market_payload",
        lambda symbol, period="1d", interval="5m", refresh=True: {
            "symbol": "RELIANCE.NS",
            "period": period,
            "interval": interval,
            "source": "yfinance",
            "end_date": "2026-11-26 11:20",
            "bars": [
                {"date": "2026-11-26 11:10", "open": 1370.0, "high": 1374.0, "low": 1369.0, "close": 1373.0, "volume": 10000},
                {"date": "2026-11-26 11:15", "open": 1373.0, "high": 1378.0, "low": 1372.0, "close": 1377.5, "volume": 12000},
            ],
            "summary": {
                "last_close": 1377.5,
                "prev_close": 1373.9,
                "day_change": 3.6,
                "day_change_pct": 0.26,
                "period_change_pct": 1.15,
                "period_high": 1378.0,
                "period_low": 1369.0,
                "latest_rsi14": 61.5,
                "latest_sma20": 1371.0,
                "latest_sma50": 1365.0,
                "avg_volume": 11000,
                "last_volume": 12000,
            },
        },
    )

    class FakeLiveAiGateway:
        providers = []

        def chat(self, messages, tools=None, stream=False, **kw):
            sys_txt = messages[0]["content"]
            if "Portfolio Manager" in sys_txt:
                payload = {
                    "verdict": "buy",
                    "confidence": 78,
                    "stop_loss": 1369.0,
                    "target_price": 1378.0,
                    "suggested_qty": 72,
                    "rationale": "Both agents bullish at 1377.5 above SMA20 1371.0.",
                    "risks": "Watch 1369.0 support.",
                }
            elif "Technical" in sys_txt:
                payload = {"stance": "buy", "score": 68, "summary": "Price 1377.5 above SMA20 1371.0 with RSI 61.5."}
            else:
                payload = {"stance": "buy", "score": 55, "summary": "Target 1610.0 offers upside within 10% cap."}
            return {
                "choices": [{"message": {"content": json.dumps(payload), "tool_calls": []}}],
                "model": "test-live-ai",
            }

    monkeypatch.setattr(ls_mod, "FreeTierGateway", lambda **kw: FakeLiveAiGateway())
    # Set fake provider with key so FreeTierGateway check passes in evaluate_live_signal
    FakeLiveAiGateway.providers = [type("P", (), {"api_key": "k"})()]

    client = TestClient(main_mod.app)
    root = client.get("/")
    assert "live-signal-panel" in root.text
    assert "btn-live-signal" in root.text
    assert "sidebar-chat-new" in root.text
    assert "sidebar-recent-chats" in root.text
    assert "bt-benchmark-toggle" in root.text
    assert "verdict-metrics-strip" in root.text
    assert "btn-ask-react" in root.text
    assert "ticket-balance-strip" in root.text
    assert "ticket-calc-card" in root.text
    assert "ticket-cash-val" in root.text
    assert "calc-result-val" in root.text

    resp = client.post("/api/live-signal", json={"symbol": "RELIANCE.NS", "period": "1d", "interval": "5m"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["verdict"] == "buy"
    assert data["mode"] == "live_ai"
    assert data["confidence"] == 78
    assert len(data["agents"]) == 3
    assert data["grounding"]["verified"] is True

    # Also verify quantitative fallback works cleanly when no AI keys exist
    fb = ls_mod.evaluate_live_signal(
        market_payload=ws_mod.fetch_market_payload("RELIANCE.NS"),
        gateway=None,
    )
    assert fb["verdict"] in ("buy", "sell", "hold")
    assert fb["mode"] == "quantitative_fallback"
    assert len(fb["agents"]) == 3



def test_delisted_hdfc_migration_and_universal_symbol_search(tmp_path):
    import sqlite3

    db_path = tmp_path / "legacy_hdfc.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE account (id INTEGER PRIMARY KEY, capital REAL, cash REAL)")
    conn.execute("CREATE TABLE positions (symbol TEXT, qty REAL, avg_price REAL, product TEXT)")
    conn.execute("CREATE TABLE trades (symbol TEXT, side TEXT, qty REAL, price REAL, product TEXT, fees TEXT, ts TEXT)")
    conn.execute("CREATE TABLE audit (event TEXT, detail TEXT, ts TEXT)")
    conn.execute("CREATE TABLE controls (key TEXT PRIMARY KEY, value TEXT)")
    conn.execute("INSERT INTO account (id, capital, cash) VALUES (1, 1000000.0, 984992.5)")
    conn.execute("INSERT INTO positions (symbol, qty, avg_price, product) VALUES ('HDFC.NS', 10, 1500.75, 'DELIVERY')")
    conn.execute("INSERT INTO trades (symbol, side, qty, price, product, fees, ts) VALUES ('HDFC.NS', 'BUY', 10, 1500.75, 'DELIVERY', '{}', '2026-11-25T12:00:00')")
    conn.commit()
    conn.close()

    pe = PaperEngine(db_path=db_path)
    try:
        assert pe.get_positions() == []
        assert pe.get_cash() == 1000000.0
        assert pe.conn.execute("SELECT COUNT(*) FROM trades").fetchone()[0] == 0
        audit = pe.get_audit_log()
        assert any(a["event"] == "MIGRATION" for a in audit)
    finally:
        pe.conn.close()

    # Idempotent second run
    pe2 = PaperEngine(db_path=db_path)
    try:
        assert pe2.get_cash() == 1000000.0
    finally:
        pe2.conn.close()

    client = TestClient(main_mod.app)
    root = client.get("/")
    assert root.status_code == 200
    assert "view-research" in root.text
    assert "view-trading" in root.text
    assert "mode-switcher" not in root.text
    assert "btn-theme-toggle" in root.text
    assert "symbol-search-dropdown" in root.text
    assert "active-hero-quote" in root.text
    assert "hero-live-price" in root.text
    assert "hero-day-change" in root.text
    assert "analytical-deck" in root.text
    assert "period-pill-slider" in root.text
    assert "audit-pill-slider" in root.text

    hdfc_search = client.get("/api/symbols/search?q=hdfc&remote=false").json()
    assert hdfc_search["guidance"] is not None
    assert "HDFCBANK.NS" in hdfc_search["guidance"]
    assert any(r["symbol"] == "HDFCBANK.NS" for r in hdfc_search["results"])

    aapl_search = client.get("/api/symbols/search?q=aapl&remote=false").json()
    assert any(r["symbol"] == "AAPL" for r in aapl_search["results"])

    idx_search = client.get("/api/symbols/search?q=^nsei&remote=false").json()
    assert any(r["symbol"] == "^NSEI" for r in idx_search["results"])

    bse_search = client.get("/api/symbols/search?q=500325&remote=false").json()
    assert any("500325" in r["name"] or r["symbol"] == "RELIANCE.BO" for r in bse_search["results"])

    from src.trading.symbols import resolve_bse_alias
    assert resolve_bse_alias("500180.BO") == "HDFCBANK.BO"
    assert resolve_bse_alias("500180") == "HDFCBANK.BO"
    assert resolve_bse_alias("500325.BO") == "RELIANCE.BO"

    bad_mkt = client.get("/api/market?symbol=HDFC.NS").json()
    assert bad_mkt["source"] == "unavailable"
    assert "HDFCBANK.NS" in bad_mkt["error"]


def test_market_fallback_reports_actual_interval_and_clean_dates(monkeypatch, tmp_path):
    import json
    from src.workstation import market_service

    monkeypatch.setattr(ws_mod, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(market_service.MarketDataTool, "execute", lambda *a, **kw: '{"error":"offline"}')
    bars = [
        {"date": "2026-11-22", "close": None},
        {"date": "2026-11-23", "open": 10, "high": 12, "low": 9, "close": 11},
        {"date": "2026-11-24", "open": 11, "high": 13, "low": 9, "close": 12},
        {"date": "2026-11-25", "close": None},
    ]
    (tmp_path / "daily.json").write_text(json.dumps({
        "symbol": "RELIANCE.NS", "period": "1mo", "bars": bars,
    }))
    result = market_service.fetch_market_payload("RELIANCE.NS", period="1d", interval="5m")
    assert result["interval"] == "1d"
    assert result["source"] == "disk_cache_sliced"
    assert result["dropped_bars"] == 2
    assert result["start_date"] == "2026-11-23"
    assert result["end_date"] == "2026-11-24"
    assert result["summary"]["latest_rsi14"] is None
