from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from src.main import app
from src.workstation import evaluation as lab


def record(call="sell"):
    return lab.record("TCS", datetime(2025, 1, 3, 18, tzinfo=lab.IST).timestamp(),
                      [dict(label="PM", role="pm_signal", stance=call, model="test")],
                      {"total": 4, "matched": 3}, 0.25, 100, "fixture", confidence=82)


@pytest.mark.parametrize("horizon", [1, 7, 30])
def test_demo_is_separate_and_repeatable(horizon):
    client = TestClient(app)
    url = f"/api/evaluation?horizon={horizon}&demo=true"
    demo = client.get(url).json()
    assert demo == client.get(url).json()
    assert demo["demo"] and len(demo["leaders"]) == 4 and demo["calibration"]
    assert all(a["paired"] == a["scored"] > 0 for a in demo["leaders"])
    assert not lab.DB.exists()
    assert client.get("/api/evaluation").json()["calls"] == []
    assert client.get("/api/evaluation?horizon=0").status_code == 422


def test_record_settle_once_and_reset(monkeypatch):
    record()
    record("buy")
    assert len(lab.dashboard(1)["calls"]) == 1
    prices = {"2025-01-03": (60, 80), "2025-01-06": (100, 92)}
    index = {"2025-01-06": (100, 101)}
    monkeypatch.setattr(lab, "history", lambda s, *args: index if s == lab.INDEX else prices)
    d = TestClient(app).post("/api/evaluation/refresh?horizon=1").json()
    assert (d["runs"], d["matched"], d["total"], d["tokens"], d["seconds"]) == (2, 6, 8, 200, .5)
    a = d["leaders"][0]
    assert a["accuracy"] == 1 and a["paired"] == 0
    assert a["signed"] == pytest.approx(8)
    assert a["excess"] == pytest.approx(7)
    assert d["calibration"] == [dict(low=80, count=1, expected=82, actual=1)]
    prices["2025-01-06"] = (100, 180)
    assert lab.dashboard(1, refresh=True)["calls"] == d["calls"]
    assert lab.dashboard(7)["leaders"][0]["scored"] == 0
    lab.clear()
    assert lab.dashboard(1)["runs"] == 0


def test_no_future_leakage_or_skipping_missing_prices():
    bars = {f"{i:03}": (100+i, 101+i) for i in range(150)}
    assert lab.evaluate("110", 7, bars, bars)["ml"] == "buy"
    stock = {d: v if d < "110" else (100, 50) for d, v in bars.items()}
    outcome = lab.evaluate("110", 7, stock, bars)
    assert outcome["ml"] == "buy" and outcome["move"] == -50
    del stock["113"]
    assert "error" in lab.evaluate("110", 7, stock, bars)
    assert lab.evaluate("145", 7, stock, bars) is None


def test_unavailable_prices_and_abstentions(monkeypatch):
    record("hold")
    monkeypatch.setattr(lab, "history", lambda *args: (_ for _ in ()).throw(ValueError()))
    d = lab.dashboard(1, refresh=True)
    assert d["warnings"] and d["leaders"][0]["accuracy"] is None
    assert not d["calibration"]
    lab.record("market outlook", 0, [], {}, 1, 1, "test")
    assert lab.dashboard(7)["runs"] == 1


def test_terminal_integration_and_cache():
    client = TestClient(app)
    signal = client.post("/api/live-signal", json={"symbol": "INFY", "period": "1mo"}).json()
    assert "Recorded" in signal["tracking"]
    calls = client.get("/api/evaluation").json()["calls"]
    assert len(calls) == 3 and all(c["model"] == "quantitative" for c in calls)
    assert client.get("/api/market?symbol=INFY&period=1mo").json()["source"] == "disk_cache"


def test_offline_benchmark():
    result = TestClient(app).get("/api/evaluation/benchmark").json()
    assert result["correct"] == len(result["cases"]) == 8
    assert not lab.DB.exists()
