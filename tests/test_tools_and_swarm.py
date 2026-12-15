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


def test_market_data_intraday_timestamps_and_live_fast_info_patch(monkeypatch, tmp_path):
    from datetime import datetime
    from src.tools import market as market_mod
    monkeypatch.setattr(market_mod, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(market_mod, "_is_nse_live_hours", lambda: True)

    today_str = datetime.now(market_mod.IST).date().isoformat()

    class LiveFakeTicker:
        def __init__(self, sym):
            self.sym = sym
            self.fast_info = {"lastPrice": 1378.45}

        def history(self, period="1mo", interval="1d"):
            if interval == "5m":
                idx = pd.date_range(f"{today_str} 09:15", periods=4, freq="5min", tz="Asia/Kolkata")
                return pd.DataFrame({
                    "Open": [1370.0, 1372.0, 1374.0, 1376.0],
                    "High": [1373.0, 1375.0, 1377.0, 1379.0],
                    "Low": [1369.0, 1371.0, 1373.0, 1375.0],
                    "Close": [1372.0, 1374.0, 1376.0, 1378.45],
                    "Volume": [1000, 1100, 1200, 1300],
                }, index=idx)
            if interval == "1m":
                idx = pd.date_range(f"{today_str} 10:38", periods=2, freq="1min", tz="Asia/Kolkata")
                return pd.DataFrame({
                    "Open": [1375.0, 1376.0],
                    "High": [1377.0, 1378.0],
                    "Low": [1374.5, 1375.5],
                    "Close": [1376.5, 1377.9],
                    "Volume": [500, 600],
                }, index=idx)
            if period == "1d":
                idx = pd.to_datetime([today_str])
                return pd.DataFrame({
                    "Open": [1371.1], "High": [1375.3], "Low": [1361.8], "Close": [1373.9], "Volume": [4000000],
                }, index=idx)
            idx = pd.to_datetime(["2026-11-25", today_str])
            return pd.DataFrame({
                "Open": [1359.8, 1371.1], "High": [1394.2, 1375.3],
                "Low": [1357.0, 1361.8], "Close": [1373.9, 1373.9], "Volume": [18000000, 4000000],
            }, index=idx)

    import yfinance as yf
    monkeypatch.setattr(yf, "Ticker", LiveFakeTicker)

    tool = MarketDataTool()
    daily = json.loads(tool.execute(symbol="RELIANCE.NS", period="6mo", interval="1d", force_refresh=True))
    assert daily["end_date"] == today_str
    assert daily["last_close"] == 1378.45
    assert daily["bars"][-1]["high"] == 1378.45

    intraday = json.loads(tool.execute(symbol="RELIANCE.NS", period="1d", interval="5m", force_refresh=True))
    assert intraday["bar_count"] == 4
    assert intraday["bars"][0]["date"] != intraday["bars"][1]["date"]
    assert ":" in intraday["bars"][-1]["date"]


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
        assert "No tool outputs were produced" not in res["pm_report"]


def test_swarm_pm_synthesis_mock_fallback_and_sequential_handoff(monkeypatch, tmp_path):
    """Verify PM synthesis never emits 'No tool outputs were produced' on Mock fallback,
    role-scoped deferred tools are preloaded, and sequential workers receive upstream handoff + artifact paths."""
    from src.agent import loop as loop_mod
    from src.agent.loop import MockGateway
    from src.core.state import RunStateStore
    from src.swarm import runtime as rt_mod
    from src.swarm.checkpoint import build_swarm_manifest
    from src.swarm.worker import build_scoped_catalog
    from src.tools import paper_trade as pt_mod

    # 1. Role-scoped catalog preloads allowlisted deferred tools without needing load_tools
    ro_cat = build_scoped_catalog(["read_file", "write_file", "load_skill"])
    ro_schema_names = {s["function"]["name"] for s in ro_cat.schemas()}
    assert {"read_file", "load_skill"}.issubset(ro_schema_names)
    assert "write_file" not in ro_cat.tool_names
    assert "load_tools" not in ro_schema_names

    # 2. Structured verdict preserved in swarm_manifest.json even when both buy/sell words appear
    manifest_dir = tmp_path / "manifest_test"
    manifest_dir.mkdir()
    (manifest_dir / "answer.md").write_text(
        "RECOMMENDATION: BUY\nKey risks: Bull wants to buy; bear warns to sell on macro shock."
    )
    build_swarm_manifest(manifest_dir, "bull_bear_committee", "INFY.NS", "IN", ["bull", "bear", "pm_synthesizer"])
    saved_manifest = json.loads((manifest_dir / "swarm_manifest.json").read_text())
    assert saved_manifest["verdict"] == "buy"

    # 3. Real analysts + MockGateway PM fallback must synthesize analyst reports (not 'No tool outputs were produced')
    swarm_runs = tmp_path / "handoff_runs"
    orig_store = RunStateStore
    monkeypatch.setattr(rt_mod, "RunStateStore", lambda: orig_store(runs_dir=str(swarm_runs)))
    monkeypatch.setattr(loop_mod, "RunStateStore", lambda: orig_store(runs_dir=str(swarm_runs)))
    monkeypatch.setattr(
        pt_mod.PaperAuditLogTool,
        "execute",
        lambda self, **kw: json.dumps({"count": 1, "entries": [{"event": "ORDER", "symbol": "INFY.NS", "detail": {"fees": {"stt": 18.0}}}]}),
    )

    seen_prompts = {}

    class AnalystRealPmMockGateway:
        def __init__(self):
            self._mock = MockGateway()

        def stream_chat(self, messages, tools=None, **kw):
            sys_txt = messages[0]["content"]
            usr_txt = next((m["content"] for m in messages if m["role"] == "user"), "")
            if "Role: portfolio_auditor" in usr_txt:
                has_tool = any(m.get("role") == "tool" for m in messages)
                if tools and not has_tool:
                    return {
                        "choices": [{"message": {
                            "content": "",
                            "tool_calls": [{"id": "pa_1", "type": "function", "function": {"name": "paper_audit_log", "arguments": "{}"}}],
                        }}],
                        "model": "test-llm",
                        "usage": {"total_tokens": 20, "prompt_tokens": 10, "completion_tokens": 10},
                    }
                return {
                    "choices": [{"message": {"content": "Portfolio audit complete: INFY.NS compliant, STT 18.0 INR.", "tool_calls": []}}],
                    "model": "test-llm",
                    "usage": {"total_tokens": 30, "prompt_tokens": 15, "completion_tokens": 15},
                }
            if "Role: risk_officer" in usr_txt:
                seen_prompts["risk_officer_user"] = usr_txt
                seen_prompts["risk_officer_sys"] = sys_txt
                seen_prompts["risk_officer_tools"] = [t["function"]["name"] for t in (tools or [])]
                return {
                    "choices": [{"message": {"content": "RECOMMENDATION: HOLD\nRisk Officer reviewed audit_log.json (STT 18.0 INR).", "tool_calls": []}}],
                    "model": "test-llm",
                    "usage": {"total_tokens": 25, "prompt_tokens": 15, "completion_tokens": 10},
                }
            # Simulate PM/reporter hitting 429/timeout and falling back to MockGateway
            seen_prompts["pm_messages"] = list(messages)
            return self._mock.chat(messages, tools=tools, **kw)

    monkeypatch.setattr(rt_mod.SwarmRuntime, "_get_gateway", lambda self: AnalystRealPmMockGateway())
    res = rt_mod.SwarmRuntime(
        "risk_audit", "INFY.NS", max_iterations=4, private=True,
        inter_worker_cooldown=0.0, worker_timeout=15.0,
    ).start()

    assert "UPSTREAM EVIDENCE HANDOFF" in seen_prompts["risk_officer_user"]
    assert "audit_log.json" in seen_prompts["risk_officer_user"]
    assert "read_file" in seen_prompts["risk_officer_tools"]
    assert "Available tools:" in seen_prompts["risk_officer_sys"]
    assert not any("Tool budget reached" in m.get("content", "") for m in seen_prompts["pm_messages"])
    assert "No tool outputs were produced" not in res["pm_report"]
    assert "PORTFOLIO_AUDITOR" in res["pm_report"]
    assert "RISK_OFFICER" in res["pm_report"]


