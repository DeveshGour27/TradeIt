from datetime import date

import pytest
from fastapi.testclient import TestClient

from src.main import app
from src.trading.indian_fees import compute_fees
from src.workstation import replay
from src.workstation.routers.replay import Decision


START = date(2025, 6, 2)


def scenario():
    return replay.create("DEMO", "Synthetic weekdays", replay.demo(START, 20))


def test_no_future_prices_or_research_leak():
    view = scenario()
    state = replay.read(view["id"])
    assert view["bars"][-1]["date"] == START.isoformat()
    assert len(view["bars"]) == 60 and len(view["curve"]) == 1
    for bar in state["bars"][replay.WARMUP + 1 :]:
        bar.update(open=1, close=1, high=1, low=1, volume=1)
    assert replay.view(state) == view
    replay.advance(state, "hold", 0, "")
    assert state["journal"][0]["model"] == view["research"]["signal"]


def test_open_fill_cash_and_no_duplicate(tmp_path):
    original = scenario()
    key = original["id"]
    bars = replay.read(key)["bars"]
    buy = Decision(action="buy", version=0, qty=12, note="Breakout")
    bought = replay.step(key, buy)
    entry = bars[replay.WARMUP + 1]["open"]
    assert bought["journal"][0]["note"] == "Breakout"
    cash = replay.CAPITAL - entry * 12 - compute_fees(12, entry, "buy").total
    assert bought["accounts"]["you"]["cash"] == pytest.approx(cash)
    assert bought["curve"][-1]["you"] == pytest.approx(cash + 12 * bought["bars"][-1]["close"])
    with pytest.raises(RuntimeError):
        replay.step(key, buy)
    with pytest.raises(ValueError):
        replay.step(key, Decision(action="sell", qty=13, version=1))
    sold = replay.step(key, Decision(action="sell", qty=12, version=1))
    price = bars[replay.WARMUP + 2]["open"]
    assert sold["accounts"]["you"]["cash"] == pytest.approx(cash + price * 12 - compute_fees(12, price, "sell").total)
    assert sold["accounts"]["you"]["qty"] == 0
    assert not (tmp_path / "data/paper.db").exists()


def test_rejected_order_advances_and_fast_forward_matches_steps():
    a, b = scenario(), scenario()
    rejected = replay.step(a["id"], Decision(version=0, action="buy", qty=100000))
    assert rejected["journal"][-1]["status"] == "rejected"
    assert rejected["version"] == 1 and rejected["accounts"]["you"]["cash"] == replay.CAPITAL
    finish = replay.step(a["id"], Decision(version=1, action="hold", steps=120))
    for i in range(20):
        day = replay.step(b["id"], Decision(version=i, action="hold"))
    assert finish["finished"] and finish["research"]["signal"] is None
    assert finish["curve"] == day["curve"] and finish["accounts"] == day["accounts"]
    with pytest.raises(ValueError):
        replay.step(a["id"], Decision(version=20, action="hold"))


def test_cached_history_and_unsupported_windows(monkeypatch):
    bars = replay.demo(START, 20)
    monkeypatch.setattr(replay, "_find_cached_bars", lambda *args: {"bars": bars})
    sym, src, snapshot = replay.load_prices("TCS", START, 20, "cached")
    assert sym == "TCS.NS" and "cache" in src and snapshot == bars
    with pytest.raises(ValueError):
        replay.load_prices("TCS", START, 60, "cached")
    with pytest.raises(ValueError):
        replay.load_prices("AAPL", START, 20, "history")
    assert replay.window(bars, START, 20, START) is None


def test_replay_api_restart_and_reset():
    client = TestClient(app)
    assert "Market Time Machine" in client.get("/").text
    data = client.post("/api/replay", json={"source": "demo", "start": START.isoformat(), "sessions": 20}).json()
    path = "/api/replay/" + data["id"]
    assert client.get(path).json() == data
    assert client.post(path + "/step", json={"version": 0, "action": "buy", "qty": -1}).status_code == 422
    assert client.post(path + "/step", json={"version": 0, "action": "buy", "qty": 10, "steps": 5}).status_code == 422
    assert client.post(path + "/step", json={"version": 0, "action": "hold", "steps": 5}).json()["version"] == 5
    assert client.post(path + "/step", json={"version": 0, "action": "hold"}).status_code == 409
    again = client.post(path + "/restart").json()
    assert again["bars"] == data["bars"] and again["id"] != data["id"] and again["version"] == 0
    replay.clear()
    assert client.get(path).status_code == 404
