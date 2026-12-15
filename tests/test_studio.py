"""Offline Studio contracts, isolation, and temporal integrity."""

from copy import deepcopy
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from src.studio.analytics import Grid, audit, demo_bars, optimize, simulate, portfolio_risk
from src.studio.hosted import app

ROOT = "/api/studio/"


@pytest.fixture(autouse=True)
def private_accounts(monkeypatch):
    for key in ("STUDIO_DATABASE_URL", "STUDIO_HTTPS", "STUDIO_REDIS_URL"):
        monkeypatch.delenv(key, raising=False)


def register(c, name):
    r = c.post(ROOT + "session/register", json=dict(username=name, password="test-only-1234"))
    assert r.status_code == 200, r.text


def test_studio_demo_and_host_boundaries():
    c = TestClient(app)
    assert c.get("/studio").status_code == 200
    assert c.get("/api/portfolio").status_code == 404
    assert c.get(ROOT + "risk").status_code == 401
    assert c.get(ROOT + "ledger").status_code == 401
    params = dict(demo=True, symbol="INFY", names="INFY,TCS")
    assert c.get(ROOT + "quotes", params=params).json()[0]["source"] == "Synthetic"
    d = c.get(ROOT + "risk", params=params).json()
    assert len(d["holdings"]) == 3 and len(d["days"]) == 252
    assert len(d["correlations"]) == 4
    assert c.get(ROOT + "news", params=params).json()[0]["score"] > 0
    result = c.get(ROOT + "explain", params=params).json()
    assert len(result["agents"]) == 3 and result["history"] == []
    assert result["mode"] == "quantitative_fallback"
    assert c.get(ROOT + "quotes", params=dict(demo=True, names="../foo")).status_code == 422
    assert c.get(ROOT + "metrics", params=params).json()["requests"] >= 5
    assert "tradeit_requests" in c.get("/metrics").text
    assert c.post(ROOT + "optimize", params=params, json={"fast": [15], "slow": [10]}).status_code == 422
    result = c.post(ROOT + "optimize", params=params, json={}).json()
    assert len(result["folds"]) == 3
    assert len(result["paths"]["Buy and hold"]) == len(result["dates"])


def test_accounts_do_not_share_prefs_or_ledger():
    a, b = TestClient(app), TestClient(app)
    register(a, "first")
    register(b, "second")
    pref = dict(symbols=["TCS"], alerts=[dict(symbol="TCS.NS", above=True, price=100)])
    assert a.put(ROOT + "preferences", json=pref).status_code == 200
    assert b.get(ROOT + "session").json()["prefs"]["alerts"] == []
    price = a.get(ROOT + "quotes?names=TCS").json()[0]["summary"]["last_close"]
    order = dict(symbol="TCS.NS", qty=1, price=price, side="BUY", key="f" * 20)
    assert a.post(ROOT + "order", json=order).json()["status"] == "filled"
    assert a.post(ROOT + "order", json=order).json()["status"] == "rejected"
    assert b.get(ROOT + "ledger").json()["positions"] == []
    assert len(a.get(ROOT + "ledger").json()["trades"]) == 1
    assert a.get(ROOT + "risk").json()["symbols"] == ["TCS.NS", "^NSEI"]
    a.delete(ROOT + "session")
    assert a.get(ROOT + "ledger").status_code == 401
    assert a.post(ROOT + "session/login", json=dict(username="first", password="bad-password")).status_code == 401
    assert a.post(ROOT + "session/login", json=dict(username="first", password="test-only-1234")).status_code == 200
    assert a.get(ROOT + "session").json()["prefs"]["alerts"] == pref["alerts"]


def test_detect_bad_ohlc_and_duplicate():
    bars = demo_bars("X")[:5]
    cleaned, checks = audit([bars[1], bars[0], bars[0], dict(bars[2], low=99999)])
    assert checks["duplicates"] == checks["invalid"] == checks["unordered"] == 1
    assert len(cleaned) == 2


def test_risk_alignment():
    data = demo_bars("X")[:100]
    result = portfolio_risk(0, [dict(symbol="INFY.NS", qty=1, avg_price=100)], {"INFY.NS": data, "^NSEI": data[5:]}, {})
    assert result["stats"]["beta"] == 1
    assert result["stats"]["total"] == result["stats"]["benchmark"]
    assert len(result["days"]) == 95


def test_temporal_integrity_and_costs():
    grid = Grid(fast=[4, 9], slow=[25, 40], stops=[5], targets=[10])
    rows = demo_bars("INFY.NS")
    future = deepcopy(rows)
    for b in future[-40:]:
        b["close"] *= 2
    a, b = optimize(rows, grid), optimize(future, grid)
    assert a["folds"][:2] == b["folds"][:2]
    assert a["ranking"] == b["ranking"]
    for name, path in a["paths"].items():
        assert path[:-40] == b["paths"][name][:-40]
    flat = [dict(open=100, close=100)] * 8
    result = simulate(flat, [True] * 8, 1, 8, 10000)
    assert result["total"] < 0 and result["trades"] == 1
    assert result["curve"][-1] == pytest.approx(10000 - result["fees"])


def test_session_validation_and_stream():
    from starlette.websockets import WebSocketDisconnect

    c = TestClient(app)
    res = c.post(ROOT + "session/register", json=dict(username="user", password="private"))
    assert res.status_code == 422 and "private" not in res.text
    register(c, "reader")
    with pytest.raises(WebSocketDisconnect):
        with c.websocket_connect(ROOT + "stream?names=INFY", headers={"origin": "https://other.test"}):
            pass
    with c.websocket_connect(ROOT + "stream?names=INFY", headers={"origin": "http://testserver"}) as ws:
        quote = ws.receive_json()[0]
        assert quote["symbol"] == "INFY.NS"
        assert quote["points"][-1][1] == quote["summary"]["last_close"]


def test_workstation_links_and_rule_weights():
    from src.main import app as local

    c = TestClient(local)
    assert 'data-studio="explain"' in c.get("/").text
    assert c.get("/studio").status_code == 200
    assert c.get("/studio-sw.js").status_code == 200
    assert c.get(ROOT + "session").json()["hosted"] is False
    result = c.get(ROOT + "explain?demo=true&symbol=RELIANCE.NS").json()
    a, b, _ = result["agents"]
    weights = result["pm"]["weights"]
    assert round(a["score"] * weights["technical"] + b["score"] * weights["valuation"]) == weights["combined"]
    assert result["grounding"]["verified"]
    assert not Path("data/evaluation.sqlite3").exists()
