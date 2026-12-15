"""Swarm tool: runs a preset committee of analyst roles."""
import json
import threading
from typing import Any
from src.tools.base import BaseTool
from src.swarm.runtime import run_swarm


class SwarmTool(BaseTool):
    name = "swarm"
    description = "Run a swarm committee of analyst roles (bull/bear, quant/research, risk/audit) on a target topic or symbol."
    parameters = {
        "type": "object",
        "properties": {
            "preset": {"type": "string", "enum": ["auto", "bull_bear_committee", "quant_research", "risk_audit"],
                       "description": "Which committee to run"},
            "target": {"type": "string", "description": "Symbol (e.g. RELIANCE) or topic (e.g. 'NSE market outlook')"},
            "market": {"type": "string", "description": "Market code, default IN for NSE/BSE", "default": "IN"},
            "max_iterations": {"type": "integer", "description": "Max iterations per role, default 15", "default": 15},
        },
        "required": ["preset", "target"],
    }
    readonly = False

    def execute(self, preset: Any = "", target: Any = "", market: Any = "IN", max_iterations: Any = 15, **kwargs: Any) -> str:
        if preset not in self.parameters["properties"]["preset"]["enum"]:
            return json.dumps({"error": "Unsupported research preset"})
        cancel_event = threading.Event()
        result = run_swarm(str(preset), str(target), str(market), int(max_iterations), event_callback=None, cancel_event=cancel_event, private=False)
        # Convert result to JSON string for the agent
        return json.dumps(result, default=str, indent=2)
