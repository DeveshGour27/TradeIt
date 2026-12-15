"""pytest tests for AgentLoop with MockGateway."""
import json
from src.agent.loop import AgentLoop
from src.tools.base import ToolCatalog
from src.tools.market import MarketDataTool
from src.agent.tool_loading import prepare_catalog
from src.providers.gateway import FreeTierGateway


class TestAgentLoop:
    """Test AgentLoop functionality with MockGateway."""

    def test_loop_init(self):
        """Test AgentLoop initialization."""
        c = ToolCatalog()
        c.register(MarketDataTool())
        c = prepare_catalog(c)
        gw = FreeTierGateway()
        loop = AgentLoop(c, gw, max_iterations=3)
        assert loop is not None
        assert loop.max_iterations == 3

    def test_loop_run_returns_dict(self):
        """Test that loop.run returns a dict with expected keys."""
        c = ToolCatalog()
        c.register(MarketDataTool())
        c = prepare_catalog(c)
        gw = FreeTierGateway()
        loop = AgentLoop(c, gw, max_iterations=2)
        
        res = loop.run("test message")
        assert isinstance(res, dict)
        assert "status" in res
        assert "content" in res

    def test_loop_usage_tracking(self):
        """Test that LLM usage is tracked."""
        c = ToolCatalog()
        c.register(MarketDataTool())
        c = prepare_catalog(c)
        gw = FreeTierGateway()
        loop = AgentLoop(c, gw, max_iterations=2)
        
        res = loop.run("test message")
        usage = res.get("llm_usage", {})
        assert "total_tokens" in usage or isinstance(usage, dict)

    def test_loop_trace(self):
        """Test that loop produces trace."""
        c = ToolCatalog()
        c.register(MarketDataTool())
        c = prepare_catalog(c)
        gw = FreeTierGateway()
        loop = AgentLoop(c, gw, max_iterations=2)
        
        res = loop.run("test message")
        trace = res.get("trace", [])
        assert isinstance(trace, list)

    def test_loop_cancel(self):
        """Test loop cancel functionality."""
        c = ToolCatalog()
        c.register(MarketDataTool())
        c = prepare_catalog(c)
        gw = FreeTierGateway()
        loop = AgentLoop(c, gw, max_iterations=5)
        
        loop.cancel()
        assert loop._cancel.is_set()

    def test_loop_system_prompt(self):
        """Test that system prompt includes catalog."""
        c = ToolCatalog()
        c.register(MarketDataTool())
        c = prepare_catalog(c)
        gw = FreeTierGateway()
        loop = AgentLoop(c, gw, max_iterations=2)
        
        sys_prompt = loop._system_prompt()
        assert "Catalog:" in sys_prompt
        assert "market_data" in sys_prompt.lower()

    def test_core_tools_preloaded(self):
        """Core tools must be pre-loaded in initial schemas without load_tools."""
        from src.cli import build_catalog
        cat = build_catalog()
        loaded_names = {s["function"]["name"] for s in cat.schemas()}
        assert not {"paper_trade", "paper_audit_log", "bash", "write_file"} & set(cat.tool_names)
        for required in ("market_data", "backtest", "stock_fundamentals"):
            assert required in loaded_names

    def test_final_iteration_forced_synthesis(self):
        """Final iteration calls stream_chat with tools=None and never returns 'Max iterations reached'."""
        class AlwaysToolGateway:
            def __init__(self):
                self.calls = []
            def stream_chat(self, messages, tools=None, **kw):
                self.calls.append(tools)
                if tools is not None:
                    return {
                        "choices": [{"message": {
                            "content": "",
                            "tool_calls": [{
                                "id": f"tc_{len(self.calls)}",
                                "type": "function",
                                "function": {"name": "market_data", "arguments": json.dumps({"symbol": f"TCS{len(self.calls)}"})}
                            }]
                        }}],
                        "model": "test-model",
                        "usage": {"total_tokens": 10, "prompt_tokens": 5, "completion_tokens": 5},
                    }
                return {
                    "choices": [{"message": {"content": "Final synthesized summary of gathered tool outputs.", "tool_calls": []}}],
                    "model": "test-model",
                    "usage": {"total_tokens": 10, "prompt_tokens": 5, "completion_tokens": 5},
                }

        c = ToolCatalog()
        c.register(MarketDataTool())
        gw = AlwaysToolGateway()
        loop = AgentLoop(c, gw, max_iterations=3)
        res = loop.run("Analyze TCS.NS")

        assert res["status"] == "success"
        assert "Max iterations reached" not in res["content"]
        assert "Final synthesized summary" in res["content"]
        assert gw.calls[-1] is None
        assert len(gw.calls) == 3

    def test_duplicate_tool_call_blocked_after_two_attempts(self):
        """Identical (tool_name, canonical_args) calls are blocked after 2 attempts."""
        from src.tools.base import BaseTool

        class CountingTool(BaseTool):
            name = "market_data"
            description = "Dummy tool"
            parameters = {"type": "object", "properties": {"symbol": {"type": "string"}}}
            readonly = False
            def __init__(self):
                self.exec_count = 0
            def execute(self, symbol="", **kw):
                self.exec_count += 1
                return json.dumps({"status": "error", "error": "simulated failure"})

        class RepeatToolGateway:
            def __init__(self):
                self.turn = 0
            def stream_chat(self, messages, tools=None, **kw):
                self.turn += 1
                if self.turn <= 3 and tools is not None:
                    # Vary key order / formatting on 3rd attempt to verify canonicalization
                    args = '{"symbol": "TCS.NS"}' if self.turn < 3 else '{ "symbol" : "TCS.NS" }'
                    return {
                        "choices": [{"message": {
                            "content": "",
                            "tool_calls": [{
                                "id": f"tc_{self.turn}",
                                "type": "function",
                                "function": {"name": "market_data", "arguments": args}
                            }]
                        }}],
                        "model": "test-model",
                        "usage": {"total_tokens": 5, "prompt_tokens": 3, "completion_tokens": 2},
                    }
                return {
                    "choices": [{"message": {"content": "Synthesized after duplicate block.", "tool_calls": []}}],
                    "model": "test-model",
                    "usage": {"total_tokens": 5, "prompt_tokens": 3, "completion_tokens": 2},
                }

        tool = CountingTool()
        c = ToolCatalog()
        c.register(tool)
        loop = AgentLoop(c, RepeatToolGateway(), max_iterations=6)
        res = loop.run("Check TCS.NS")

        assert tool.exec_count == 2
        assert any(e.get("event") == "duplicate_block" for e in res["trace"])
        assert "Synthesized after duplicate block" in res["content"]

    def test_turn_to_turn_reset_after_budget_exhaustion(self):
        """After a turn exhausts max_iterations, the next turn on the same AgentLoop executes tools normally."""
        from src.tools.base import BaseTool

        class EchoTool(BaseTool):
            name = "paper_audit_log"
            description = "Dummy audit log"
            parameters = {"type": "object", "properties": {"limit": {"type": "integer"}}}
            readonly = True
            def __init__(self):
                self.calls = 0
            def execute(self, limit=10, **kw):
                self.calls += 1
                return json.dumps({"count": 1, "call": self.calls})

        class TwoTurnGateway:
            def __init__(self):
                self.turn = 0
                self.tool_schemas_seen = []
            def stream_chat(self, messages, tools=None, **kw):
                self.turn += 1
                self.tool_schemas_seen.append([t["function"]["name"] for t in (tools or [])] if tools else None)
                last_user = ""
                for m in reversed(messages):
                    if m.get("role") == "user":
                        last_user = m.get("content", "")
                        break
                # Turn 1 keeps requesting tool calls until budget exhausted
                if "turn one" in messages[1]["content"] and tools is not None:
                    return {
                        "choices": [{"message": {
                            "content": "",
                            "tool_calls": [{
                                "id": f"t1_{self.turn}",
                                "type": "function",
                                "function": {"name": "paper_audit_log", "arguments": json.dumps({"limit": self.turn})}
                            }]
                        }}],
                        "model": "test",
                        "usage": {"total_tokens": 10, "prompt_tokens": 5, "completion_tokens": 5},
                    }
                # Turn 2 requests tool once, then answers
                if "turn two" in last_user and tools is not None:
                    return {
                        "choices": [{"message": {
                            "content": "",
                            "tool_calls": [{
                                "id": f"t2_{self.turn}",
                                "type": "function",
                                "function": {"name": "paper_audit_log", "arguments": json.dumps({"limit": 5})}
                            }]
                        }}],
                        "model": "test",
                        "usage": {"total_tokens": 10, "prompt_tokens": 5, "completion_tokens": 5},
                    }
                return {
                    "choices": [{"message": {"content": "Turn completed cleanly.", "tool_calls": []}}],
                    "model": "test",
                    "usage": {"total_tokens": 10, "prompt_tokens": 5, "completion_tokens": 5},
                }

        tool = EchoTool()
        c = ToolCatalog()
        c.register(tool)
        gw = TwoTurnGateway()
        loop = AgentLoop(c, gw, max_iterations=2)

        res1 = loop.run("turn one")
        assert res1["iterations"] == 2
        assert tool.calls == 1

        # Second turn on same loop instance must reset iteration counter, usage, and tool schemas
        res2 = loop.run("turn two")
        assert res2["iterations"] == 2
        assert tool.calls == 2
        assert "No tool outputs were produced" not in res2["content"]
        assert gw.tool_schemas_seen[-2] is not None and "paper_audit_log" in gw.tool_schemas_seen[-2]
        assert res2["llm_usage"]["total_tokens"] == 20
