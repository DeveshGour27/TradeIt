"""Tests for the Conversational Strategy Builder & Analyst feature."""
from fastapi.testclient import TestClient

from src import api_workstation as ws_mod
from src import main as main_mod
from src.swarm import runtime as swarm_rt
from src.trading import strategy_builder as sb_mod


def test_strategy_builder_multi_turn_save_backtest_and_grounded_analysis(monkeypatch, tmp_path):
    strat_dir = tmp_path / "strategies"
    presets_dir = tmp_path / "presets"
    runs_dir = tmp_path / "runs"
    strat_dir.mkdir()
    presets_dir.mkdir()
    runs_dir.mkdir()

    monkeypatch.setattr(sb_mod, "STRATEGIES_DIR", strat_dir)
    monkeypatch.setattr(sb_mod, "CUSTOM_REGISTRY_PATH", strat_dir / "custom_registry.json")
    monkeypatch.setattr(sb_mod, "SWARM_PRESETS_DIR", presets_dir)
    monkeypatch.setattr(sb_mod, "THREADS_DB_PATH", tmp_path / "builder_threads.db")
    monkeypatch.setattr(sb_mod, "_SESSIONS", {})
    monkeypatch.setattr(ws_mod, "RUNS_DIR", runs_dir)

    from src.tools import backtest as bt_mod
    orig_store = bt_mod.RunStateStore
    monkeypatch.setattr(bt_mod, "RunStateStore", lambda: orig_store(runs_dir=str(runs_dir)))

    # Isolate PRESETS dict so saved test preset doesn't leak across tests
    monkeypatch.setattr(swarm_rt, "PRESETS", dict(swarm_rt.PRESETS))
    monkeypatch.setattr(ws_mod, "PRESETS", swarm_rt.PRESETS)

    client = TestClient(main_mod.app)
    root = client.get("/")
    assert root.status_code == 200
    for marker in ("sidebar-chat-new", "sidebar-recent-chats", "view-assistant", "assistant-chat-form"):
        assert marker in root.text

    # 1. Underspecified prompt triggers starter draft + clarifying questions
    r0 = client.post("/api/strategy-builder/chat", json={
        "session_id": "test_sb_1",
        "message": "Make momentum strategy",
        "symbol": "RELIANCE.NS",
    })
    assert r0.status_code == 200
    assert "Clarifying Questions" in r0.json()["reply"]

    # 2. Create Bull vs Bear momentum strategy with RSI pullback, 50-DMA & 2% SL
    r1 = client.post("/api/strategy-builder/chat", json={
        "session_id": "test_sb_2",
        "message": "Create a Bull vs. Bear momentum strategy for NSE stocks using RSI pullback and 50-DMA trend filter, with a 2% stop-loss",
        "symbol": "RELIANCE.NS",
    })
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["draft"]["kind"] == "hybrid"
    assert d1["draft"]["ast_safe"] is True
    assert d1["draft"]["rules"]["sma_trend"] == 50
    assert d1["draft"]["rules"]["stop_loss_pct"] == 2.0
    assert [r["name"] for r in d1["draft"]["roles"]] == ["bull", "bear", "pm_synthesizer"]

    # 3. Multi-turn refinement preserves context & updates SL + bear prompt
    r2 = client.post("/api/strategy-builder/chat", json={
        "session_id": "test_sb_2",
        "message": "Tighten the stop-loss to 1.5% and make the bear side check debt and valuation first",
        "symbol": "RELIANCE.NS",
    })
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2["draft"]["rules"]["stop_loss_pct"] == 1.5
    bear_role = [r for r in d2["draft"]["roles"] if r["name"] == "bear"][0]
    assert "debt" in bear_role["system_prompt"].lower()
    assert "valuation" in bear_role["system_prompt"].lower()

    # 4. Save finalized hybrid strategy & committee preset
    save_res = client.post("/api/strategy-builder/save", json={
        "session_id": "test_sb_2",
        "draft": d2["draft"],
    })
    assert save_res.status_code == 200
    saved = save_res.json()
    slug = saved["slug"]
    assert (strat_dir / f"{slug}.py").exists()
    assert (presets_dir / f"{slug}.yaml").exists()
    assert slug in saved["strategies"]
    assert slug in swarm_rt.PRESETS

    # 5. Execute saved custom strategy via Time-Machine /api/backtest
    bt_res = client.post("/api/backtest", json={
        "strategy": slug,
        "symbol": "RELIANCE.NS",
        "period": "6mo",
        "product": "DELIVERY",
        "capital": 100000,
        "auto_size": True,
    })
    assert bt_res.status_code == 200
    bt_json = bt_res.json()
    assert bt_json["status"] == "ok"

    # 6. Multi-turn conversational test on INFY.NS + grounded analytical follow-ups
    r3 = client.post("/api/strategy-builder/chat", json={
        "session_id": "test_sb_2",
        "message": "Test that on INFY.NS for 1y",
        "symbol": "RELIANCE.NS",
    })
    assert r3.status_code == 200
    d3 = r3.json()
    assert d3["intent"] == "run_test"
    assert d3["run"]["metrics"]["symbol"] == "INFY.NS"
    assert d3["grounding"]["verified"] is True

    for q in (
        "Why did this strategy lose money during sideways markets?",
        "How much do Indian statutory fees and slippage eat into its profits?",
        "Compare this against a simple Buy & Hold on the active symbol.",
    ):
        ans = client.post("/api/strategy-builder/chat", json={
            "session_id": "test_sb_2",
            "message": q,
            "symbol": "INFY.NS",
        })
        assert ans.status_code == 200
        body = ans.json()
        assert body["intent"] == "analyze"
        assert body["grounding"]["verified"] is True


def test_strategy_builder_per_thread_persistence_and_revisit(monkeypatch, tmp_path):
    strat_dir = tmp_path / "strategies"
    presets_dir = tmp_path / "presets"
    runs_dir = tmp_path / "runs"
    strat_dir.mkdir()
    presets_dir.mkdir()
    runs_dir.mkdir()

    monkeypatch.setattr(sb_mod, "STRATEGIES_DIR", strat_dir)
    monkeypatch.setattr(sb_mod, "CUSTOM_REGISTRY_PATH", strat_dir / "custom_registry.json")
    monkeypatch.setattr(sb_mod, "SWARM_PRESETS_DIR", presets_dir)
    monkeypatch.setattr(sb_mod, "THREADS_DB_PATH", tmp_path / "threads.db")
    monkeypatch.setattr(sb_mod, "_SESSIONS", {})
    monkeypatch.setattr(ws_mod, "RUNS_DIR", runs_dir)

    from src.tools import backtest as bt_mod
    orig_store = bt_mod.RunStateStore
    monkeypatch.setattr(bt_mod, "RunStateStore", lambda: orig_store(runs_dir=str(runs_dir)))

    client = TestClient(main_mod.app)

    # Create Thread A (RSI + 2% SL)
    ta = client.post("/api/strategy-builder/chat", json={
        "session_id": "thread_alpha",
        "message": "Create an RSI pullback 50-DMA momentum strategy with 2% stop-loss",
        "symbol": "RELIANCE.NS",
    })
    assert ta.status_code == 200
    assert ta.json()["draft"]["rules"]["stop_loss_pct"] == 2.0

    # Create Thread B (2x Vol + 20D Breakout)
    tb = client.post("/api/strategy-builder/chat", json={
        "session_id": "thread_beta",
        "message": "Add a custom strategy that buys when volume spikes 2x and price closes above 20-day high",
        "symbol": "TCS.NS",
    })
    assert tb.status_code == 200
    assert tb.json()["draft"]["rules"]["entry_mode"] == "volume_breakout"

    # Simulate server restart by clearing in-memory _SESSIONS cache
    sb_mod._SESSIONS.clear()

    # List threads -> both persist in SQLite
    listed = client.get("/api/strategy-builder/threads").json()["threads"]
    ids = [t["session_id"] for t in listed]
    assert "thread_alpha" in ids and "thread_beta" in ids

    # Revisit Thread A -> restores messages, draft, and context cleanly
    revisit = client.get("/api/strategy-builder/threads/thread_alpha")
    assert revisit.status_code == 200
    rdata = revisit.json()
    assert len(rdata["messages"]) == 2
    assert rdata["draft"]["rules"]["stop_loss_pct"] == 2.0
    assert rdata["symbol"] == "RELIANCE.NS"

    # Continue chatting in revisited Thread A -> refines Thread A's draft without touching Thread B
    ref = client.post("/api/strategy-builder/chat", json={
        "session_id": "thread_alpha",
        "message": "Tighten the stop-loss to 1.25%",
        "symbol": "RELIANCE.NS",
    })
    assert ref.status_code == 200
    assert ref.json()["draft"]["rules"]["stop_loss_pct"] == 1.25
    assert client.get("/api/strategy-builder/threads/thread_beta").json()["draft"]["rules"]["entry_mode"] == "volume_breakout"

    # Rename and delete Thread B
    ren = client.patch("/api/strategy-builder/threads/thread_beta", json={"title": "TCS Volume Breakout"})
    assert ren.status_code == 200
    assert ren.json()["title"] == "TCS Volume Breakout"
    dlt = client.delete("/api/strategy-builder/threads/thread_beta")
    assert dlt.status_code == 200
    assert client.get("/api/strategy-builder/threads/thread_beta").status_code == 404


def test_strategy_builder_sandbox_blocks_unsafe_code():
    from src.core.sandbox import scrub
    bad_code = sb_mod.generate_strategy_python("evil", "Evil", "bad", {}) + "\nimport os\nos.system('id')\n"
    violations = scrub(bad_code)
    assert any("blocked import: os" in v for v in violations)


def test_keltner_squeeze_momentum_parsing_codegen_and_unsupported_detection(monkeypatch):
    import sys

    import numpy as np
    import pandas as pd

    from src.trading import indian_fees as indian_fees_mod

    monkeypatch.setitem(sys.modules, "indian_fees", indian_fees_mod)

    prompt = (
        'Let\'s test a new swing trading strategy called "Keltner Squeeze Momentum":\n'
        "- Entry (Long): Close breaks above the upper 20-period Keltner Channel (20 EMA + 1.5 * 20 ATR), "
        "14-period RSI is above 55, and volume is at least 1.3x the 20-day average volume.\n"
        "- Exit: Close falls below the 20 EMA or RSI drops below 45.\n"
        "- Stop-Loss: 2.0 * ATR(14) below entry price.\n"
        "- Parameters: ema_period=20, atr_period=14, atr_mult=1.5, rsi_period=14, vol_mult=1.3, stop_atr_mult=2.0."
    )
    draft = sb_mod._parse_rules_and_committee_from_text(prompt, None)
    assert draft["name"] == "Keltner Squeeze Momentum"
    assert draft["slug"] == "keltner_squeeze_momentum"
    assert draft["ast_safe"] is True
    assert draft["ast_violations"] == []

    r = draft["rules"]
    assert r["entry_mode"] == "keltner_breakout"
    assert r["trend_type"] == "ema"
    assert r["ema_period"] == 20
    assert r["atr_period"] == 14
    assert r["atr_mult"] == 1.5
    assert r["rsi_period"] == 14
    assert r["rsi_buy_op"] == "ge"
    assert r["rsi_buy_above"] == 55.0
    assert r["rsi_sell_op"] == "le"
    assert r["rsi_sell_below"] == 45.0
    assert r["exit_below_ema"] is True
    assert r["vol_spike_mult"] == 1.3
    assert r["stop_type"] == "atr"
    assert r["stop_atr_mult"] == 2.0

    assert sb_mod.detect_unsupported_indicators(prompt) == []
    assert sb_mod.detect_unsupported_indicators("Use Ichimoku cloud and SuperTrend confirmation") == [
        "Ichimoku",
        "SuperTrend",
    ]

    # Verify generated Python code executes compute_signals accurately
    code = sb_mod.generate_strategy_python(draft["slug"], draft["name"], draft["description"], r)
    ns: dict = {}
    exec(compile(code, "<keltner_test>", "exec"), ns)  # noqa: S102
    closes = (
        [100.0 + (0.3 if i % 2 == 0 else -0.1) for i in range(45)]
        + [102.0, 104.0, 110.0, 118.0, 125.0, 124.0, 116.0, 106.0, 99.0, 95.0]
        + [94.0] * 5
    )
    vols = [1000.0] * 45 + [1200.0, 1300.0, 1800.0, 2200.0, 2400.0, 1600.0, 1200.0, 1100.0, 1100.0, 1100.0] + [1000.0] * 5
    df = pd.DataFrame({
        "Open": np.array(closes) - 0.5,
        "High": np.array(closes) + 1.0,
        "Low": np.array(closes) - 1.0,
        "Close": np.array(closes),
        "Volume": np.array(vols),
    })
    sig = ns["compute_signals"](df)
    assert {"ema", "atr", "kc_up", "kc_low", "buy_sig", "sell_sig"}.issubset(sig.columns)
    assert bool(sig["buy_sig"].iloc[48:50].any())
    assert bool(sig["sell_sig"].iloc[53:56].any())
