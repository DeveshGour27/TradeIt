"""Swarm tool: runs a preset committee of analyst roles."""
import json, threading
from typing import Any, Dict, List
from src.tools.base import BaseTool, ToolCatalog
from src.swarm.runtime import run_swarm, PRESETS, RoleDef, SwarmRuntime


class SwarmTool(BaseTool):
    name = "swarm"
    description = "Run a swarm committee of analyst roles (bull/bear, quant/research, risk/audit) on a target topic or symbol."
    parameters = {
        "type": "object",
        "properties": {
            "preset": {"type": "string", "enum": ["bull_bear_committee", "quant_research", "risk_audit"],
                       "description": "Which committee to run"},
            "target": {"type": "string", "description": "Symbol (e.g. RELIANCE) or topic (e.g. 'NSE market outlook')"},
            "market": {"type": "string", "description": "Market code, default IN for NSE/BSE", "default": "IN"},
            "max_iterations": {"type": "integer", "description": "Max iterations per role, default 15", "default": 15},
        },
        "required": ["preset", "target"],
    }
    readonly = False

    def execute(self, preset: str, target: str, market: str = "IN", max_iterations: int = 15, **kwargs) -> str:
        cancel_event = threading.Event()
        result = run_swarm(preset, target, market, max_iterations, event_callback=None, cancel_event=cancel_event)
        # Convert result to JSON string for the agent
        return json.dumps(result, default=str, indent=2)
