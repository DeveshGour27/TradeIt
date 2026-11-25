"""Offline regression tests for backtest sandbox, market_data period, and swarm runtime."""
import json
import tempfile
import threading
import time
from pathlib import Path
import pandas as pd
import numpy as np

from src.tools.backtest import BacktestTool
from src.tools.market import MarketDataTool, normalize_period
from src.swarm.runtime import SwarmRuntime
from src.swarm.worker import run_role


def test_backtest_sandbox_writes_metrics_json():
    code = """
import pandas as pd, numpy as np
closes = pd.Series(np.linspace(3800, 4100, 60))
ret = round((closes.iloc[-1] / closes.iloc[0] - 1) * 100, 2)
save_artifacts(
    trades_df=[{"symbol": "TCS.NS", "side": "BUY", "price": float(closes.iloc[0])}],
    metrics_dict={"symbol": "TCS.NS", "period": "1y", "total_return_pct": ret},
)
print("OK", ret)
"""
    res = json.loads(BacktestTool().execute(code=code, timeout=30))
    assert res["status"] == "ok", res
    assert res["returncode"] == 0
    assert "metrics.json" in res["artifacts"]
    metrics = json.loads(res["artifacts"]["metrics.json"])
    assert metrics["symbol"] == "TCS.NS"
    assert metrics["total_return_pct"] > 0


def test_backtest_sandbox_handles_numpy_scalars_nan_and_no_print():
    code = """
import json, numpy as np
metrics = {
    "profitable": np.bool_(True),
    "num_trades": np.int64(4),
    "sharpe": np.float64(1.25),
    "nan_val": np.float64("nan"),
    "inf_val": float("inf"),
}
save_artifacts(metrics_dict=metrics)
# Verify json.dumps inside sandbox also handles numpy scalars & NaN/Inf cleanly
dumped = json.dumps(metrics, indent=2)
assert "true" in dumped
"""
    res = json.loads(BacktestTool().execute(code=code, timeout=30))
    assert res["status"] == "ok", res
    assert res["returncode"] == 0
    saved = json.loads(res["artifacts"]["metrics.json"])
    assert saved["profitable"] is True
    assert saved["num_trades"] == 4
    assert saved["sharpe"] == 1.25
    assert saved["nan_val"] is None
    assert saved["inf_val"] is None


def test_normalize_period_aliases():
    assert normalize_period("2w") == "1mo"
    assert normalize_period("14d") == "1mo"
    assert normalize_period("1w") == "5d"
    assert normalize_period("2y") == "2y"
    assert normalize_period("weird_value") == "1y"


def test_market_data_respects_period_and_cache_keys(monkeypatch, tmp_path):
    from src.tools import market as market_mod
    monkeypatch.setattr(market_mod, "CACHE_DIR", tmp_path)

    class FakeTicker:
        def __init__(self, sym):
            self.sym = sym
        def history(self, period="1mo", interval="1d"):
            n = 480 if period == "2y" else 22
            idx = pd.date_range("2025-01-01", periods=n, freq="B")
            return pd.DataFrame({
                "Open": np.full(n, 100.0),
                "High": np.full(n, 105.0),
                "Low": np.full(n, 98.0),
                "Close": np.linspace(100.0, 120.0, n),
                "Volume": np.full(n, 10000),
            }, index=idx)

    import yfinance as yf
    monkeypatch.setattr(yf, "Ticker", FakeTicker)

    tool = MarketDataTool()
    r_2y = json.loads(tool.execute(symbol="TCS.NS", period="2y"))
    r_1mo = json.loads(tool.execute(symbol="TCS.NS", period="2w"))

    assert r_2y["period"] == "2y"
    assert r_2y["bar_count"] == 480
    assert len(r_2y["bars"]) == 480
    assert r_1mo["period"] == "1mo"
    assert r_1mo["bar_count"] == 22


def test_swarm_verdict_matches_structured_recommendation():
    rt = SwarmRuntime("bull_bear_committee", "RELIANCE.NS")
    report = (
        "**recommendation**: buy\n"
        "**position_size**: ₹100,000\n"
        "**key_risks**: Bear case warns of margin pressure and potential sell-off on crude spike.\n"
    )
    assert rt._extract_verdict(report) == "buy"
    assert rt._extract_verdict('{"recommendation": "SELL", "rationale": "Avoid buy"}') == "sell"
    assert rt._extract_verdict("RECOMMENDATION: HOLD\nCould buy or sell later.") == "hold"


def test_run_role_stops_promptly_on_cancel():
    class SlowGateway:
        def stream_chat(self, messages, tools=None, **kw):
            time.sleep(0.3)
            return {
                "choices": [{"message": {"content": "Slow reply", "tool_calls": []}}],
                "model": "mock",
                "usage": {"total_tokens": 5, "prompt_tokens": 3, "completion_tokens": 2},
            }

    cancel = threading.Event()
    threading.Timer(0.1, cancel.set).start()
    t0 = time.monotonic()
    res = run_role(
        worker_id="bull",
        role_name="bull",
        system_prompt="Bull",
        tool_names=[],
        target_msg="Analyze RELIANCE.NS",
        gateway=SlowGateway(),
        max_iterations=4,
        cancel_event=cancel,
        base_run_dir=Path(tempfile.mkdtemp()),
        worker_timeout=10.0,
    )
    elapsed = time.monotonic() - t0
    assert elapsed < 2.0
    assert res.timed_out is False


def test_ast_scrubber_allows_indian_fees_and_blocks_unsafe():
    from src.core.sandbox import scrub
    safe_code = """
import yfinance, pandas, numpy, json, math, datetime, statistics
from indian_fees import compute_fees
from src.trading.indian_fees import FeeBreakdown
from strategies.momentum import run_backtest
"""
    assert scrub(safe_code) == []

    unsafe_code = """
import os, subprocess
from src.trading.paper_engine import PaperEngine
open("secret.txt", "w")
eval("1+1")
"""
    violations = scrub(unsafe_code)
    assert any("os" in v for v in violations)
    assert any("subprocess" in v for v in violations)
    assert any("paper_engine" in v for v in violations)
    assert any("open" in v for v in violations)
    assert any("eval" in v for v in violations)


def test_backtest_with_indian_fees_writes_all_artifacts():
    code = """
import pandas as pd
from indian_fees import compute_fees
fb_buy = compute_fees(10, 3800.0, "BUY", "DELIVERY")
fb_sell = compute_fees(10, 4000.0, "SELL", "DELIVERY")
trades = [
    {"side": "BUY", "price": 3800.0, "fees": fb_buy.total},
    {"side": "SELL", "price": 4000.0, "fees": fb_sell.total},
]
equity = [{"day": 1, "equity": 100000.0}, {"day": 2, "equity": 102000.0 - fb_buy.total - fb_sell.total}]
metrics = {"symbol": "TCS.NS", "net_pnl": round(2000.0 - fb_buy.total - fb_sell.total, 2)}
save_artifacts(trades_df=trades, equity_df=equity, metrics_dict=metrics)
"""
    res = json.loads(BacktestTool().execute(code=code, timeout=30))
    assert res["status"] == "ok", res
    for art in ("trades.csv", "equity.csv", "metrics.json"):
        assert art in res["artifacts"]


def test_sqlite_store_and_context_compaction():
    from src.memory.sqlite_store import SQLiteStore
    from src.agent.loop import AgentLoop, MockGateway
    from src.tools.base import ToolCatalog

    db_path = Path(tempfile.mkdtemp()) / "vibe_test.db"
    store = SQLiteStore(db_path=db_path)
    store.create_session("s1", "Audit")
    store.add_message("s1", "user", "hello")
    store.save_strategy("st1", "sma", "code", {"sharpe": 1.2})
    assert len(store.get_messages("s1")) == 1

    loop = AgentLoop(ToolCatalog(), MockGateway(), max_iterations=4)
    msgs = [{"role": "system", "content": "sys"}]
    for i in range(8):
        msgs.append({"role": "tool", "tool_call_id": f"c{i}", "content": "x" * 350})
    msgs.append({"role": "assistant", "content": "y" * 1500})
    loop._compact(msgs)
    assert "[pruned]" in msgs[1]["content"]
    assert "[collapsed]" in msgs[-1]["content"]


def test_swarm_checkpoints_and_all_three_presets(monkeypatch, tmp_path):
    from src.swarm.checkpoint import (
        persist_role_report, resume_from_checkpoint,
        clear_stale_artifacts, build_swarm_manifest,
    )
    from src.swarm import runtime as rt_mod
    from src.agent import loop as loop_mod
    from src.agent.loop import MockGateway
    from src.core.state import RunStateStore

    swarm_runs = tmp_path / "swarm_runs"
    orig_store = RunStateStore
    monkeypatch.setattr(rt_mod, "RunStateStore", lambda: orig_store(runs_dir=str(swarm_runs)))
    monkeypatch.setattr(loop_mod, "RunStateStore", lambda: orig_store(runs_dir=str(swarm_runs)))

    cp_dir = tmp_path / "cp"
    cp_dir.mkdir()
    persist_role_report(cp_dir, "bull", "BUY RELIANCE", 2, {"total_tokens": 50}, [])
    persist_role_report(cp_dir, "bear", "SELL risk noted", 2, {"total_tokens": 50}, [])
    ok, states = resume_from_checkpoint(cp_dir, ["bull", "bear"])
    assert ok is True and "bull" in states and "bear" in states
    build_swarm_manifest(cp_dir, "bull_bear_committee", "RELIANCE.NS", "IN", ["bull", "bear"])
    assert (cp_dir / "swarm_manifest.json").exists()
    clear_stale_artifacts(cp_dir)
    assert not (cp_dir / "bull_checkpoint.json").exists()

    monkeypatch.setattr(rt_mod.SwarmRuntime, "_get_gateway", lambda self: MockGateway())
    for preset in ("bull_bear_committee", "quant_research", "risk_audit"):
        events = []
        res = rt_mod.SwarmRuntime(
            preset, "RELIANCE.NS", max_iterations=2,
            inter_worker_cooldown=0.0, worker_timeout=15.0,
            event_callback=lambda et, ed: events.append((et, ed)),
        ).start()
        starts = [ed for et, ed in events if et == "worker_start"]
        dones = [ed for et, ed in events if et == "worker_done"]
        assert len(starts) == len(res["roles"])
        assert len(dones) == len(res["roles"])
        assert res["verdict"] in ("buy", "hold", "sell")
        assert res["grounding_verified"] is False  # fail-closed when no artifacts exist

