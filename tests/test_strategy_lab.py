import pytest
from fastapi.testclient import TestClient

from src.chatbot.strategy_lab import parse_rules, summarize
from src.main import app
from src.trading.simulation import simulate


def test_lab_rules_follow_plain_english():
    rules = parse_rules("Buy when RSI(7) drops below 30, sell when RSI rises above 70. Use a 5% target.")
    assert summarize(rules) == {"Entry": "RSI(7) < 30", "Exit": "RSI(7) > 70", "Risk": "2% stop · 5% target"}
    changed = parse_rules("Change the stop loss to 3% and remove the target", rules)
    assert changed["take_profit_pct"] == 0 and changed["stop_loss_pct"] == 3
    assert rules["take_profit_pct"] == 5
    assert parse_rules("Change RSI to 25", rules)["rsi_buy_below"] == 25
    assert parse_rules("Buy when the 10-day SMA is above the 40-day SMA")["sma_fast"] == 10
    breakout = parse_rules("Buy on a 25 day high with 1.8x volume")
    assert breakout["breakout_window"] == 25 and breakout["vol_spike_mult"] == 1.8


@pytest.mark.parametrize("message", ["buy MACD", "RSI below 105", "buy", "RSI below 25 with EMA", "SMA 80/20"])
def test_lab_asks_for_valid_rules(message):
    with pytest.raises(ValueError):
        parse_rules(message)


def test_plain_rsi_has_no_hidden_trend_or_volume_gate():
    bars = [
        dict(date=f"2025-01-0{i}", open=p, high=p, low=p, close=p, volume=0)
        for i, p in enumerate([100, 99, 98, 101, 102], 1)
    ]
    trades, _, _ = simulate(
        bars, "lab", "TCS.NS", "1y", rule_spec=parse_rules("Buy RSI(2) below 25, sell above 90, no stop")
    )
    assert [t["side"] for t in trades] == ["BUY", "SELL"]


def test_lab_chat_workflow():
    client = TestClient(app)
    route = "/api/chat/strategy-lab"
    draft = client.post(route, json={"action": "draft", "message": "Buy RSI below 30 and sell above 70"}).json()
    sid = draft["session_id"]
    proposal = draft["messages"][-1]["pending_strategy"]
    test = dict(
        session_id=sid,
        proposal_id=proposal["proposal_id"],
        action="test",
        message="Test",
        symbol="TCS.NS",
        capital=50000,
    )
    first = client.post(route, json=test).json()["messages"][-1]["lab"]["result"]
    assert len(first["curve"]) and first["total_trades"] > 0
    revised = client.post(route, json={**test, "action": "refine", "message": "set stop to 3%"}).json()["messages"][-1]
    assert revised["lab"]["version"] == 2 and revised["lab"]["settings"]["capital"] == 50000
    assert client.post(route, json=test).status_code == 400
    test["proposal_id"] = revised["pending_strategy"]["proposal_id"]
    second = client.post(route, json=test).json()["messages"][-1]["lab"]["result"]
    assert second["change"] == round(second["total_return_pct"] - first["total_return_pct"], 2)
    different = client.post(route, json={**test, "capital": 25000}).json()["messages"][-1]["lab"]["result"]
    assert "change" not in different
    restored = client.get("/api/chat/threads/" + sid).json()
    assert restored["messages"][-1]["lab"]["result"] == different
    assert sum(bool(m.get("pending_strategy")) for m in restored["messages"]) == 1
    confirm = {"session_id": sid, "proposal_id": test["proposal_id"], "action_type": "dismiss_proposal"}
    assert client.post("/api/chat/confirm-action", json=confirm).status_code == 200
    assert client.post(route, json=test).status_code == 400
