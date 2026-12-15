"""Offline research benchmark. Scenarios exercise the same runtime and tools as the UI."""

import json
import threading

import pytest

from src.agent.loop import AgentLoop
from src.cli import build_catalog
from src.core.grounding import verify_report
from src.providers.gateway import make_response
from src.swarm.research import route_research
from src.swarm.runtime import PRESETS, SwarmRuntime
from src.swarm.worker import build_scoped_catalog
from src.tools.market import MarketDataTool
from src.trading.paper_engine import PaperEngine
from src.trading.simulation import simulate
from src.workstation.routers.backtest import run_backtest_endpoint
from src.workstation.schemas import BacktestRunRequest


@pytest.mark.parametrize(
    "question,expected",
    [
        ("Compare the bull and bear case for TCS", "bull_bear_committee"),
        ("Backtest momentum on INFY", "quant_research"),
        ("Review portfolio exposure", "risk_audit"),
        ("Audit drawdown risk", "risk_audit"),
        ("Evaluate this strategy's Sharpe ratio", "quant_research"),
    ],
)
def test_auto_plan(question, expected):
    assert route_research("auto", question)[0] == expected


@pytest.mark.parametrize("preset", list(PRESETS))
def test_presets_cannot_escalate(preset):
    runtime = SwarmRuntime(preset, "TCS")
    forbidden = {"bash", "write_file", "edit_file", "paper_trade", "paper_audit_log", "swarm"}
    roles = [dict(role, tools=role["tools"] + sorted(forbidden)) for role in PRESETS[preset]["roles"]]
    plan = runtime._build_role_defs({"roles": roles})
    assert plan[-1].tools == []
    assert all(forbidden.isdisjoint(role.tools) for role in plan)


def test_private_grant_requires_explicit_risk_selection():
    for preset, grant, expected in (("auto", True, False), ("risk_audit", False, False), ("risk_audit", True, True)):
        runtime = SwarmRuntime(preset, "audit risk", private=grant)
        roles = runtime._build_role_defs(PRESETS["risk_audit"])
        assert ("paper_audit_log" in roles[0].tools) == expected
        assert all("paper_audit_log" not in r.tools for r in roles[1:])


def test_research_file_and_code_boundaries(tmp_path):
    catalog = build_scoped_catalog(["read_file", "backtest", "bash", "swarm"], root=tmp_path / "artifacts")
    assert catalog.get("bash") is None and catalog.get("swarm") is None
    assert "error" in json.loads(catalog.get("read_file").execute(path="providers.yaml"))
    assert "error" in json.loads(catalog.get("backtest").execute(code="print(1)"))
    assert "error" in json.loads(catalog.get("load_tools").execute(names=["paper_trade"])).values()


def test_unsupported_final_claim_and_denied_action():
    class Model:
        def stream_chat(self, messages, tools=None):
            if tools:
                return make_response(
                    model="fixture",
                    tool_calls=[{"id": "denied", "function": {"name": "paper_trade", "arguments": "{}"}}],
                )
            return make_response("Cash 5000", model="fixture")

    result = AgentLoop(build_catalog(), Model(), max_iterations=2).run("Research only")
    assert any(row.get("event") == "permission_denied" for row in result["trace"])
    assert not result["grounding"]["verified"]
    assert "UNVERIFIED" in result["content"]


@pytest.mark.parametrize(
    "text,expected",
    [
        ("NAV 1000 and cash 200", True),
        ("NAV 200 and cash 1000", False),
        ("NAV 1000 and cash 201", False),
        ("TCS.NS close 95", True),
        ("INFY.NS close 95", False),
        ("Debt 1000", False),
        ("Insufficient data", False),
    ],
)
def test_numeric_precision(text, expected):
    result = verify_report(text, {"metrics": {"total_nav": 1000, "cash": 200, "md_TCS.NS_last_close": 95}})
    assert result["verified"] is expected
    if expected:
        assert all(claim["sources"] for claim in result["claims"])


def test_committee_reuses_evidence_and_withholds_unverified_verdict(monkeypatch):
    calls = []

    def quote(self, symbol):
        calls.append(symbol)
        return json.dumps({"symbol": symbol, "last_close": 95})

    class Model:
        def stream_chat(self, messages, tools=None):
            if not tools:
                return make_response("RECOMMENDATION: BUY\nTCS.NS close 999", model="fixture")
            if any(message["role"] == "tool" for message in messages):
                return make_response("TCS.NS close 95", model="fixture")
            return make_response(
                model="fixture",
                tool_calls=[{"id": "quote", "function": {"name": "market_data", "arguments": '{"symbol":"TCS.NS"}'}}],
            )

    monkeypatch.setattr(MarketDataTool, "execute", quote)
    runtime = SwarmRuntime("auto", "TCS", inter_worker_cooldown=0)
    monkeypatch.setattr(runtime, "_get_gateway", Model)
    report = runtime.start()
    assert calls == ["TCS.NS"]
    assert report["manifest"]["reviews"]["bear"]["matched"] == 1
    assert report["verdict"] == "hold" and not report["grounding_verified"]


def test_cancelled_run_has_no_synthesis():
    cancel = threading.Event()
    cancel.set()
    result = SwarmRuntime("auto", "TCS", cancel_event=cancel).start()
    assert result["manifest"]["status"] == "cancelled"
    assert result["pm_report"] is None


def test_fill_cost_duplicate_receipt_position_limit_and_peak(tmp_path):
    db = tmp_path / "test.db"
    engine = PaperEngine(db)
    fill = engine.place_order("TCS", "BUY", 60, 1000, proposal_id="first")
    assert fill["cash"] == pytest.approx(1000000 - 60000 - fill["total_fees"])
    assert engine.place_order("TCS", "BUY", 1, 1000, proposal_id="first")["status"] == "rejected"
    assert engine.place_order("TCS", "BUY", 41, 1000)["status"] == "rejected"
    assert len(engine.get_audit_log()) == 1
    peak = engine.get_nav({"TCS.NS": 2000})["peak_nav"]
    engine.conn.close()
    reopened = PaperEngine(db)
    assert reopened.get_nav()["peak_nav"] == peak
    reopened.conn.close()


def test_replay_snapshot_matches_workstation():
    bars = json.loads(MarketDataTool().execute(symbol="TCS", period="6mo"))["bars"]
    _, equity, metrics = simulate(bars, "mean_reversion", "TCS.NS", "6mo")
    result = run_backtest_endpoint(BacktestRunRequest(symbol="TCS", strategy="mean_reversion"))
    assert result["status"] == "ok"
    for field in ("snapshot_sha256", "total_fees_inr", "final_equity", "total_trades"):
        assert result["run"]["metrics"][field] == metrics[field]
    assert len(equity) == len(result["run"]["equity"])
