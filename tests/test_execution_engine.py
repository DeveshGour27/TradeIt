import json
import threading
import time
from pathlib import Path

import pytest

from src.agent.engine import build_tool_catalog, run_agent_turn
from src.agent.evaluation import benchmark
from src.agent.loop import AgentLoop
from src.agent.memory import history_for
from src.agent.tool_lifecycle import ToolLifecycle
from src.chatbot.agent import run_assistant_turn
from src.chatbot.store import recent_executions
from src.chatbot.tools import _is_explicit_strategy_confirmation
from src.core.grounding import grounding_check, record_tool_artifacts
from src.core.state import RunStateStore
from src.providers.gateway import make_response
from src.tools.base import BaseTool, ToolCatalog


class Tool(BaseTool):
    def __init__(self, name, fn, readonly=True):
        self.fn, self.name, self.readonly = fn, name, readonly

    def execute(self, **kwargs):
        return self.fn(**kwargs)


def call(name, index):
    return {"id": str(index), "name": name, "arguments": "{}"}


def test_barriers_coalescing_replay_and_write_dedup():
    state = [0]
    reads = []

    def read():
        reads.append(state[-1])
        return str(state[-1])

    def write():
        state.append(1)
        return "saved"

    scheduler = ToolLifecycle(build_tool_catalog([Tool("read", read), Tool("write", write, False)]))
    rows = scheduler.execute_batch([call(n, i) for i, n in enumerate(["read", "read", "write", "read", "write"])])
    assert reads == [0, 1] and state == [0, 1]
    assert [r["content"] for r in rows[:4]] == ["0", "0", "saved", "1"]
    assert rows[1]["coalesced"] and rows[4]["cached"]
    replay = scheduler.execute_batch([call("read", 9)])[0]
    assert replay["replayed"] and replay["content"] == "1" and replay["tool_call_id"] == "9"


def test_parallel_reads_and_cancel_before_write():
    barrier = threading.Barrier(2, timeout=2)
    stop = threading.Event()
    writes = []

    def read():
        barrier.wait()
        stop.set()
        return "ok"

    tools = [Tool("a", read), Tool("b", read), Tool("write", lambda: writes.append(True), False)]
    rows = ToolLifecycle(build_tool_catalog(tools)).execute_batch(
        [call(t.name, i) for i, t in enumerate(tools)], stop.is_set
    )
    assert [r["content"] for r in rows[:2]] == ["ok", "ok"]
    assert not writes and rows[2]["error"]


def test_failure_status_persisted_and_local_fallback():
    class Offline:
        providers = [type("P", (), {"api_key": "fixture"})()]

        def chat(self, *args, **kwargs):
            raise RuntimeError("provider failure")

    text, result = run_agent_turn(
        catalog=ToolCatalog(), gateway=Offline(), max_iterations=2, user_message="Hi", fallback_fn=lambda: "local"
    )
    assert text == "local" and result["status"] == "failed"
    for file in ("state.json", "execution.json"):
        assert json.loads((Path(result["run_dir"]) / file).read_text())["status"] == "failed"


@pytest.mark.parametrize("fail", [False, True])
def test_compaction_keeps_exchanges_and_counts_usage(fail):
    class Model:
        def chat(self, *args, **kwargs):
            if fail:
                raise RuntimeError()
            return make_response("Prior research", model="test", usage={"total_tokens": 123})

    agent = AgentLoop(ToolCatalog(), Model())
    messages = [
        {"role": "system", "content": "test"},
        {"role": "user", "content": "compare"},
        {"role": "assistant", "tool_calls": [{"id": str(i)} for i in range(5)]},
    ]
    messages.extend({"role": "tool", "tool_call_id": str(i), "content": "quote"} for i in range(5))
    agent._auto_compact(messages)
    assert [m["role"] for m in messages] == ["system", "user", "assistant"] + ["tool"] * 5
    assert agent.get_usage()["total_tokens"] == (0 if fail else 123)


def test_timeout_and_compaction_budget_never_launch_followup():
    class Model:
        calls = 0

        def chat(self, *args, **kwargs):
            self.calls += 1
            return make_response("brief", model="test", usage={"total_tokens": 50})

        def stream_chat(self, *args, **kwargs):
            self.calls += 1
            time.sleep(0.25)
            return make_response("late", model="test")

    model = Model()
    result = AgentLoop(ToolCatalog(), model, token_budget=50).run(
        "latest", history=[{"role": "user", "content": "a" * 26000}]
    )
    assert result["status"] == "budget_exhausted" and model.calls == 1
    assert result["llm_usage"]["total_tokens"] == 50
    timed = AgentLoop(ToolCatalog(), model, timeout=0.03).run("late")
    assert timed["status"] == "timeout"


def test_evidence_survives_new_symbols():
    directory = RunStateStore().create_run_dir()
    for sym, value in [("TCS.NS", 95), ("INFY.NS", 120)]:
        record_tool_artifacts(directory, "fetch_mentioned_data", json.dumps({"market": {sym: {"close": value}}}))
    assert grounding_check("TCS.NS close 95\nINFY.NS close 120", directory)["verified"]
    assert not grounding_check("TCS.NS close 120", directory)["verified"]


@pytest.mark.parametrize(
    "message", ["don't add it", "Should I add it?", "do not save this strategy", "yes", "save it later"]
)
def test_ambiguous_confirmation(message):
    assert not _is_explicit_strategy_confirmation(message)


def test_persistent_thread_memory_and_isolation():
    first = run_assistant_turn(session_id=None, message="Compare TCS and Infosys")
    assert all(s["done"] for s in first["execution"]["plan"]["steps"])
    sid = first["session_id"]
    for _ in range(4):
        run_assistant_turn(session_id=sid, message="Hello")
    prior = run_assistant_turn(session_id=sid, message="Recall our earlier Infosys research")
    assert "Earlier research" in prior["reply"] and "INFY.NS" in prior["reply"]
    assert prior["execution"]["memory"][0]["question"] == "Compare TCS and Infosys"
    history, notes = history_for(prior["messages"][:-2], "Compare TCS and Infosys")
    assert len(history) == 6 and notes[0]["question"] == "Compare TCS and Infosys"
    other = run_assistant_turn(session_id=None, message="Recall our earlier Infosys research")
    assert other["execution"]["memory"] == []
    assert len(recent_executions()) == 7


def test_agent_benchmark_is_isolated():
    results = benchmark()
    assert len(results["cases"]) == 8 and all(c["passed"] for c in results["cases"])
    assert results["confirmed"] == results["confirmations"] == 5
    assert not Path("runs").exists()


def test_period_label_is_not_a_price_claim():
    from src.core.grounding import verify_report

    result = verify_report("TCS.NS close 95 · 1D", {"metrics": {"md_TCS.NS_last_close": 95}})
    assert result["total"] == 1 and result["verified"]


def test_fundamentals_are_scoped_to_the_requested_symbol():
    directory = RunStateStore().create_run_dir()
    for sym, value in [("TCS", 98), ("INFY", 125)]:
        record_tool_artifacts(directory, "stock_fundamentals", json.dumps({"targetMeanPrice": value}), {"symbol": sym})
    assert grounding_check("TCS.NS target 98\nINFY.NS target 125", directory)["verified"]
    assert not grounding_check("TCS.NS target 125", directory)["verified"]


def test_decline_clears_only_pending_strategy():
    from src.chatbot.store import get_assistant_thread

    turn = run_assistant_turn(session_id=None, message="Draft a custom strategy with RSI <= 32 and 3% stop-loss")
    sid = turn["session_id"]
    assert turn["pending_strategy"]
    question = run_assistant_turn(session_id=sid, message="Should I add it?")
    assert question["pending_strategy"]["status"] == "awaiting_confirmation"
    result = run_assistant_turn(session_id=sid, message="Don't add it")
    assert result["pending_strategy"] is None
    assert get_assistant_thread(sid)["pending_strategy"]["status"] == "dismissed"
    assert all(not msg.get("pending_strategy") for msg in result["messages"])


def test_fallback_never_replays_an_attempted_write():
    class Model:
        providers = [type("P", (), {"api_key": "fixture"})()]

        def stream_chat(self, messages, **kwargs):
            if messages[-1]["role"] == "tool":
                return make_response("Offline", model="mock")
            return make_response(
                model="test", tool_calls=[{"id": "1", "function": {"name": "write", "arguments": "{}"}}]
            )

    calls = []
    catalog = build_tool_catalog([Tool("write", lambda: calls.append("write") or "ok", False)])
    _, run = run_agent_turn(
        catalog=catalog,
        gateway=Model(),
        user_message="save",
        fallback_fn=lambda: calls.append("fallback") or "fallback",
    )
    assert run["status"] == "fallback" and calls == ["write"]
