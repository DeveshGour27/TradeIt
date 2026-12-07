"""Tests for the unified Agentic Workstation Chatbot & SQLite sessions."""
from __future__ import annotations

import json
from datetime import date, timedelta

from fastapi.testclient import TestClient

from src import api_workstation as ws_mod
from src import chatbot as asst_mod
from src import main as main_mod
from src.swarm import runtime as swarm_rt
from src.tools import backtest as bt_mod
from src.trading import paper_engine as pe_mod
from src.trading import strategy_builder as sb_mod


def _fake_market_payload(symbol: str, period: str = "6mo", interval: str = "1d", refresh: bool = False) -> dict:
    start = date(2025, 1, 1)
    bars = []
    base = 1500.0 if "INFY" in symbol else 2800.0
    for i in range(80):
        px = round(base + (i * 2.5) - (18.0 if 25 <= i <= 32 else 0.0), 2)
        bars.append({
            "date": (start + timedelta(days=i)).isoformat(),
            "open": round(px - 3.0, 2),
            "high": round(px + 6.0, 2),
            "low": round(px - 6.0, 2),
            "close": px,
            "volume": 2_400_000 if i == 33 else 950_000,
        })
    last_close = bars[-1]["close"]
    return {
        "symbol": symbol,
        "period": period,
        "interval": interval,
        "source": "test_fixture",
        "bar_count": len(bars),
        "bars": bars,
        "summary": {
            "last_close": last_close,
            "day_change_pct": 1.25,
            "latest_rsi14": 44.2,
            "period_low": min(b["low"] for b in bars),
            "period_high": max(b["high"] for b in bars),
        },
    }


def _setup_isolated_workstation(monkeypatch, tmp_path):
    strat_dir = tmp_path / "strategies"
    presets_dir = tmp_path / "presets"
    runs_dir = tmp_path / "runs"
    strat_dir.mkdir()
    presets_dir.mkdir()
    runs_dir.mkdir()

    monkeypatch.setattr(asst_mod, "ASSISTANT_DB_PATH", tmp_path / "assistant_chats.db")
    monkeypatch.setattr(sb_mod, "STRATEGIES_DIR", strat_dir)
    monkeypatch.setattr(sb_mod, "CUSTOM_REGISTRY_PATH", strat_dir / "custom_registry.json")
    monkeypatch.setattr(sb_mod, "SWARM_PRESETS_DIR", presets_dir)
    monkeypatch.setattr(sb_mod, "THREADS_DB_PATH", tmp_path / "builder_threads.db")
    monkeypatch.setattr(ws_mod, "RUNS_DIR", runs_dir)

    orig_store = bt_mod.RunStateStore
    monkeypatch.setattr(bt_mod, "RunStateStore", lambda: orig_store(runs_dir=str(runs_dir)))

    paper_db = tmp_path / "paper.db"
    orig_pe = pe_mod.PaperEngine
    monkeypatch.setattr(asst_mod, "PaperEngine", lambda: orig_pe(db_path=paper_db))
    monkeypatch.setattr(ws_mod, "PaperEngine", lambda: orig_pe(db_path=paper_db))

    monkeypatch.setattr(swarm_rt, "PRESETS", dict(swarm_rt.PRESETS))
    monkeypatch.setattr(ws_mod, "PRESETS", swarm_rt.PRESETS)

    class _OfflineGw:
        providers = []

    monkeypatch.setattr(asst_mod, "FreeTierGateway", lambda: _OfflineGw())
    monkeypatch.setattr(ws_mod, "fetch_market_payload", _fake_market_payload)

    class _FakeWebSearch:
        def execute(self, query: str = "", max_results: int = 4, **kw) -> str:
            return json.dumps([
                {
                    "title": f"Headline for {query[:30]}",
                    "snippet": "Quarterly revenue resilience and margin expansion noted in institutional desk reports.",
                    "url": "https://example.com/news",
                }
            ])

    monkeypatch.setattr(asst_mod, "WebSearchTool", lambda: _FakeWebSearch())
    return strat_dir, runs_dir


def test_unified_sidebar_html_and_sqlite_thread_lifecycle(monkeypatch, tmp_path):
    _setup_isolated_workstation(monkeypatch, tmp_path)
    client = TestClient(main_mod.app)

    root = client.get("/")
    assert root.status_code == 200
    for present in ("sidebar-chat-new", "sidebar-recent-chats", "view-assistant", "assistant-chat-form", "alloc-cash-val", "alloc-eq-val", 'aria-label="Go to Terminal"'):
        assert present in root.text
    for removed in (
        "deck-pane-builder",
        "react-dock-wrap",
        "btn-expand-dock",
        "promo-banner-card",
        "btn-promo-action",
        "btn-assistant-new-top",
        "assistant-context-meta",
        "assistant-quick-chips",
    ):
        assert removed not in root.text

    # Empty New Chat sessions must not appear in Recent Chats
    empty_res = client.post("/api/chat/threads", json={"symbol": "^NSEI", "period": "6mo"})
    assert empty_res.status_code == 200
    empty_sid = empty_res.json()["session_id"]
    assert not any(t["session_id"] == empty_sid for t in client.get("/api/chat/threads").json()["threads"])

    # Unbounded general question when UI ticker is ^NSEI must not lock reply to ^NSEI
    gen_res = client.post(
        "/api/chat/send",
        json={"message": "What is RSI divergence and how can you help me?", "symbol": "^NSEI"},
    )
    assert gen_res.status_code == 200
    assert "^NSEI" not in gen_res.json()["reply"]

    # Create fresh chat session via New Chat button endpoint -> starts as "New Chat" with zero manual naming prompt
    t_res = client.post("/api/chat/threads", json={"symbol": "INFY.NS", "period": "6mo"})
    assert t_res.status_code == 200
    assert t_res.json()["title"] == "New Chat"
    sid = t_res.json()["session_id"]

    # First user message -> auto-generates context title once & updates Recent Chats immediately
    msg_res = client.post(
        "/api/chat/send",
        json={
            "session_id": sid,
            "message": "Compare INFY.NS and TCS.NS trend alongside my portfolio NAV",
            "symbol": "RELIANCE.NS",
            "period": "6mo",
        },
    )
    assert msg_res.status_code == 200
    body = msg_res.json()
    assert body["title"] == "INFY.NS vs TCS.NS"
    assert "INFY.NS" in body["reply"]
    assert "TCS.NS" in body["reply"]
    assert "Fetched market data" in body["tool_pills"]

    # Follow-up message must NOT overwrite the auto-generated title from message 1
    msg2_res = client.post(
        "/api/chat/send",
        json={"session_id": sid, "message": "Check RELIANCE.NS fundamentals too"},
    )
    assert msg2_res.status_code == 200
    assert msg2_res.json()["title"] == "INFY.NS vs TCS.NS"

    # Re-open from SQLite threads list
    list_res = client.get("/api/chat/threads")
    assert list_res.status_code == 200
    threads = list_res.json()["threads"]
    matched = next((t for t in threads if t["session_id"] == sid), None)
    assert matched is not None
    assert matched["title"] == "INFY.NS vs TCS.NS"

    reopened = client.get(f"/api/chat/threads/{sid}")
    assert reopened.status_code == 200
    assert len(reopened.json()["messages"]) == 4

    # Manual Rename & verify subsequent messages do not overwrite manual title
    ren = client.patch(f"/api/chat/threads/{sid}", json={"title": "INFY vs TCS Study"})
    assert ren.status_code == 200
    assert ren.json()["title"] == "INFY vs TCS Study"
    msg3_res = client.post("/api/chat/send", json={"session_id": sid, "message": "What about my cash?"})
    assert msg3_res.status_code == 200
    assert msg3_res.json()["title"] == "INFY vs TCS Study"

    dele = client.delete(f"/api/chat/threads/{sid}")
    assert dele.status_code == 200
    assert not any(t["session_id"] == sid for t in dele.json()["threads"])


def test_confirmation_gated_strategy_add_backtest_web_search_and_order(monkeypatch, tmp_path):
    strat_dir, _ = _setup_isolated_workstation(monkeypatch, tmp_path)
    client = TestClient(main_mod.app)

    # 1. Proposing a new strategy MUST NOT auto-add to Backtest catalog or write to disk
    prop_res = client.post(
        "/api/chat/send",
        json={
            "message": "Draft a custom strategy with RSI <= 30, 50-DMA trend, 2x volume spike, and 2% stop-loss",
            "symbol": "RELIANCE.NS",
            "period": "1y",
        },
    )
    assert prop_res.status_code == 200
    data = prop_res.json()
    sid = data["session_id"]
    pending = data["pending_strategy"]
    assert pending is not None
    assert pending["status"] == "awaiting_confirmation"
    slug = pending["slug"]

    assert not (strat_dir / f"{slug}.py").exists()
    cat_before = client.get("/api/strategy-builder/catalog").json()
    assert slug not in cat_before["strategies"]

    # Direct internal tool call without explicit confirmation must refuse
    sess_obj = asst_mod.get_assistant_thread(sid)
    ctx_refuse = asst_mod._TurnContext(
        sess=sess_obj,
        user_message="just checking",
        active_symbol="RELIANCE.NS",
        active_period="1y",
        explicit_strategy_confirm=False,
    )
    refuse_out = json.loads(asst_mod._RegisterStrategyTool(ctx_refuse).execute(confirmed=False))
    assert refuse_out["status"] == "confirmation_required"
    assert slug not in client.get("/api/strategy-builder/catalog").json()["strategies"]

    # 2. Explicit user confirmation via /api/chat/confirm-action adds to Backtest catalog
    conf_res = client.post(
        "/api/chat/confirm-action",
        json={"session_id": sid, "action_type": "register_strategy", "proposal_id": pending["proposal_id"]},
    )
    assert conf_res.status_code == 200
    conf_data = conf_res.json()
    assert conf_data["status"] == "added"
    assert slug in conf_data["strategies"]
    assert (strat_dir / f"{slug}.py").exists()

    # Added strategy is immediately runnable through /api/backtest AND via chat backtest tool
    bt_res = client.post(
        "/api/backtest",
        json={"strategy": slug, "symbol": "RELIANCE.NS", "period": "6mo", "capital": 100000, "auto_size": True},
    )
    assert bt_res.status_code == 200
    assert bt_res.json()["status"] == "ok"

    chat_bt = client.post(
        "/api/chat/send",
        json={"session_id": sid, "message": "Backtest it on RELIANCE.NS for 1y", "symbol": "RELIANCE.NS", "period": "1y"},
    )
    assert chat_bt.status_code == 200
    assert "Backtested RELIANCE.NS" in chat_bt.json()["tool_pills"]

    # 3. Web Search intent
    web_res = client.post(
        "/api/chat/send",
        json={"session_id": sid, "message": "Search latest earnings news for RELIANCE.NS", "symbol": "RELIANCE.NS", "period": "6mo"},
    )
    assert web_res.status_code == 200
    assert "Web search" in web_res.json()["tool_pills"]
    assert "Quarterly revenue resilience" in web_res.json()["reply"]

    # 4. Paper Order must be confirmation-gated before writing to SQLite PaperEngine
    ord_res = client.post(
        "/api/chat/send",
        json={"session_id": sid, "message": "Buy 4 shares of INFY.NS", "symbol": "INFY.NS", "period": "6mo"},
    )
    assert ord_res.status_code == 200
    pending_ord = ord_res.json()["pending_order"]
    assert pending_ord is not None
    assert pending_ord["side"] == "BUY"
    assert pending_ord["qty"] == 4
    assert len(client.get("/api/portfolio").json()["positions"]) == 0

    exec_res = client.post(
        "/api/chat/confirm-action",
        json={"session_id": sid, "action_type": "execute_order", "proposal_id": pending_ord["proposal_id"]},
    )
    assert exec_res.status_code == 200
    assert exec_res.json()["status"] == "filled"
    positions = client.get("/api/portfolio").json()["positions"]
    assert len(positions) == 1
    assert positions[0]["symbol"] == "INFY.NS"


def test_verbal_explicit_confirmation_adds_strategy(monkeypatch, tmp_path):
    strat_dir, _ = _setup_isolated_workstation(monkeypatch, tmp_path)
    client = TestClient(main_mod.app)

    draft_res = client.post(
        "/api/chat/send",
        json={"message": "Propose a 20-day breakout volume spike 1.8x strategy with 2.5% stop-loss", "symbol": "TCS.NS"},
    ).json()
    sid = draft_res["session_id"]
    slug = draft_res["pending_strategy"]["slug"]
    assert not (strat_dir / f"{slug}.py").exists()

    confirm_msg = client.post(
        "/api/chat/send",
        json={"session_id": sid, "message": "Yes, add it to Backtest", "symbol": "TCS.NS"},
    )
    assert confirm_msg.status_code == 200
    cdata = confirm_msg.json()
    assert cdata["pending_strategy"] is None
    assert "Added to Backtest" in cdata["tool_pills"]
    assert any(a.get("type") == "select_strategy" and a.get("slug") == slug for a in cdata["ui_actions"])
    assert (strat_dir / f"{slug}.py").exists()


def test_live_assistant_exposes_all_tools_and_available_tools_prompt(monkeypatch, tmp_path):
    _, runs_dir = _setup_isolated_workstation(monkeypatch, tmp_path)
    from src.agent import loop as loop_mod
    from src.core.state import RunStateStore as CoreRunStateStore

    monkeypatch.setattr(loop_mod, "RunStateStore", lambda: CoreRunStateStore(runs_dir=str(runs_dir)))

    captured: list[tuple[list[dict] | None, list[dict]]] = []

    class _FakeLiveGw:
        providers = [type("P", (), {"api_key": "test-key"})()]

        def stream_chat(self, messages, tools=None, **kw):
            captured.append((tools, messages))
            return {
                "choices": [{"message": {"content": "Ready to assist.", "tool_calls": []}}],
                "model": "live-test-model",
                "usage": {"total_tokens": 12, "prompt_tokens": 8, "completion_tokens": 4},
            }

    monkeypatch.setattr(asst_mod, "FreeTierGateway", lambda: _FakeLiveGw())
    client = TestClient(main_mod.app)
    resp = client.post("/api/chat/send", json={"message": "What can you do?"})
    assert resp.status_code == 200
    assert resp.json()["reply"] == "Ready to assist."
    assert len(captured) == 1
    tools_sent, msgs_sent = captured[0]
    tool_names = {t["function"]["name"] for t in (tools_sent or [])}
    for expected in (
        "list_backtest_strategies",
        "detect_and_propose_strategy",
        "register_strategy_to_backtest",
        "run_backtest_action",
        "fetch_mentioned_data",
        "web_search_action",
        "draft_paper_order",
        "switch_workstation_view",
        "swarm",
    ):
        assert expected in tool_names
    sys_msg = msgs_sent[0]["content"]
    assert "Current Date/Time (IST):" in sys_msg
    assert "/" in sys_msg.split("Current Date/Time (IST):")[1].splitlines()[0]
    assert " IST" in sys_msg
    assert "Backtest Strategies:" in sys_msg
    assert "Available tools:" in sys_msg
    assert "Catalog:" not in sys_msg


def test_keltner_squeeze_momentum_proposal_confirm_and_backtest(monkeypatch, tmp_path):
    strat_dir, _ = _setup_isolated_workstation(monkeypatch, tmp_path)
    client = TestClient(main_mod.app)

    keltner_prompt = (
        'Let\'s test a new swing trading strategy called "Keltner Squeeze Momentum":\n'
        "- Entry (Long): Close breaks above the upper 20-period Keltner Channel (20 EMA + 1.5 * 20 ATR), "
        "14-period RSI is above 55, and volume is at least 1.3x the 20-day average volume.\n"
        "- Exit: Close falls below the 20 EMA or RSI drops below 45.\n"
        "- Stop-Loss: 2.0 * ATR(14) below entry price.\n"
        "- Parameters: ema_period=20, atr_period=14, atr_mult=1.5, rsi_period=14, vol_mult=1.3, stop_atr_mult=2.0."
    )
    resp = client.post(
        "/api/chat/send",
        json={"message": keltner_prompt, "symbol": "RELIANCE.NS", "period": "1y"},
    )
    assert resp.status_code == 200
    data = resp.json()
    ps = data["pending_strategy"]
    assert ps is not None
    assert ps["status"] == "awaiting_confirmation"
    assert ps["name"] == "Keltner Squeeze Momentum"
    assert ps["slug"] == "keltner_squeeze_momentum"
    assert ps["ast_safe"] is True
    assert ps["unsupported_indicators"] == []

    p = ps["parameters"]
    assert p["entry_mode"] == "keltner_breakout"
    assert p["ema_period"] == 20
    assert p["atr_period"] == 14
    assert p["atr_mult"] == 1.5
    assert p["rsi_period"] == 14
    assert p["rsi_buy_op"] == "ge"
    assert p["rsi_buy_above"] == 55.0
    assert p["rsi_sell_op"] == "le"
    assert p["rsi_sell_below"] == 45.0
    assert p["vol_spike_mult"] == 1.3
    assert p["stop_type"] == "atr"
    assert p["stop_atr_mult"] == 2.0

    reply_low = data["reply"].lower()
    assert "mismatch" not in reply_low
    assert "unsupported" not in reply_low
    assert "keltner" in reply_low
    assert "55" in reply_low
    assert "45" in reply_low

    conf = client.post(
        "/api/chat/confirm-action",
        json={"session_id": data["session_id"], "action_type": "register_strategy", "proposal_id": ps["proposal_id"]},
    )
    assert conf.status_code == 200
    assert conf.json()["status"] == "added"
    assert (strat_dir / "keltner_squeeze_momentum.py").exists()

    bt = client.post(
        "/api/backtest",
        json={"strategy": "keltner_squeeze_momentum", "symbol": "RELIANCE.NS", "period": "1y", "capital": 100000, "auto_size": True},
    )
    assert bt.status_code == 200
    assert bt.json()["status"] == "ok"


def test_broad_market_overview_fetches_all_four_indices_in_one_call(monkeypatch, tmp_path):
    _setup_isolated_workstation(monkeypatch, tmp_path)
    seen_calls: list[tuple[str, bool]] = []

    def _fake_fetch(symbol: str, period: str = "6mo", interval: str = "1d", refresh: bool = False):
        seen_calls.append((symbol, refresh))
        base = {"^NSEI": 24500.0, "^BSESN": 80800.0, "^NSEBANK": 52400.0, "^INDIAVIX": 13.8}.get(symbol, 1000.0)
        return {
            "symbol": symbol,
            "period": period,
            "interval": interval,
            "source": "yfinance",
            "bars": [
                {"date": "2026-12-04", "open": base - 80, "high": base + 50, "low": base - 100, "close": base - 50, "volume": 1000},
                {"date": "2026-12-07", "open": base - 30, "high": base + 90, "low": base - 60, "close": base, "volume": 1200},
            ],
            "summary": {
                "last_close": base,
                "latest_rsi14": 58.2,
            },
        }

    monkeypatch.setattr(ws_mod, "fetch_market_payload", _fake_fetch)
    client = TestClient(main_mod.app)

    from src.chatbot.tools import _FetchMentionedDataTool

    # Verify tool JSON explicitly exposes bar_date, open, high, low, close, prev_close, change, change_pct
    new_thread = client.post("/api/chat/threads", json={"symbol": "", "period": "6mo"}).json()
    sid = new_thread["session_id"]
    sess_obj = asst_mod.get_or_create_assistant_thread(sid)
    ctx = asst_mod._TurnContext(sess=sess_obj, user_message="Analyse today's Indian market", active_symbol="", active_period="6mo")
    raw_tool = json.loads(_FetchMentionedDataTool(ctx).execute(market_overview=True))
    nsei = raw_tool["market"]["^NSEI"]
    assert nsei["bar_date"] == "07/12/2026"
    assert nsei["close"] == 24500.0
    assert nsei["prev_close"] == 24450.0
    assert nsei["change"] == 50.0
    assert nsei["change_pct"] == 0.2
    assert all(ref is True for _, ref in seen_calls)

    # Brand-new chat end-to-end check
    resp = client.post(
        "/api/chat/send",
        json={"session_id": sid, "message": "Analyse today's Indian market", "symbol": "", "period": "6mo"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert "Fetched market overview" in data["tool_pills"]
    for sym in ("^NSEI", "^BSESN", "^NSEBANK", "^INDIAVIX"):
        assert sym in data["reply"]
    assert "07/12/2026" in data["reply"]
    assert "24500.0" in data["reply"] and "24450.0" in data["reply"]
    assert "80800.0" in data["reply"] and "80750.0" in data["reply"]
    assert "+50.00" in data["reply"]
    assert "+0.20%" in data["reply"]
