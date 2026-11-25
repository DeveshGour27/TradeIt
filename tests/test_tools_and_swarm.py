"""Offline regression tests for backtest sandbox, market_data period, and swarm runtime."""
import json, tempfile, threading, time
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
